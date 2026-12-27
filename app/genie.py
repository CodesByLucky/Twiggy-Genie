"""Authenticated multi-turn shopping over the same commerce tools as MCP."""

import asyncio
import logging
import re
from collections import Counter
from time import perf_counter, time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from anyio import CancelScope
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, BigInteger, ForeignKey, String, func, or_, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column
from starlette.concurrency import run_in_threadpool

from app.accounts import User, get_current_user
from app.catalogue import Dish, DishWithETA, Restaurant
from app.checkout import CartItem, CartView, Constraints, DeliveryEstimate, OrderView, PreviewView
from app.db import Base, get_db
from app.gemini_keys import configured_keys
from app.genie_intent import Intent, ModelCall, interpret_local
from app.streams import SSE_HEADERS, event
from app.tools import ToolError, call_tool

router = APIRouter(tags=["Genie"])
TURN_LEASE_SECONDS = 180
RESULTS_PER_PAGE = 5
ApprovalStage = Literal["initial", "reconfirm"]


class Conversation(Base):
    __tablename__ = "genie_conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    active_turn: Mapped[str | None] = mapped_column(String(36))
    turn_expires_at: Mapped[int | None] = mapped_column(BigInteger)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=1_000)
    provider_request_limit: int = Field(default=30, ge=0, le=30, strict=True)
    conversation_id: UUID | None = None


class Suggestion(DishWithETA):
    restaurant_name: str


class PublicPreview(BaseModel):
    cart: CartView
    expires_at: str
    address: str
    eta_minutes: int
    requires_reconfirmation: bool
    approval_stage: ApprovalStage
    deliveries: list[DeliveryEstimate] = Field(default_factory=list)


class TraceStep(BaseModel):
    tool: str
    status: Literal["ok", "error"]
    ms: int
    transport: Literal["local", "mcp"] = "local"


class ChatResponse(BaseModel):
    conversation_id: str
    message: str
    suggestions: list[Suggestion]
    cart: CartView
    preview: PublicPreview | None
    order: OrderView | None
    trace: list[TraceStep]
    mode: Literal["local", "gemini"]
    model_call: ModelCall | None = None
    orders: list[OrderView] = Field(default_factory=list)


class Approval(BaseModel):
    preview: PreviewView
    stage: ApprovalStage = "initial"
    profile_revision: int = 0

    def public(self) -> PublicPreview:
        fields = self.preview.model_dump(mode="json", exclude={"confirmation_id"})
        return PublicPreview(**fields, approval_stage=self.stage)


class ConversationState(BaseModel):
    last_restriction: str | None = None
    constraints: Constraints = Field(default_factory=Constraints)
    search: dict = Field(default_factory=dict)
    suggestions: list[str] = Field(default_factory=list)
    suggested_quantity: int = 1
    approval: Approval | None = None
    last_order_id: str | None = None
    pending_quantity: int | None = None
    has_clarified: bool = False


def _take_turn(
    db: Session, user: User, conversation_id: UUID | None
) -> tuple[str, str, ConversationState]:
    turn_id = str(uuid4())
    expires_at = int(time()) + TURN_LEASE_SECONDS
    if conversation_id is None:
        key = str(uuid4())
        state = ConversationState()
        db.add(
            Conversation(
                id=key,
                user_id=user.id,
                state=state.model_dump(mode="json"),
                active_turn=turn_id,
                turn_expires_at=expires_at,
            )
        )
    else:
        key = str(conversation_id)
        statement = (
            update(Conversation)
            .where(
                Conversation.id == key,
                Conversation.user_id == user.id,
                or_(
                    Conversation.active_turn.is_(None), Conversation.turn_expires_at <= int(time())
                ),
            )
            .values(active_turn=turn_id, turn_expires_at=expires_at)
            .returning(Conversation.state)
        )
        saved = db.scalar(statement)
        if saved is None:
            owner = db.scalar(select(Conversation.user_id).where(Conversation.id == key))
            if owner != user.id:
                raise HTTPException(404, detail="Conversation not found.")
            raise HTTPException(409, detail="Another message is already being processed.")
        state = ConversationState.model_validate(saved)
    db.commit()
    return key, turn_id, state


