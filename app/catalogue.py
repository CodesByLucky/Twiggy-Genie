from collections.abc import Iterator
from math import asin, ceil, cos, radians, sin, sqrt
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import JSON, ForeignKey, String, Text, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.accounts import Diet, User, get_current_user
from app.db import Base, get_db

AVERAGE_DELIVERY_SPEED_KMH = 20
EARTH_RADIUS_KM = 6371.0

VegType = Literal["veg", "egg", "nonveg"]
City = Literal["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]
Allergen = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]

router = APIRouter(tags=["catalogue"])


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(4), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(40), index=True)
    cuisine: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text)
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str] = mapped_column(String(11))
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(String(5), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    veg_type: Mapped[str] = mapped_column(String(10))
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]] = mapped_column(JSON)
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class RestaurantView(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: str = Field(pattern=r"^R[0-9]{3}$")
    name: str = Field(min_length=1, max_length=120)
    city: City
    cuisine: str = Field(min_length=1, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    rating: float = Field(ge=0, le=5)
    open_hours: str = Field(pattern=r"^[0-9]{2}:[0-9]{2}-[0-9]{2}:[0-9]{2}$")
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class RestaurantSeed(RestaurantView):
    description: str


class DishView(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: str = Field(pattern=r"^D[0-9]{4}$")
    restaurant_id: str = Field(pattern=r"^R[0-9]{3}$")
    name: str = Field(min_length=1, max_length=120)
    veg_type: VegType
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[Allergen]
    price: int = Field(gt=0, description="Dish price in INR")
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0, le=5)


class DishWithETA(DishView):
    eta_minutes: int | None


class RestaurantMatch(RestaurantView):
    matching_dishes: int
    minimum_dish_price: int
    fastest_eta_minutes: int | None


class RestaurantMenu(BaseModel):
    restaurant: RestaurantView
    dishes: list[DishWithETA]


class CatalogueFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    city: City | None = None
    cuisine: str | None = Field(default=None, min_length=1, max_length=80)
    diet: Diet | None = None
    allergens: list[Allergen] = Field(default_factory=list, max_length=7)
    restaurant_id: str | None = Field(default=None, pattern=r"^R[0-9]{3}$")
    q: str | None = Field(
        default=None, min_length=1, max_length=100, description="Dish name substring"
    )
    max_price: int | None = Field(
        default=None, gt=0, le=2_147_483_647, description="Maximum price per dish in INR"
    )
    min_rating: float | None = Field(default=None, ge=0, le=5, description="Minimum dish rating")
    min_spice_level: int | None = Field(default=None, ge=0, le=5)
    max_spice_level: int | None = Field(default=None, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, gt=0)
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


def dish_matches_diet(dish: Dish, diet: str) -> bool:
    if diet == "jain":
        return dish.veg_type == "veg" and dish.jain_friendly
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "eggetarian":
        return dish.veg_type in {"veg", "egg"}
    return diet == "nonveg"


def estimate_eta(
    prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
) -> int:
    """Add straight-line travel at 20 km/h to prep time, rounding travel up."""
    latitude_delta = radians(user_lat - restaurant_lat)
    longitude_delta = radians(user_lng - restaurant_lng)
    haversine = (
        sin(latitude_delta / 2) ** 2
        + cos(radians(restaurant_lat)) * cos(radians(user_lat)) * sin(longitude_delta / 2) ** 2
    )
    distance_km = 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, haversine)))
    return prep_minutes + ceil(distance_km * 60 / AVERAGE_DELIVERY_SPEED_KMH)


def seed_catalogue(db: Session, data_dir: Path) -> None:
    """Validate and upsert the supplied catalogue, preserving its IDs."""
    seed_restaurants = TypeAdapter(list[RestaurantSeed]).validate_json(
        (data_dir / "restaurants.json").read_bytes(), strict=True
    )
    seed_dishes = TypeAdapter(list[DishView]).validate_json(
        (data_dir / "dishes.json").read_bytes(), strict=True
    )
    restaurant_ids = {restaurant.id for restaurant in seed_restaurants}
    if not seed_restaurants or not seed_dishes:
        raise ValueError("The seed catalogue must contain restaurants and dishes.")
    if len(restaurant_ids) != len(seed_restaurants) or len(
        {dish.id for dish in seed_dishes}
    ) != len(seed_dishes):
        raise ValueError("The seed catalogue contains duplicate IDs.")
    if {dish.restaurant_id for dish in seed_dishes} - restaurant_ids:
        raise ValueError("The seed catalogue contains dishes without a restaurant.")

    existing_restaurants = {
        restaurant.id: restaurant for restaurant in db.scalars(select(Restaurant))
    }
    for restaurant in seed_restaurants:
        values = restaurant.model_dump()
        existing = existing_restaurants.get(restaurant.id)
        if existing is None:
            db.add(Restaurant(**values))
        else:
            for field, value in values.items():
                setattr(existing, field, value)
    db.flush()

    existing_dishes = {dish.id: dish for dish in db.scalars(select(Dish))}
    for dish in seed_dishes:
        values = dish.model_dump()
        existing = existing_dishes.get(dish.id)
        if existing is None:
            db.add(Dish(**values))
        else:
            for field, value in values.items():
                setattr(existing, field, value)
    db.flush()


