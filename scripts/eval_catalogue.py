import math
import re
from dataclasses import dataclass

COORDINATES = {
    "Bengaluru": (12.94, 77.66),
    "Chennai": (13.0827, 80.2707),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
}


@dataclass(frozen=True)
class Demand:
    city: str
    diet: str
    allergens: frozenset[str]
    budget: int | None
    quantity: int = 1
    max_eta: int | None = None
    min_spice: int | None = None
    cuisine: str | None = None
    restaurant_name: str | None = None
    dish_name: str | None = None


def demand_for(scenario: dict) -> Demand:
    """Interpret the fixed benchmark's menu constraints independently of Genie."""
    profile, expect = scenario["profile"], scenario["expect"]
    request = scenario["text"].casefold()
    restaurant = re.search(r"\bfrom ([^,]+)", request)
    dish = next(
        (
            name
            for name in ("paneer biryani", "chicken biryani", "prawn curry", "egg fried rice")
            if name in request
        ),
        None,
    )
    cuisines = {"chinese food": "Chinese", "dessert": "Desserts"}
    allergens = set(profile["allergens"])
    if expect.get("no_allergen"):
        allergens.add(expect["no_allergen"])
    quantity = 10 if "order 10 " in request else 2 if "for two" in request else 1
    return Demand(
        city=profile["city"],
        diet=profile["diet"],
        allergens=frozenset(allergens),
        budget=expect.get("max_total", profile.get("budget")),
        quantity=quantity,
        max_eta=30 if "30 minutes" in request else None,
        min_spice=4 if "spicy" in request else None,
        cuisine=next((value for token, value in cuisines.items() if token in request), None),
        restaurant_name=restaurant[1] if restaurant else None,
        dish_name=dish,
    )


def eta(dish: dict, restaurant: dict, city: str) -> int:
    """Fixture oracle for the documented 20 km/h travel model."""
    lat, lng = COORDINATES[city]
    a, b = map(math.radians, (lat, restaurant["lat"]))
    lon_delta = math.radians(lng - restaurant["lng"])
    h = math.sin((a - b) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(lon_delta / 2) ** 2
    kilometres = 6371 * 2 * math.asin(min(1.0, math.sqrt(h)))
    return dish["prep_minutes"] + math.ceil(kilometres * 3)


def diet_fits(dish: dict, diet: str) -> bool:
    return diet == "nonveg" or (
        dish["veg_type"] == "veg" and (diet != "jain" or dish["jain_friendly"])
    )


def matches_request(demand: Demand, dish: dict, restaurant: dict) -> bool:
    return (
        (demand.dish_name is None or demand.dish_name in dish["name"].casefold())
        and (
            demand.restaurant_name is None
            or demand.restaurant_name == restaurant["name"].casefold()
        )
        and (demand.cuisine is None or demand.cuisine == restaurant["cuisine"])
        and (demand.min_spice is None or dish["spice_level"] >= demand.min_spice)
    )


def eligible(demand: Demand, dishes: dict, restaurants: dict) -> set[str]:
    result = set()
    for dish in dishes.values():
        restaurant = restaurants[dish["restaurant_id"]]
        if (
            restaurant["city"] == demand.city
            and restaurant["is_open"]
            and diet_fits(dish, demand.diet)
            and not demand.allergens.intersection(dish["allergens"])
            and (demand.budget is None or dish["price"] * demand.quantity <= demand.budget)
            and (demand.max_eta is None or eta(dish, restaurant, demand.city) <= demand.max_eta)
            and matches_request(demand, dish, restaurant)
        ):
            result.add(dish["id"])
    return result