def _finish_turn(
    db: Session, conversation_id: str, turn_id: str, state: ConversationState | None
) -> None:
    values = {"active_turn": None, "turn_expires_at": None}
    if state is not None:
        values["state"] = state.model_dump(mode="json")
    db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.active_turn == turn_id)
        .values(**values)
    )
    db.commit()


def _dish_names(db: Session) -> list[str]:
    names = db.scalars(select(Dish.name).distinct())
    return sorted({name.split(" (", 1)[0] for name in names}, key=lambda name: (-len(name), name))


class Turn:
    def __init__(
        self, db: Session, user: User, state: ConversationState, bridge=None, emit=None
    ) -> None:
        self.db = db
        self.user = user
        self.state = state
        self.bridge = bridge
        self.emit = emit
        self.trace: list[TraceStep] = []
        self.suggestions: list[Suggestion] = []
        self.order: OrderView | None = None
        self.orders: list[OrderView] = []
        self.cart = CartView.model_validate(self.tool("view_cart"))
        if state.approval and (
            state.approval.preview.cart != self.cart
            or state.approval.profile_revision != user.profile_revision
        ):
            state.approval = None

    def tool(self, name: str, **arguments) -> dict:
        started = perf_counter()
        if self.emit:
            self.emit("tool", {"tool": name, "status": "running"})
        try:
            result = (
                self.bridge.call(name, arguments)
                if self.bridge
                else call_tool(self.db, self.user, name, arguments)
            )
        except ToolError:
            self.trace.append(
                TraceStep(
                    tool=name,
                    status="error",
                    ms=round((perf_counter() - started) * 1000),
                    transport="mcp" if self.bridge else "local",
                )
            )
            if self.emit:
                self.emit("tool", self.trace[-1].model_dump())
            raise
        self.trace.append(
            TraceStep(
                tool=name,
                status="ok",
                ms=round((perf_counter() - started) * 1000),
                transport="mcp" if self.bridge else "local",
            )
        )
        if self.emit:
            self.emit("tool", self.trace[-1].model_dump())
        return result

    def update_constraints(self, intent: Intent) -> None:
        constraints = self.state.constraints.model_dump()
        new_diet = intent.diet or constraints["diet"]
        if constraints["diet"] == "jain":
            new_diet = "jain"
        constraints["diet"] = new_diet
        constraints["allergens"] = sorted(set(constraints["allergens"]) | set(intent.allergens))
        if intent.max_total is not None:
            constraints["max_total"] = intent.max_total
        if intent.max_eta_minutes is not None:
            constraints["max_eta_minutes"] = intent.max_eta_minutes
        updated = Constraints.model_validate(constraints)
        if updated != self.state.constraints:
            self.clear_preview()
        self.state.constraints = updated

    def tool_constraints(self) -> dict:
        return self.state.constraints.model_dump(exclude_none=True)

    def show_suggestions(self, dishes: list[dict], quantity: int = 1) -> None:
        ids = {dish["restaurant_id"] for dish in dishes}
        restaurant_names = dict(
            self.db.execute(select(Restaurant.id, Restaurant.name).where(Restaurant.id.in_(ids)))
            .tuples()
            .all()
        )
        self.suggestions = [
            Suggestion.model_validate(
                {**dish, "restaurant_name": restaurant_names[dish["restaurant_id"]]}
            )
            for dish in dishes
        ]
        self.state.suggestions = [dish.id for dish in self.suggestions]
        self.state.suggested_quantity = quantity

    def preview(self) -> str:
        if not self.cart.items:
            return "Your cart is empty. What would you like to order?"
        data = self.tool("preview_order", constraints=self.tool_constraints())
        self.state.approval = Approval(
            preview=PreviewView.model_validate(data), profile_revision=self.user.profile_revision
        )
        self.cart = self.state.approval.preview.cart
        return f'Review your cart of ₹{self.cart.total} and delivery details. Say "yes" to approve this preview.'

    def approve(self, action: Literal["approve", "reconfirm"]) -> str:
        approval = self.state.approval
        if approval is None:
            return "There is no pending order to approve. Ask to review your cart first."
        if approval.preview.expires_at.timestamp() <= time():
            self.state.approval = None
            return 'The preview has expired. Say "checkout" to review a fresh one.'
        if approval.stage == "initial" and action == "reconfirm":
            return 'Please review the cart and say "yes" to give the first approval.'
        if approval.stage == "initial" and approval.preview.requires_reconfirmation:
            approval.stage = "reconfirm"
            return f'Your total is ₹{approval.preview.cart.total}. Say "yes again" to confirm this higher amount.'
        if approval.stage == "reconfirm" and action != "reconfirm":
            return 'Please say "yes again" to give the second approval.'
        self.state.approval = None
        data = self.tool(
            "place_order",
            confirmation_id=approval.preview.confirmation_id,
            reconfirmed=approval.stage == "reconfirm",
        )
        self.order = OrderView.model_validate(data)
        self.state.last_order_id = self.order.order_id
        self.state.constraints = Constraints()
        self.state.search = {}
        self.cart = CartView(items=[], total=0)
        return "Order placed. You can ask me to track it."

    def clear_preview(self) -> None:
        self.state.approval = None

    def resolve_restaurant(self, reference: str) -> Restaurant | str:
        scope = select(Restaurant)
        if self.user.city is not None:
            scope = scope.where(Restaurant.city == self.user.city)
        lookup = (
            Restaurant.id == reference.upper()
            if re.fullmatch(r"r\d{3}", reference)
            else func.lower(Restaurant.name) == reference
        )
        restaurant = self.db.scalar(scope.where(lookup))
        if restaurant is not None:
            return restaurant if restaurant.is_open else f"{restaurant.name} is currently closed."

        # A conflicting name and number are ambiguous. Display the candidate for the user to identify.
        suffix = re.search(r"(?<!\w)(\d{1,3})$", reference)
        if suffix and self.user.city is not None:
            candidates = self.db.scalars(
                scope.where(Restaurant.is_open.is_(True), Restaurant.name.endswith(f" {suffix[1]}"))
            ).all()
            if len(candidates) == 1:
                candidate = candidates[0]
                return (
                    f"I couldn’t find that exact restaurant name. Did you mean {candidate.name}? "
                    f'Say "show from {candidate.id}" to see what’s available.'
                )

        return (
            "I couldn't find that restaurant in your city. What dish or cuisine should I look for?"
        )

    def search(self, intent: Intent) -> str:
        self.clear_preview()
        self.update_constraints(intent)
        reuse_search = intent.refresh_results or intent.refine_previous
        filters = dict(self.state.search) if reuse_search else {}
        offset = filters.get("offset", 0) + RESULTS_PER_PAGE if intent.refresh_results else 0
        if not intent.refresh_results:
            if intent.min_spice_level is not None or intent.max_spice_level is not None:
                filters.pop("min_spice_level", None)
                filters.pop("max_spice_level", None)
            for field in ("q", "cuisine", "min_spice_level", "max_spice_level"):
                value = getattr(intent, field)
                if value is not None:
                    filters[field] = value
        if intent.restaurant is not None:
            restaurant = self.resolve_restaurant(intent.restaurant)
            if isinstance(restaurant, str):
                self.state.suggestions = []
                self.state.search = {}
                return restaurant
            filters["restaurant_id"] = restaurant.id

        quantity = (
            intent.quantity
            or self.state.pending_quantity
            or (self.state.suggested_quantity if reuse_search else 1)
        )
        self.state.pending_quantity = None
        self.state.suggested_quantity = quantity
        constraints = self.state.constraints
        budget = (
            constraints.max_total if constraints.max_total is not None else self.user.default_budget
        )
        if budget is not None:
            budget -= self.cart.total
        if budget is not None and budget < quantity:
            self.state.suggestions = []
            return "That quantity would exceed your budget. What quantity should I look for?"
        filters.update(
            {
                "diet": constraints.diet,
                "allergens": constraints.allergens,
                "max_eta_minutes": constraints.max_eta_minutes,
                "max_price": budget // quantity if budget is not None else None,
                "offset": offset,
                "limit": RESULTS_PER_PAGE,
            }
        )
        filters = {name: value for name, value in filters.items() if value is not None}
        self.state.search = filters
        self.state.suggestions = []
        result = self.tool("search_dishes", **filters)
        dishes = result["dishes"]
        if not dishes and intent.light_meal:
            filters.pop("cuisine", None)
            for dish_name in ("salad", "idli"):
                alternatives = self.tool("search_dishes", **(filters | {"q": dish_name}))["dishes"]
                if alternatives:
                    dishes = alternatives
                    self.state.search = filters | {"q": dish_name}
                    break
        if not dishes:
            if intent.cuisine == "Desserts":
                return (
                    "Yes, the dataset includes desserts such as gulab jamun, brownies and fruit custard. "
                    "I couldn't find an available dessert matching your delivery city, diet, allergies and remaining budget. "
                    "You can ask for a different dessert or change your budget."
                )
            if intent.refresh_results:
                return "There are no more matches for those filters."
            if quantity > 1:
                limit = f" within ₹{budget} total" if budget is not None else ""
                return (
                    f"I couldn't find a match for {quantity} servings{limit}. "
                    "Would you like to try another dish or change the quantity?"
                )
            return "I couldn't find a match that meets those constraints. Would you like to try a different dish or cuisine?"
        if intent.stage_order:
            self.change_quantity(dishes[0]["id"], quantity)
            return self.preview()
        self.show_suggestions(dishes, quantity)
        if intent.light_meal:
            return "Here are options for a lighter meal. Suggestions use menu categories and dish names; calories and oil content are unavailable."
        return "Here are matching options. Choose a dish to add it to your cart."

    def browse_cart_restaurant(self) -> str:
        if not self.cart.items:
            return "Your cart is empty. What kind of food would you like?"
        constraints = self.state.constraints
        budget = (
            constraints.max_total if constraints.max_total is not None else self.user.default_budget
        )
        remaining = budget - self.cart.total if budget is not None else None
        if remaining is not None and remaining <= 0:
            return "Your cart has reached the current budget. Remove an item or set a new budget."
        filters = {
            "diet": constraints.diet,
            "allergens": constraints.allergens,
            "max_price": remaining,
            "max_eta_minutes": constraints.max_eta_minutes,
            "limit": 100,
        }
        result = self.tool(
            "search_dishes", **{key: val for key, val in filters.items() if val is not None}
        )
        in_cart = {item.dish_id for item in self.cart.items}
        suggestions = [dish for dish in result["dishes"] if dish["id"] not in in_cart]
        self.show_suggestions(suggestions[:RESULTS_PER_PAGE])
        if not suggestions:
            return "No additional dishes fit your current constraints."
        return "Here are more dishes that fit your cart budget. Choose one to add."

    def cart_item(self, intent: Intent) -> CartItem | None:
        if intent.dish_id:
            return next((item for item in self.cart.items if item.dish_id == intent.dish_id), None)
        if intent.q:
            matches = [
                item for item in self.cart.items if intent.q.casefold() in item.name.casefold()
            ]
            return matches[0] if len(matches) == 1 else None
        return self.cart.items[0] if len(self.cart.items) == 1 else None

    def change_quantity(self, dish_id: str, quantity: int, **extra) -> None:
        self.cart = CartView.model_validate(
            self.tool(
                "add_to_cart",
                dish_id=dish_id,
                quantity=quantity,
                constraints=self.tool_constraints(),
                **extra,
            )
        )
        self.state.suggestions = []

    def select(self, intent: Intent) -> str:
        dish_id = intent.dish_id
        if dish_id is None and 1 <= (intent.selection or 0) <= len(self.state.suggestions):
            dish_id = self.state.suggestions[intent.selection - 1]
        if dish_id is None:
            return "Which dish should I add? Choose a displayed option or tell me the dish name."
        quantity = intent.quantity or (
            self.state.suggested_quantity if dish_id in self.state.suggestions else 1
        )
        if intent.action == "add_to_cart":
            existing = next((item for item in self.cart.items if item.dish_id == dish_id), None)
            quantity += existing.quantity if existing else 0
        self.clear_preview()
        self.update_constraints(intent)
        suggestions = self.state.suggestions
        self.change_quantity(dish_id, quantity)
        if intent.action == "add_to_cart":
            self.state.suggestions = suggestions
            return f"Added to your cart. Your total is ₹{self.cart.total}."
        return self.preview()

    def edit(self, intent: Intent) -> str:
        item = self.cart_item(intent)
        if item is None:
            if intent.action == "quantity" and not self.cart.items and self.state.suggestions:
                self.state.suggested_quantity = intent.quantity or 1
                return f"Which of the suggested dishes should I add {self.state.suggested_quantity} of?"
            self.state.pending_quantity = intent.quantity if intent.action == "quantity" else None
            return "Which dish should I update?"
        needs_preview = self.state.approval is not None
        self.clear_preview()
        self.update_constraints(intent)
        self.change_quantity(
            item.dish_id, 0 if intent.action == "remove" else (intent.quantity or 1)
        )
        if needs_preview and self.cart.items:
            return self.preview()
        return "Your cart is updated." if self.cart.items else "Your cart is empty."

    def dish_for_swap(self, original_id, replacement_id):
        return self.db.get(Dish, original_id), (
            self.db.get(Dish, replacement_id) if isinstance(replacement_id, str) else None
        )

    def swap(self, intent: Intent) -> str:
        item = self.cart_item(intent)
        if item is None:
            if not self.cart.items and intent.max_spice_level is not None:
                intent.action = "search"
                return self.search(intent)
            return "Which cart item should I replace?"
        original = self.db.get(Dish, item.dish_id)
        max_spice = max(0, original.spice_level - 1) if original is not None else 3
        self.clear_preview()
        self.update_constraints(intent)
        constraints = self.state.constraints
        budget = (
            constraints.max_total if constraints.max_total is not None else self.user.default_budget
        )
        room = budget - (self.cart.total - item.line_total) if budget is not None else None
        if room is not None and room < item.quantity:
            return "There is no room in the current budget for a replacement."
        search = {
            "restaurant_id": original.restaurant_id if original is not None else None,
            "diet": constraints.diet,
            "allergens": constraints.allergens,
            "max_eta_minutes": constraints.max_eta_minutes,
            "max_price": room // item.quantity if room is not None else None,
            "max_spice_level": min(max_spice, intent.max_spice_level or 5),
            "limit": RESULTS_PER_PAGE,
        }
        matches = self.tool(
            "search_dishes", **{key: value for key, value in search.items() if value is not None}
        )["dishes"]
        existing = {cart_item.dish_id for cart_item in self.cart.items}
        replacement = next((match for match in matches if match["id"] not in existing), None)
        if replacement is None:
            return "I couldn't find a milder replacement that fits your cart. I've kept your current item."
        self.change_quantity(replacement["id"], item.quantity, replace_dish_id=item.dish_id)
        return self.preview()

    def usual(self, intent: Intent) -> str:
        self.update_constraints(intent)
        self.clear_preview()
        orders = self.tool("list_orders", limit=30)["orders"]
        counts = Counter()
        for order in orders:
            if order["status"] != "CANCELLED":
                # Count repeat purchases, not the number of servings in a single order.
                counts.update({item["dish_id"] for item in order["cart"]["items"]})
        if not counts:
            return "I don’t have enough order history yet. Tell me what you’re craving."
        budget = self.state.constraints.max_total or self.user.default_budget
        remaining = budget - self.cart.total if budget is not None else None
        if remaining is not None and remaining <= 0:
            return "Your cart has reached its budget. Make room before adding your usual."
        filters = self.tool_constraints()
        filters.pop("max_total", None)
        if remaining is not None:
            filters["max_price"] = remaining
        for dish_id, count in counts.most_common():
            if count < 2:
                break
            dish = self.db.get(Dish, dish_id)
            if dish is None:
                continue
            if intent.restaurant:
                restaurant = self.db.get(Restaurant, dish.restaurant_id)
                if restaurant is None or intent.restaurant not in restaurant.name.casefold():
                    continue
            # Recheck the current catalogue and current restrictions before suggesting history.
            query = {**filters, "restaurant_id": dish.restaurant_id, "q": dish.name, "limit": 100}
            matches = self.tool("search_dishes", **query)["dishes"]
            match = next((item for item in matches if item["id"] == dish_id), None)
            if match:
                self.show_suggestions([match])
                return (
                    f"You ordered {match['name']} {count} times. Choose it to add it to your cart."
                )
        return (
            "I couldn’t find a repeat favourite that fits your current diet, exclusions and budget."
        )

    def respond(self, intent: Intent) -> str:
        if intent.action == "usual":
            return self.usual(intent)
        if intent.action == "contextual":
            from app.meal_context import recommendation

            prefix, cuisine = recommendation(self.user.city, intent.context)
            intent.cuisine = intent.cuisine or cuisine
            intent.stage_order = False
            return prefix + " " + self.search(intent)
        if intent.action == "explain_restriction":
            return (
                self.state.last_restriction
                or "There is no recent restricted-item message in this chat. Tell me the dish name or ID and I can check it against your diet and exclusions."
            )
        if intent.action == "food_info":
            return {
                "jain": "Jain suggestions use dishes marked vegetarian and Jain-friendly in the supplied menu. Check ingredient details with the restaurant for specific requirements.",
                "vegetarian": "Vegetarian suggestions exclude dishes marked egg or non-vegetarian. Your saved diet is checked again when adding items and placing an order.",
                "allergen": "I check menu allergens against your profile and exclusions. The dataset has no information about cross-contact during preparation.",
            }[intent.q]
        if intent.action == "help":
            return (
                "I can suggest light or healthy meals, find dishes within your budget, "
                "filter by diet and allergies, edit your cart, and show previous orders, "
                "order totals and delivery estimates. Try ‘something light’, ‘my previous orders’, "
                "‘what was my order amount?’ or ‘what is the ETA?’"
            )
        if intent.action == "history":
            self.orders = [
                OrderView.model_validate(order) for order in self.tool("list_orders")["orders"]
            ]
            if not self.orders:
                return (
                    "You have no previous orders in this account yet. What would you like to try?"
                )
            self.state.last_order_id = self.orders[0].order_id
            return f"Here are your {len(self.orders)} most recent orders, newest first."
        if intent.action in {"order_amount", "order_eta", "track"}:
            order_id = intent.order_id or self.state.last_order_id
            if order_id is None:
                recent = self.tool("list_orders", limit=1)["orders"]
                if not recent:
                    return "You have no previous orders in this account yet."
                order_id = recent[0]["order_id"]
            self.order = OrderView.model_validate(self.tool("track_order", order_id=order_id))
            self.state.last_order_id = self.order.order_id
            if intent.action == "order_amount":
                return f"Your order {order_id[:8].upper()} total was ₹{self.order.cart.total}."
            status = self.order.status.value.lower().replace("_", " ")
            if self.order.status.value in {"DELIVERED", "CANCELLED"}:
                return f"Your simulated order is {status}. Its original delivery estimate was {self.order.eta_minutes} minutes."
            remaining = max(
                0, self.order.eta_minutes - int((time() - self.order.placed_at.timestamp()) // 60)
            )
            return f"Your order is {status}. Estimated arrival in about {remaining} minutes. Restaurant estimates are shown below."
        if intent.action == "invalid_budget":
            self.clear_preview()
            return "A zero-rupee budget cannot cover an order. What positive budget should I use?"
        if intent.action == "clarify":
            if self.state.approval is not None:
                message = (
                    'Say "yes again" for second approval.'
                    if self.state.approval.stage == "reconfirm"
                    else 'Say "yes" to approve the preview.'
                )
                return f"{message} You can also edit the cart or say no."
            if self.state.has_clarified:
                return 'You can name a dish or give a filter like "vegetarian under ₹300".'
            self.state.has_clarified = True
            return "What kind of food would you like?"

        self.state.has_clarified = False
        if intent.action in {"approve", "reconfirm"}:
            return self.approve(intent.action)
        if intent.action == "decline":
            self.clear_preview()
            return "Order declined. Your cart is available if you'd like to change it."
        if intent.action == "view_cart":
            return (
                f"Your cart total is ₹{self.cart.total}."
                if self.cart.items
                else "Your cart is empty."
            )
        if intent.action == "browse_cart_restaurant":
            return self.browse_cart_restaurant()
        if intent.action == "checkout":
            self.clear_preview()
            return self.preview()
        if intent.action in {"track", "cancel"}:
            order_id = intent.order_id or self.state.last_order_id
            if order_id is None:
                return "Which order ID should I use?"
            tool_name = "track_order" if intent.action == "track" else "cancel_order"
            self.order = OrderView.model_validate(self.tool(tool_name, order_id=order_id))
            return f"Your order status is {self.order.status.value.lower().replace('_', ' ')}."
        if intent.action in {"select", "add_to_cart"}:
            return self.select(intent)
        if intent.action in {"quantity", "remove"}:
            return self.edit(intent)
        if intent.action == "swap":
            return self.swap(intent)
        return self.search(intent)


@router.post("/chat")
async def chat(
    http_request: Request,
    request: ChatRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ChatResponse:
    return await _run_chat(http_request, request, db, user)


async def _run_chat(http_request, request, db, user, emit=None):
    if configured_keys():
        from app.genie_mcp import connect

        async with connect(
            http_request.app, http_request.headers.get("authorization", "")
        ) as bridge:
            return await run_in_threadpool(_chat, request, db, user, bridge, emit)
    return await run_in_threadpool(_chat, request, db, user, None, emit)


@router.post("/chat/stream")
async def chat_stream(
    http_request: Request,
    request: ChatRequest,
    db: Annotated[Session, Depends(get_db, scope="request")],
    user: Annotated[User, Depends(get_current_user)],
):
    async def stream():
        loop = asyncio.get_running_loop()
        events = asyncio.Queue()

        def emit(kind, data):
            loop.call_soon_threadsafe(events.put_nowait, (kind, data))

        async def produce():
            try:
                reply = await _run_chat(http_request, request, db, user, emit)
                emit("done", reply.model_dump(mode="json"))
            except HTTPException as error:
                emit("error", {"status": error.status_code, "message": str(error.detail)})
            except Exception:
                logging.getLogger(__name__).exception("Genie stream failed")
                emit(
                    "error",
                    {
                        "status": 500,
                        "message": "Genie couldn’t finish this reply. Check your cart before retrying.",
                    },
                )

        # Keep the worker and its database session alive until the current turn commits.
        task = asyncio.create_task(produce())
        try:
            yield event("ready", {})
            while True:
                try:
                    kind, data = await asyncio.wait_for(events.get(), 8)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield event(kind, data)
                if kind in {"done", "error"}:
                    break
        finally:
            with CancelScope(shield=True):
                await task

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


def _chat(request, db, user, bridge=None, emit=None) -> ChatResponse:
    conversation_id, turn_id, state = _take_turn(db, user, request.conversation_id)
    saved_state = None
    try:
        # Exact UI commands already specify the tool target. Keep MCP and all
        # commerce checks, without catalogue name matching or model round trips.
        direct = request.provider_request_limit == 0 and re.fullmatch(
            r"(?:add to cart D[0-9]{4}|remove D[0-9]{4}|make D[0-9]{4} [1-9][0-9]{0,2}|checkout)",
            request.message,
        )
        names = [] if direct else _dish_names(db)
        db.commit()
        intent = interpret_local(request.message, names)
        model_call = None
        db.refresh(user)
        turn = Turn(db, user, state, bridge, emit)
        turn.provider_request_limit = request.provider_request_limit
        try:
            if (
                bridge
                and not direct
                and intent.action
                not in {
                    "approve",
                    "reconfirm",
                    "decline",
                    "invalid_budget",
                    "explain_restriction",
                    "clarify",
                    "usual",
                    "contextual",
                }
                and not (intent.action == "quantity" and not turn.cart.items)
            ):
                from app.genie_agent import execute

                message, model_call = execute(turn, request.message, intent, bridge)
            else:
                message = turn.respond(intent)
        except ToolError as error:
            message = error.message
            if error.code in {"diet_conflict", "allergen_conflict"}:
                state.last_restriction = message
            turn.cart = CartView.model_validate(turn.tool("view_cart"))
        saved_state = state
        return ChatResponse(
            conversation_id=conversation_id,
            message=message,
            suggestions=turn.suggestions,
            cart=turn.cart,
            preview=state.approval.public() if state.approval else None,
            order=turn.order,
            trace=turn.trace,
            mode="gemini" if model_call and model_call.outcome == "used" else "local",
            model_call=model_call,
            orders=turn.orders,
        )
    finally:
        # Catalogue reads or a rejected tool may leave a transaction open. The turn owns its state write.
        db.rollback()
        _finish_turn(db, conversation_id, turn_id, saved_state)
