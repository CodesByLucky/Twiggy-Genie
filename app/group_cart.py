"""Expiring add-only links. A guest never receives the host's bearer session."""

from hashlib import sha256
from secrets import token_urlsafe
from time import time
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from starlette.concurrency import run_in_threadpool

from app.accounts import User
from app.catalogue import CatalogueFilters, Restaurant, search_dishes
from app.checkout import (
    CartLine,
    CartUpdate,
    Constraints,
    CurrentUser,
    Database,
    update_cart,
    view_cart,
)
from app.db import lock_user
from app.gemini_keys import configured_keys
from app.genie import RESULTS_PER_PAGE, Conversation, ConversationState, Turn, _dish_names
from app.genie_agent import execute
from app.genie_intent import interpret_local
from app.genie_mcp import connect_guest
from app.mcp_server import GUEST_TOOLS
from app.tools import ToolError

router = APIRouter(tags=["group carts"])
PREFIX = "group:"
LINK_TTL = 3600


class GuestAddition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str = Field(pattern=r"^D[0-9]{4}$")
    request_id: UUID


def close_links(db, owner_id):
    db.execute(
        delete(Conversation).where(
            Conversation.user_id == owner_id, Conversation.id.startswith(PREFIX)
        )
    )


def _grant_id(request: Request) -> str:
    token = request.headers.get("x-twiggy-share", "")
    if len(token) != 43:
        raise HTTPException(404, "This group cart link has expired or been closed.")
    return PREFIX + sha256(token.encode()).hexdigest()[:30]


def _grant(db, key):
    grant = db.get(Conversation, key)
    if grant is None or grant.state["expires_at"] <= int(time()):
        raise HTTPException(404, "This group cart link has expired or been closed.")
    return grant


@router.post("/group-cart/link")
def share_cart(db: Database, owner: CurrentUser, response: Response):
    lock_user(db, owner.id)
    db.refresh(owner)
    if not owner.city:
        raise HTTPException(409, "Set your delivery city first.")
    close_links(db, owner.id)
    token = token_urlsafe(32)
    expiry = int(time()) + LINK_TTL
    db.add(
        Conversation(
            id=PREFIX + sha256(token.encode()).hexdigest()[:30],
            user_id=owner.id,
            state={"expires_at": expiry, "receipts": []},
        )
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expiry}


@router.delete("/group-cart/link", status_code=204)
def revoke_cart_link(db: Database, owner: CurrentUser):
    lock_user(db, owner.id)
    close_links(db, owner.id)
    db.commit()


def _host(request, db):
    grant = _grant(db, _grant_id(request))
    owner = db.get(User, grant.user_id)
    if owner is None or not owner.city:
        raise HTTPException(404, "This group cart is unavailable.")
    return owner


@router.get("/group-cart")
def shared_cart(
    request: Request,
    response: Response,
    db: Database,
    q: str | None = None,
    offset: int = Query(0, ge=0),
    menu: bool = True,
):
    owner = _host(request, db)
    dishes = []
    if menu:
        filters = CatalogueFilters(q=(q or "").strip()[:80] or None, limit=16, offset=offset)
        matches = search_dishes(filters, owner, db)
        names = dict(
            db.execute(
                select(Restaurant.id, Restaurant.name).where(
                    Restaurant.id.in_({dish.restaurant_id for dish in matches})
                )
            )
            .tuples()
            .all()
        )
        dishes = [
            dish.model_dump() | {"restaurant_name": names[dish.restaurant_id]} for dish in matches
        ]
    response.headers["Cache-Control"] = "no-store"
    return {"city": owner.city, "dishes": dishes, "cart": view_cart(db, owner)}


class GuestChat(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=500)
    previous: str = Field(default="", max_length=500)
    page: int = Field(default=0, ge=0, le=100)
    request_id: UUID = Field(default_factory=uuid4)
    suggestions: list[str] = Field(default_factory=list, max_length=16)


