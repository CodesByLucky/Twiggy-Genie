from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from time import time
from typing import Annotated, Literal, NoReturn
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, delete, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.accounts import User, get_current_user
from app.catalogue import Dish, Restaurant, dish_matches_diet, estimate_eta
from app.constants import ALLERGENS
from app.db import Base, get_db, lock_user

router = APIRouter(tags=["commerce"])
CONFIRMATION_TTL_SECONDS = 300
RECONFIRMATION_THRESHOLD = 2_000
ORDER_STATUS_AFTER_SECONDS = (5, 10, 25, 45)

Database = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
Diet = Literal["veg", "nonveg", "jain", "eggetarian"]


class Cart(Base):
    __tablename__ = "carts"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, default=0)
    constraints: Mapped[dict] = mapped_column(JSON, default=dict)


class CartLine(Base):
    __tablename__ = "cart_lines"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("carts.user_id", ondelete="CASCADE"), primary_key=True
    )
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]


class Confirmation(Base):
    __tablename__ = "checkout_confirmations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    cart_revision: Mapped[int]
    snapshot: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[int]
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    placed_at: Mapped[int]
    cancelled_at: Mapped[int | None]


class Constraints(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_total: int | None = Field(default=None, gt=0, strict=True)
    allergens: list[str] = Field(default_factory=list, max_length=len(ALLERGENS))
    max_eta_minutes: int | None = Field(default=None, gt=0, strict=True)
    diet: Diet | None = None

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, values: list[str]) -> list[str]:
        normalized = set(value.strip().casefold() for value in values)
        if normalized - set(ALLERGENS):
            raise ValueError("Use a known catalogue allergen")
        return sorted(normalized)


class CartUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=0, le=100, strict=True)
    constraints: Constraints | None = None
    replace_dish_id: str | None = Field(default=None, pattern=r"^D[0-9]{4}$")


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    constraints: Constraints | None = None


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=1, max_length=36)
    reconfirmed: bool = Field(default=False, strict=True)


class CartItem(BaseModel):
    dish_id: str
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CartView(BaseModel):
    restaurant_id: str | None = None
    items: list[CartItem]
    total: int


class DeliveryEstimate(BaseModel):
    restaurant_id: str
    restaurant_name: str
    eta_minutes: int


class PreviewView(BaseModel):
    cart: CartView
    confirmation_id: str
    expires_at: datetime
    address: str
    eta_minutes: int
    requires_reconfirmation: bool
    deliveries: list[DeliveryEstimate] = Field(default_factory=list)


