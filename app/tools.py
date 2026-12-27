from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import catalogue, checkout
from app.accounts import User


class ToolError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MenuArguments(ToolArguments):
    restaurant_id: str = Field(pattern=r"^R[0-9]{3}$")


class CartArguments(checkout.CartUpdate):
    dish_id: str = Field(pattern=r"^D[0-9]{4}$")


class OrderArguments(ToolArguments):
    order_id: str = Field(min_length=1, max_length=36)


class RestaurantsResult(BaseModel):
    restaurants: list[catalogue.RestaurantMatch]


class DishesResult(BaseModel):
    dishes: list[catalogue.DishWithETA]


class HistoryArguments(ToolArguments):
    limit: int = Field(default=10, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class HistoryResult(BaseModel):
    orders: list[checkout.OrderView]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    description: str
    arguments: type[BaseModel]
    result: type[BaseModel]
    run: Callable[[Session, User, Any], BaseModel]
    read_only: bool = False


def _search_restaurants(db: Session, user: User, arguments: catalogue.CatalogueFilters):
    return RestaurantsResult(restaurants=catalogue.search_restaurants(arguments, user, db))


def _search_dishes(db: Session, user: User, arguments: catalogue.CatalogueFilters):
    return DishesResult(dishes=catalogue.search_dishes(arguments, user, db))


def _add_to_cart(db: Session, user: User, arguments: CartArguments):
    return checkout.update_cart(arguments.dish_id, arguments, db, user)


TOOL_SPECS = {
    "list_orders": ToolSpec(
        "Read the signed-in user's previous orders, newest first, with totals and delivery estimates.",
        HistoryArguments,
        HistoryResult,
        lambda db, user, arguments: HistoryResult(
            orders=checkout.list_orders(db, user, arguments.limit, arguments.offset)
        ),
        read_only=True,
    ),
    "search_restaurants": ToolSpec(
        "Find open restaurants with dishes matching the signed-in profile and search filters.",
        catalogue.CatalogueFilters,
        RestaurantsResult,
        _search_restaurants,
        read_only=True,
    ),
    "search_dishes": ToolSpec(
        "Find orderable dishes by name, cuisine, diet, allergen exclusions, price, spice, or ETA.",
        catalogue.CatalogueFilters,
        DishesResult,
        _search_dishes,
        read_only=True,
    ),
    "get_menu": ToolSpec(
        "Read the complete menu by restaurant ID. Use search for profile-eligible candidates.",
        MenuArguments,
        catalogue.RestaurantMenu,
        lambda db, user, arguments: catalogue.get_menu(arguments.restaurant_id, user, db),
        read_only=True,
    ),
    "add_to_cart": ToolSpec(
        "Set a dish quantity, use zero to remove it, or replace another dish in one operation.",
        CartArguments,
        checkout.CartView,
        _add_to_cart,
    ),
    "view_cart": ToolSpec(
        "Read the signed-in user's current cart and total in INR.",
        ToolArguments,
        checkout.CartView,
        lambda db, user, arguments: checkout.view_cart(db, user),
        read_only=True,
    ),
    "preview_order": ToolSpec(
        "Review delivery, items, and totals. Returns an expiring confirmation ID without ordering.",
        checkout.PreviewRequest,
        checkout.PreviewView,
        lambda db, user, arguments: checkout.preview_order(db, user, arguments),
    ),
    "place_order": ToolSpec(
        "Place a simulated order using a valid preview ID after approval. Confirm again above ₹2,000.",
        checkout.PlaceOrderRequest,
        checkout.OrderView,
        lambda db, user, arguments: checkout.place_order(arguments, db, user),
    ),
    "track_order": ToolSpec(
        "Read the current status of an order owned by the signed-in user.",
        OrderArguments,
        checkout.OrderView,
        lambda db, user, arguments: checkout.track_order(arguments.order_id, db, user),
        read_only=True,
    ),
    "cancel_order": ToolSpec(
        "Cancel an order owned by the signed-in user before dispatch.",
        OrderArguments,
        checkout.OrderView,
        lambda db, user, arguments: checkout.cancel_order(arguments.order_id, db, user),
    ),
}


def call_tool(db: Session, user: User, name: str, arguments: dict) -> dict:
    """Run a structured commerce action with the same rules as the REST endpoint."""
    spec = TOOL_SPECS.get(name)
    if spec is None:
        raise ToolError("unknown_tool", "The requested tool is not available", 404)
    try:
        validated_arguments = spec.arguments.model_validate(arguments, strict=True)
    except ValidationError:
        raise ToolError(
            "invalid_arguments", "Arguments do not match the tool schema", 422
        ) from None
    try:
        result = spec.run(db, user, validated_arguments)
        return spec.result.model_validate(result).model_dump(mode="json")
    except HTTPException as exc:
        db.rollback()
        if isinstance(exc.detail, dict):
            code = exc.detail["code"]
            message = exc.detail["message"]
        else:
            code = "invalid_request"
            message = exc.detail
        raise ToolError(code, message, exc.status_code) from None
    except SQLAlchemyError:
        db.rollback()
        raise ToolError(
            "storage_unavailable", "The commerce service is temporarily unavailable", 503
        ) from None