class GuestToolAddition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str = Field(pattern=r"^D[0-9]{4}$")
    quantity: int = Field(default=1, ge=1, le=100, strict=True)
    constraints: Constraints | None = None


class GuestTurn(Turn):
    guest_offset = 0
    provider_request_limit = 4

    def respond(self, intent):
        # A model failure must never fall through to the host action dispatcher.
        if intent.action in {"add_to_cart", "select"}:
            if (
                intent.dish_id is None
                and intent.selection
                and intent.selection <= len(self.state.suggestions)
            ):
                intent.dish_id = self.state.suggestions[intent.selection - 1]
            if intent.dish_id:
                self.cart = type(self.cart).model_validate(
                    self.tool(
                        "add_to_cart",
                        dish_id=intent.dish_id,
                        quantity=intent.quantity or 1,
                        constraints=self.tool_constraints(),
                    )
                )
                return f"Added to the shared cart. The total is ₹{self.cart.total}."
            return "Which dish should I add? Choose a menu dish or tell me its name."
        if intent.stage_order and intent.action == "search":
            intent.stage_order = False
            self.search(intent)
            if self.suggestions:
                self.cart = type(self.cart).model_validate(
                    self.tool(
                        "add_to_cart",
                        dish_id=self.suggestions[0].id,
                        quantity=intent.quantity or 1,
                        constraints=self.tool_constraints(),
                    )
                )
                return f"Added to the shared cart. The total is ₹{self.cart.total}."
        if intent.action in {"search", "clarify"}:
            if self.suggestions:
                return "Choose a dish below to add it to the group."
            if intent.action == "search":
                return self.search(intent)
        if intent.action == "view_cart":
            return f"The shared cart totals ₹{self.cart.total}."
        return "Tell me a dish, diet or budget. Try “mild vegetarian dishes under ₹300”."

    def tool(self, name, **arguments):
        if name not in GUEST_TOOLS:
            raise HTTPException(403, "Only the host can manage this order.")
        return super().tool(name, **arguments)


@router.post("/group-cart/chat")
async def guest_chat(body: GuestChat, request: Request, response: Response, db: Database):
    response.headers["Cache-Control"] = "no-store"
    key = _grant_id(request)
    owner = await run_in_threadpool(_host, request, db)
    failure = None
    intent = interpret_local(body.message, [])
    allowed = intent.action in {"add_to_cart", "select"} or intent.stage_order
    # Only additive commands grant mutation permission, never edits or checkout.
    allowed = allowed and intent.action in {"search", "add_to_cart", "select"}
    addition = {"receipt": "chat:" + str(body.request_id), "used": False} if allowed else None
    async with connect_guest(request.app, key, addition) as bridge:
        try:
            result = await run_in_threadpool(_guest_reply, body, owner, db, bridge)
        except ToolError as exc:
            failure = HTTPException(exc.status_code, exc.message)
        except HTTPException as exc:
            failure = exc
    if failure:
        raise failure
    # A host may have closed the link during generation.
    await run_in_threadpool(db.rollback)
    await run_in_threadpool(_grant, db, key)
    return result