def _eta_for_user(dish: Dish, restaurant: Restaurant, user: User) -> int | None:
    if user.city != restaurant.city or user.lat is None or user.lng is None:
        return None
    return estimate_eta(dish.prep_minutes, restaurant.lat, restaurant.lng, user.lat, user.lng)


def _dish_view(dish: Dish, eta: int | None) -> DishWithETA:
    return DishWithETA(**DishView.model_validate(dish).model_dump(), eta_minutes=eta)


def _matching_dishes(
    db: Session, user: User, filters: CatalogueFilters
) -> Iterator[tuple[Restaurant, Dish, int | None]]:
    if user.city is not None and filters.city is not None and user.city != filters.city:
        raise HTTPException(status_code=422, detail="Search city must match your delivery profile.")
    if filters.max_eta_minutes is not None and (
        user.city is None or user.lat is None or user.lng is None
    ):
        raise HTTPException(
            status_code=422, detail="Set your delivery address and coordinates to filter by ETA."
        )

    query = select(Restaurant, Dish).join(Dish, Dish.restaurant_id == Restaurant.id)
    query = query.where(Restaurant.is_open.is_(True))
    city = filters.city or user.city
    if city is not None:
        query = query.where(Restaurant.city == city)
    if filters.cuisine is not None:
        query = query.where(func.lower(Restaurant.cuisine) == filters.cuisine.lower())
    if filters.restaurant_id is not None:
        query = query.where(Restaurant.id == filters.restaurant_id)
    if filters.q is not None:
        query = query.where(func.lower(Dish.name).contains(filters.q.lower(), autoescape=True))
    max_price = filters.max_price if filters.max_price is not None else user.default_budget
    if max_price is not None:
        query = query.where(Dish.price <= max_price)
    if filters.min_rating is not None:
        query = query.where(Dish.rating >= filters.min_rating)
    if filters.min_spice_level is not None:
        query = query.where(Dish.spice_level >= filters.min_spice_level)
    if filters.max_spice_level is not None:
        query = query.where(Dish.spice_level <= filters.max_spice_level)

    allergens = set(user.allergens) | set(filters.allergens)
    for restaurant, dish in db.execute(query):
        if not dish_matches_diet(dish, user.diet) or allergens.intersection(dish.allergens):
            continue
        if filters.diet is not None and not dish_matches_diet(dish, filters.diet):
            continue
        eta = _eta_for_user(dish, restaurant, user)
        if filters.max_eta_minutes is not None and (eta is None or eta > filters.max_eta_minutes):
            continue
        yield restaurant, dish, eta


@router.get("/restaurants")
def search_restaurants(
    filters: Annotated[CatalogueFilters, Query()],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[RestaurantMatch]:
    """Find open restaurants with at least one dish matching the filters and profile."""
    matches: dict[str, RestaurantMatch] = {}
    for restaurant, dish, eta in _matching_dishes(db, user, filters):
        summary = matches.get(restaurant.id)
        if summary is None:
            matches[restaurant.id] = RestaurantMatch(
                **RestaurantView.model_validate(restaurant).model_dump(),
                matching_dishes=1,
                minimum_dish_price=dish.price,
                fastest_eta_minutes=eta,
            )
            continue
        summary.matching_dishes += 1
        summary.minimum_dish_price = min(summary.minimum_dish_price, dish.price)
        if eta is not None and (
            summary.fastest_eta_minutes is None or eta < summary.fastest_eta_minutes
        ):
            summary.fastest_eta_minutes = eta
    ranked = sorted(matches.values(), key=lambda restaurant: (-restaurant.rating, restaurant.id))
    return ranked[filters.offset : filters.offset + filters.limit]


@router.get("/dishes")
def search_dishes(
    filters: Annotated[CatalogueFilters, Query()],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DishWithETA]:
    """Find ordering candidates ranked by dish rating, then price and ID."""
    ranked = sorted(
        _matching_dishes(db, user, filters),
        key=lambda row: (-row[1].rating, row[1].price, row[1].id),
    )
    return [
        _dish_view(dish, eta)
        for _, dish, eta in ranked[filters.offset : filters.offset + filters.limit]
    ]


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(
    restaurant_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> RestaurantMenu:
    """Return the full menu by ID. This is catalogue data, not an eligibility check."""
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found.")
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id))
    return RestaurantMenu(
        restaurant=RestaurantView.model_validate(restaurant),
        dishes=[_dish_view(dish, _eta_for_user(dish, restaurant, user)) for dish in dishes],
    )