class OrderStatus(StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class OrderView(BaseModel):
    order_id: str
    status: OrderStatus
    cart: CartView
    address: str
    eta_minutes: int
    placed_at: datetime
    cancelled_at: datetime | None
    deliveries: list[DeliveryEstimate] = Field(default_factory=list)


Selection = list[tuple[CartLine, Dish, Restaurant]]


def _fail(status: int, code: str, message: str) -> NoReturn:
    raise HTTPException(status, detail={"code": code, "message": message})


def _selection(db: Session, user_id: str) -> Selection:
    rows = db.execute(
        select(CartLine, Dish, Restaurant)
        .join(Dish, CartLine.dish_id == Dish.id)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(CartLine.user_id == user_id)
        .order_by(Dish.id)
    )
    return [(line, dish, restaurant) for line, dish, restaurant in rows]


def _cart_view(selection: Selection) -> CartView:
    items = [
        CartItem(
            dish_id=dish.id,
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
            name=dish.name,
            quantity=line.quantity,
            unit_price=dish.price,
            line_total=dish.price * line.quantity,
        )
        for line, dish, restaurant in selection
    ]
    return CartView(
        restaurant_id=selection[0][2].id
        if len({restaurant.id for _, _, restaurant in selection}) == 1
        else None,
        items=items,
        total=sum(item.line_total for item in items),
    )


def _merge_constraints(saved: dict, new: Constraints | None) -> Constraints:
    if new is None:
        return Constraints.model_validate(saved)
    updates = new.model_dump(exclude_unset=True, exclude_none=True)
    updates["allergens"] = sorted(set(saved.get("allergens", [])) | set(new.allergens))
    return Constraints.model_validate({**saved, **updates})


def _update_constraints(cart: Cart, constraints: Constraints) -> None:
    serialized = constraints.model_dump(exclude_none=True)
    if cart.constraints != serialized:
        cart.constraints = serialized
        cart.revision += 1


def _validate_selection(
    selection: Selection, user: User, constraints: Constraints
) -> tuple[CartView, int | None]:
    view = _cart_view(selection)
    avoided = set(user.allergens or []) | set(constraints.allergens)
    eta = None
    for _line, dish, restaurant in selection:
        if not restaurant.is_open:
            _fail(409, "restaurant_closed", "The restaurant is closed")
        if user.city and restaurant.city != user.city:
            _fail(409, "wrong_city", "The restaurant is outside your selected city")
        if not dish_matches_diet(dish, user.diet) or (
            constraints.diet is not None and not dish_matches_diet(dish, constraints.diet)
        ):
            required_diet = (
                user.diet if not dish_matches_diet(dish, user.diet) else constraints.diet
            )
            _fail(
                409,
                "diet_conflict",
                f"Cannot add {dish.name} ({dish.id}): it conflicts with your {required_diet} diet. Choose a compatible dish.",
            )
        if avoided.intersection(dish.allergens):
            conflicts = ", ".join(sorted(avoided.intersection(dish.allergens))).replace("_", " ")
            _fail(
                409,
                "allergen_conflict",
                f"Cannot add {dish.name} ({dish.id}): it contains {conflicts}, which you exclude. Choose an option without these allergens.",
            )

    budget = constraints.max_total if constraints.max_total is not None else user.default_budget
    if budget is not None and view.total > budget:
        _fail(409, "budget_exceeded", "The cart total exceeds the applicable budget")
    if selection and user.lat is not None and user.lng is not None:
        eta = max(
            estimate_eta(dish.prep_minutes, restaurant.lat, restaurant.lng, user.lat, user.lng)
            for _, dish, restaurant in selection
        )
    if constraints.max_eta_minutes is not None:
        if eta is None:
            _fail(
                409,
                "address_required",
                "Set a delivery location before applying a delivery time limit",
            )
        if eta > constraints.max_eta_minutes:
            _fail(409, "eta_exceeded", "The order exceeds the requested delivery time")
    return view, eta


def _quote(selection: Selection, user: User, constraints: Constraints) -> dict:
    if not selection:
        _fail(409, "empty_cart", "Add an item before requesting checkout")
    if not user.address or not user.city or user.lat is None or user.lng is None:
        _fail(
            409, "address_required", "Set a delivery address, city and coordinates before ordering"
        )
    cart, eta = _validate_selection(selection, user, constraints)
    deliveries: dict[str, dict] = {}
    for _, dish, restaurant in selection:
        dish_eta = estimate_eta(
            dish.prep_minutes, restaurant.lat, restaurant.lng, user.lat, user.lng
        )
        previous = deliveries.get(restaurant.id)
        deliveries[restaurant.id] = {
            "restaurant_id": restaurant.id,
            "restaurant_name": restaurant.name,
            "eta_minutes": max(previous["eta_minutes"] if previous else 0, dish_eta),
        }
    return {
        "cart": cart.model_dump(),
        "address": user.address,
        "eta_minutes": eta,
        "deliveries": sorted(deliveries.values(), key=lambda delivery: delivery["restaurant_id"]),
        "requires_reconfirmation": cart.total > RECONFIRMATION_THRESHOLD,
        "profile": {
            "revision": user.profile_revision,
            "city": user.city,
            "latitude": user.lat,
            "longitude": user.lng,
            "diet": user.diet,
            "allergens": sorted(user.allergens or []),
            "default_budget": user.default_budget,
        },
    }


@router.get("/cart")
def view_cart(db: Database, user: CurrentUser) -> CartView:
    return _cart_view(_selection(db, user.id))


@router.put("/cart/items/{dish_id}")
def update_cart(dish_id: str, request: CartUpdate, db: Database, user: CurrentUser) -> CartView:
    lock_user(db, user.id)
    db.refresh(user)
    cart = db.get(Cart, user.id)
    line = db.get(CartLine, (user.id, dish_id)) if cart else None
    replaced_line = None
    if request.replace_dish_id is not None:
        if request.quantity == 0 or request.replace_dish_id == dish_id:
            _fail(
                422, "invalid_replacement", "Replace a different cart item with a positive quantity"
            )
        if line is not None:
            _fail(409, "replacement_target_exists", "The replacement is already in your cart")
        replaced_line = db.get(CartLine, (user.id, request.replace_dish_id)) if cart else None
        if replaced_line is None:
            _fail(404, "replacement_not_found", "The item to replace was not found in your cart")

    if request.quantity == 0:
        if line is not None and cart is not None:
            db.delete(line)
            cart.revision += 1
            db.flush()
        selection = _selection(db, user.id)
        if cart is not None and not selection:
            cart.constraints = {}
        elif cart is not None and request.constraints is not None:
            constraints = _merge_constraints(cart.constraints, request.constraints)
            _validate_selection(selection, user, constraints)
            _update_constraints(cart, constraints)
        db.commit()
        return _cart_view(selection)

    if db.get(Dish, dish_id) is None:
        _fail(404, "dish_not_found", "The dish was not found")
    if cart is None:
        cart = Cart(user_id=user.id, revision=0, constraints={})
        db.add(cart)
        db.flush()

    constraints = _merge_constraints(cart.constraints, request.constraints)
    if replaced_line is not None:
        db.delete(replaced_line)
    if line is None:
        db.add(CartLine(user_id=user.id, dish_id=dish_id, quantity=request.quantity))
        cart.revision += 1
    elif line.quantity != request.quantity:
        line.quantity = request.quantity
        cart.revision += 1
    _update_constraints(cart, constraints)
    db.flush()

    view, _eta = _validate_selection(_selection(db, user.id), user, constraints)
    db.commit()
    return view


@router.post("/orders/preview")
def preview_order(
    db: Database, user: CurrentUser, request: PreviewRequest | None = None
) -> PreviewView:
    lock_user(db, user.id)
    db.refresh(user)
    cart = db.get(Cart, user.id)
    if cart is None:
        _fail(409, "empty_cart", "Add an item before requesting checkout")
    constraints = _merge_constraints(cart.constraints, request.constraints if request else None)
    snapshot = _quote(_selection(db, user.id), user, constraints)
    _update_constraints(cart, constraints)

    now = int(time())
    db.execute(
        delete(Confirmation).where(Confirmation.user_id == user.id, Confirmation.expires_at <= now)
    )
    confirmation_id = str(uuid4())
    expires_at = now + CONFIRMATION_TTL_SECONDS
    db.add(
        Confirmation(
            id=confirmation_id,
            user_id=user.id,
            cart_revision=cart.revision,
            snapshot=snapshot,
            expires_at=expires_at,
        )
    )
    db.commit()
    return PreviewView(
        cart=snapshot["cart"],
        confirmation_id=confirmation_id,
        expires_at=datetime.fromtimestamp(expires_at, UTC),
        address=snapshot["address"],
        eta_minutes=snapshot["eta_minutes"],
        requires_reconfirmation=snapshot["requires_reconfirmation"],
        deliveries=snapshot["deliveries"],
    )


@router.post("/orders", status_code=201)
def place_order(request: PlaceOrderRequest, db: Database, user: CurrentUser) -> OrderView:
    lock_user(db, user.id)
    db.refresh(user)
    confirmation = db.get(Confirmation, request.confirmation_id)
    now = int(time())
    if confirmation is None or confirmation.user_id != user.id:
        _fail(404, "confirmation_not_found", "The confirmation was not found")
    if confirmation.expires_at <= now or confirmation.used:
        _fail(
            409, "confirmation_unavailable", "The confirmation has expired or has already been used"
        )
    cart = db.get(Cart, user.id)
    if cart is None or cart.revision != confirmation.cart_revision:
        _fail(409, "preview_stale", "The cart changed. Request a new preview")

    snapshot = _quote(_selection(db, user.id), user, Constraints.model_validate(cart.constraints))
    if snapshot != confirmation.snapshot:
        _fail(409, "preview_stale", "The order details changed. Request a new preview")
    if snapshot["requires_reconfirmation"] and not request.reconfirmed:
        _fail(409, "reconfirmation_required", "Explicitly confirm again for orders above ₹2,000")

    from app.group_cart import close_links

    close_links(db, user.id)
    order = Order(
        id=str(uuid4()),
        user_id=user.id,
        snapshot={key: snapshot[key] for key in ("cart", "address", "eta_minutes", "deliveries")},
        placed_at=now,
        cancelled_at=None,
    )
    confirmation.used = True
    cart.revision += 1
    cart.constraints = {}
    db.execute(delete(CartLine).where(CartLine.user_id == user.id))
    db.add(order)
    view = _order_view(order, now)
    db.commit()
    return view


def _order_view(order: Order, now: int) -> OrderView:
    # Accelerated demo clock. Deriving status from persisted timestamps survives restarts.
    statuses = (
        OrderStatus.PLACED,
        OrderStatus.ACCEPTED,
        OrderStatus.PREPARING,
        OrderStatus.OUT_FOR_DELIVERY,
        OrderStatus.DELIVERED,
    )
    stage = sum(now - order.placed_at >= threshold for threshold in ORDER_STATUS_AFTER_SECONDS)
    return OrderView(
        order_id=order.id,
        status=OrderStatus.CANCELLED if order.cancelled_at is not None else statuses[stage],
        cart=order.snapshot["cart"],
        address=order.snapshot["address"],
        eta_minutes=order.snapshot["eta_minutes"],
        deliveries=order.snapshot.get("deliveries", []),
        placed_at=datetime.fromtimestamp(order.placed_at, UTC),
        cancelled_at=datetime.fromtimestamp(order.cancelled_at, UTC)
        if order.cancelled_at is not None
        else None,
    )


def _owned_order(db: Session, order_id: str, user_id: str) -> Order:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user_id:
        _fail(404, "order_not_found", "The order was not found")
    return order


@router.get("/orders")
def list_orders(
    db: Database,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[OrderView]:
    orders = db.scalars(
        select(Order)
        .where(Order.user_id == user.id)
        .order_by(Order.placed_at.desc(), Order.id.desc())
        .offset(offset)
        .limit(limit)
    )
    now = int(time())
    return [_order_view(order, now) for order in orders]


@router.get("/orders/{order_id}")
def track_order(order_id: str, db: Database, user: CurrentUser) -> OrderView:
    return _order_view(_owned_order(db, order_id, user.id), int(time()))


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, db: Database, user: CurrentUser) -> OrderView:
    lock_user(db, user.id)
    order = _owned_order(db, order_id, user.id)
    now = int(time())
    view = _order_view(order, now)
    if view.status in {OrderStatus.OUT_FOR_DELIVERY, OrderStatus.DELIVERED}:
        _fail(409, "order_not_cancellable", "The order can only be cancelled before dispatch")
    if order.cancelled_at is None:
        order.cancelled_at = now
        view = _order_view(order, now)
    db.commit()
    return view