def _guest_reply(body, owner, db, bridge):
    names = _dish_names(db)
    intent = interpret_local(body.message, names)
    turn = GuestTurn(db, owner, ConversationState(suggestions=body.suggestions), bridge)
    turn.update_constraints(intent)
    call = None
    query = body.message
    page = 0
    if intent.refresh_results and body.previous:
        query = body.previous
        intent = interpret_local(query, names)
        page = body.page + 1
    elif body.previous and (intent.refine_previous or intent.action == "swap"):
        query = f"{body.previous} {body.message}"[-500:]
        intent = interpret_local(query, names)
    if intent.action in {
        "search",
        "clarify",
        "swap",
        "view_cart",
        "contextual",
        "add_to_cart",
        "select",
    }:
        if intent.action == "contextual":
            from app.meal_context import recommendation

            _, cuisine = recommendation(owner.city, intent.context)
            intent.cuisine = intent.cuisine or cuisine
            intent.action = "search"
        if intent.action == "swap" or query.lower() in {"menu", "show menu"}:
            intent.action = "search"
        turn.guest_offset = min(page, 100) * RESULTS_PER_PAGE
        if page:
            turn.state.search = {
                key: getattr(intent, key)
                for key in ("q", "cuisine", "min_spice_level", "max_spice_level")
                if getattr(intent, key) is not None
            }
            turn.state.search["offset"] = turn.guest_offset - RESULTS_PER_PAGE
            intent.refresh_results = True
        if configured_keys():
            message, call = execute(turn, query, intent, bridge, guest=True)
        else:
            message = turn.respond(intent)
    elif intent.action in {"food_info", "help"}:
        message = "Tell me a dish, diet or budget. Try “mild vegetarian dishes under ₹300”."
        if intent.action == "food_info":
            message = Turn.respond(turn, intent)
    else:
        message = "Use Add beside a dish to join the order. Only the host can edit or check out."
    return {
        "message": message,
        "dishes": turn.suggestions,
        "cart": turn.cart,
        "query": query,
        "page": min(page, 100),
        "trace": turn.trace,
        "mode": "gemini" if call and call.outcome == "used" else "local",
        "model_call": call.model_dump(include={"outcome", "attempts", "function_calls"})
        if call
        else None,
    }


def add_guest_servings(db, key, dish_id, servings, receipt, constraints=None):
    # The existing addition limit and receipt share one transaction with the cart.
    grant = _locked_grant_for_key(db, key)
    owner = db.get(User, grant.user_id)
    if owner is None or not owner.city:
        raise HTTPException(404, "This group cart is unavailable.")
    if receipt in grant.state["receipts"]:
        return view_cart(db, owner)
    if len(grant.state["receipts"]) >= 100:
        raise HTTPException(409, "This link reached its addition limit.")
    line = db.get(CartLine, (owner.id, dish_id))
    quantity = (line.quantity if line else 0) + servings
    if quantity > 100:
        raise HTTPException(409, "This dish has reached its quantity limit.")
    grant.state = {**grant.state, "receipts": [*grant.state["receipts"], receipt]}
    return update_cart(dish_id, CartUpdate(quantity=quantity, constraints=constraints), db, owner)


@router.get("/group-cart/status")
def group_status(response: Response, db: Database, owner: CurrentUser):
    response.headers["Cache-Control"] = "no-store"
    grant = db.scalar(
        select(Conversation).where(
            Conversation.user_id == owner.id, Conversation.id.startswith(PREFIX)
        )
    )
    active = grant is not None and grant.state["expires_at"] > int(time())
    return {
        "active": active,
        "finished": len(grant.state.get("finished", [])) if active else 0,
        "cart": view_cart(db, owner),
    }


def _locked_grant(request, db):
    return _locked_grant_for_key(db, _grant_id(request))


def _locked_grant_for_key(db, key):
    grant = _grant(db, key)
    owner_id = grant.user_id
    lock_user(db, owner_id)
    # Checkout or revocation may have closed the link while this request waited.
    grant = db.scalar(
        select(Conversation).where(Conversation.id == key).execution_options(populate_existing=True)
    )
    if grant is None or grant.state["expires_at"] <= int(time()):
        raise HTTPException(404, "This group cart link has expired or been closed.")
    return grant


class GuestDone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID


@router.post("/group-cart/done", status_code=204)
def guest_done(body: GuestDone, request: Request, db: Database):
    grant = _locked_grant(request, db)
    finished = grant.state.get("finished", [])
    receipt = str(body.request_id)
    if receipt not in finished:
        if len(finished) >= 100:
            raise HTTPException(409, "This group is full.")
        grant.state = {**grant.state, "finished": [*finished, receipt]}
        db.commit()


@router.post("/group-cart/items")
def add_shared_item(addition: GuestAddition, request: Request, response: Response, db: Database):
    response.headers["Cache-Control"] = "no-store"
    return add_guest_servings(db, _grant_id(request), addition.dish_id, 1, str(addition.request_id))
