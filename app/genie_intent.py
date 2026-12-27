"""Interpret shopping messages without letting the model approve orders."""

import json
import re
from dataclasses import dataclass, field
from http.client import HTTPException
from random import uniform
from time import sleep
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field

from app.gemini_keys import available_keys, configured_keys, cool_down, retry_delay

OrderCommand = Literal[
    "history",
    "usual",
    "contextual",
    "order_amount",
    "order_eta",
    "help",
    "food_info",
    "explain_restriction",
    "invalid_budget",
    "approve",
    "reconfirm",
    "decline",
    "checkout",
    "track",
    "cancel",
    "view_cart",
    "browse_cart_restaurant",
    "select",
    "add_to_cart",
    "quantity",
    "remove",
    "swap",
    "search",
    "clarify",
]
CUISINES = (
    "South Indian",
    "Chinese",
    "Street Food",
    "Healthy",
    "North Indian",
    "Seafood",
    "Biryani",
    "Desserts",
)
ALLERGEN_TERMS = {
    "dairy": r"dairy|milk|lactose",
    "egg": r"eggs?",
    "gluten": r"gluten|wheat",
    "peanut": r"peanuts?|groundnuts?|nuts?",
    "shellfish": r"shellfish|prawns?|shrimps?|crab",
    "soy": r"soy|soya",
    "tree_nut": r"tree[ _-]?nuts?|cashews?|almonds?|walnuts?|pistachios?|hazelnuts?|nuts?",
}
GENERIC_DISHES = (
    "biryani",
    "paneer",
    "dosa",
    "idli",
    "salad",
    "noodles",
    "rice",
    "chicken",
    "thali",
)
WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "ek": 1,
    "do": 2,
    "teen": 3,
    "chaar": 4,
    "paanch": 5,
}
QUANTITY = r"(100|[1-9][0-9]?|one|two|three|four|five|ek|do|teen)"
UUID_PATTERN = r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b"
APPROVALS = {"yes", "yes confirm", "yes place it", "yes place the order", "confirm order"}
DECLINES = {"no", "no thanks", "do not order", "don't order", "don't place it"}


@dataclass
class Intent:
    action: OrderCommand = "clarify"
    q: str | None = None
    cuisine: str | None = None
    restaurant: str | None = None
    diet: str | None = None
    allergens: list[str] = field(default_factory=list)
    max_total: int | None = None
    max_eta_minutes: int | None = None
    min_spice_level: int | None = None
    max_spice_level: int | None = None
    quantity: int | None = None
    selection: int | None = None
    dish_id: str | None = None
    order_id: str | None = None
    stage_order: bool = False
    refresh_results: bool = False
    refine_previous: bool = False
    light_meal: bool = False
    context: str = "time"


def _number(value: str) -> int:
    return WORD_NUMBERS[value] if value in WORD_NUMBERS else int(value)


def _named_dish(text: str, dish_names: list[str]) -> str | None:
    for name in dish_names:
        if re.search(rf"\b{re.escape(name.casefold())}s?\b", text):
            return name
    return next((name for name in GENERIC_DISHES if re.search(rf"\b{name}s?\b", text)), None)


def _avoidance(text: str, pattern: str) -> bool:
    after = rf"\b(?:{pattern})\b\s*[- ]\s*free\b|\b(?:{pattern})\s+allerg(?:y|ies)\b"
    return bool(re.search(after, text))


def _excluded_allergens(text: str) -> list[str]:
    words = "|".join(ALLERGEN_TERMS.values())
    ingredient = rf"\b(?:{words})\b"
    exclusion = re.compile(
        rf"\b(?:no|without|avoid|allergic to|allergy to|can't have|cannot have|bina)\s+(?:any\s+)?"
        rf"({ingredient}(?:\s*(?:,\s*(?:and\s+|or\s+)?|\band\s+|\bor\s+)\s*{ingredient})*)"
    )
    excluded = [match[1] for match in exclusion.finditer(text)]
    return [
        name
        for name, pattern in ALLERGEN_TERMS.items()
        if _avoidance(text, pattern)
        or any(re.search(rf"\b(?:{pattern})\b", part) for part in excluded)
    ]


def interpret_local(message: str, dish_names: list[str]) -> Intent:
    text = re.sub(r"(?<=\d),(?=\d)", "", message.casefold().replace("’", "'")).strip()
    simple = " ".join(re.sub(r"[,.!?]", " ", text).split())
    if simple in APPROVALS and "?" not in text:
        return Intent(action="approve")
    if simple in {"yes again", "yes confirm the higher total"} and "?" not in text:
        return Intent(action="reconfirm")
    if simple in DECLINES:
        return Intent(action="decline")
    if re.match(r"^(?:yes|confirm)\b", simple):
        return Intent()
    if simple in {
        "which one",
        "which item",
        "which dish",
        "which ones",
        "why",
        "why not",
        "what is restricted",
        "what conflicts",
        "which item is allergic",
    }:
        return Intent(action="explain_restriction")
    order_id = re.search(UUID_PATTERN, text)
    reference = order_id[0] if order_id else None
    if re.search(
        r"\b(?:previous|past|recent|earlier|history|last)\b.*\borders?\b|\border history\b|\bwhat (?:did|have) i order|^(?:show )?my orders$",
        text,
    ) and not re.search(r"\b(?:amount|cost|total|eta|paid)\b", text):
        return Intent(action="history", order_id=reference)
    if re.search(r"\b(?:amount|total|cost|price|paid|spend|spent|bill)\b|\bhow much\b", text) and (
        re.match(r"(?:what|how|tell|show)\b", text)
        or re.search(r"\b(?:was|paid|spent)\b", text)
        or simple in {"order amount", "order total", "last order amount"}
    ):
        return Intent(action="order_amount", order_id=reference)
    if re.search(
        r"\beta\b|\bwhen.*(?:arrive|delivery|delivered|reach)|\bhow (?:long|soon).*\b(?:order|delivery|arrive)|\bdelivery (?:time|estimate)",
        text,
    ):
        return Intent(action="order_eta", order_id=reference)
    if simple in {"hi", "hello", "hey", "help", "what can you do", "how does this work"}:
        return Intent(action="help")
    if re.match(r"(?:what (?:is|are|does)|explain|how (?:do|does))\b", simple):
        for topic in ("jain", "vegetarian", "allergen"):
            if topic in simple:
                return Intent(action="food_info", q=topic)
    if re.fullmatch(
        r"(?:(?:please )?checkout|check out|(?:review|preview)(?: (?:my |the )?order)?|place (?:my |the )order)",
        simple,
    ):
        return Intent(action="checkout")
    if simple in {"cart", "view cart", "show cart", "show my cart", "what is in my cart"}:
        return Intent(action="view_cart")
    if simple in {
        "add more dishes",
        "show dishes from this restaurant",
        "show more from this restaurant",
    }:
        return Intent(action="browse_cart_restaurant")
    cart_add = re.fullmatch(r"add to cart (d[0-9]{4})", simple)
    if cart_add:
        return Intent(action="add_to_cart", dish_id=cart_add[1].upper())
    order_id = re.search(UUID_PATTERN, text)
    if re.match(r"^(?:please )?(?:track|where is|status of)\b", text):
        return Intent(action="track", order_id=order_id[0] if order_id else None)
    if re.match(r"^(?:please )?cancel\b.*(?:\border\b|[0-9a-f]{8}-)", text):
        return Intent(action="cancel", order_id=order_id[0] if order_id else None)

    if re.search(r"[\u0900-\u097f]", text):
        text = text.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
        for hindi, roman in (
            ("रुपये के अंदर", "rupaye ke andar"),
            ("के अंदर", "ke andar"),
            ("कम तीखा", "kam teekha"),
            ("कम मिर्च", "kam mirch"),
            ("शाकाहारी", "shakahari"),
            ("मूंगफली", "moongphali"),
            ("मौसम", "mausam"),
            ("बिना", "bina"),
            ("पनीर", "paneer"),
            ("बिरयानी", "biryani"),
            ("दोसा", "dosa"),
            ("डोसा", "dosa"),
            ("इडली", "idli"),
            ("दिखाओ", "dikhao"),
            ("बताओ", "batao"),
            ("दो कर दो", "do kar do"),
            ("इसे", "ise"),
        ):
            text = text.replace(hindi, roman)
    # Normalize common Hinglish shopping terms while leaving approval phrases untouched.
    for expression, replacement in (
        (r"\b(?:moongphali|mungfali|mungphali)\b", "peanut"),
        (r"\b(?:doodh|dudh)\b", "milk"),
        (r"\b(?:anda|ande)\b", "egg"),
        (r"\b(?:shakahari|shaakahari)\b", "vegetarian"),
        (r"\b(?:kam teekha|kam tikha|kam mirch)\b", "less spicy"),
        (r"\b(?:zyada teekha|bahut tikha)\b", "spicy"),
        (r"\b(\d+)\s*(?:rupaye|rupay|rs\.?)?\s*ke (?:andar|neeche)\b", r"under \1"),
        (r"\b(\d+)\s*(?:minute|min)\s*(?:mein|me)\b", r"within \1 minutes"),
        (r"\b(?:dikh[aA]o|dikhao|batao|sujhao)\b", "suggest"),
    ):
        text = re.sub(expression, replacement, text)
    hinglish_quantity = re.fullmatch(r"(?:isko |ise )?(ek|do|teen|chaar|paanch) kar do", text)
    if hinglish_quantity:
        return Intent(action="quantity", quantity=_number(hinglish_quantity[1]))

    usual = re.match(
        r"^(?:(?:show|suggest|what(?: is|'s)) )?(?:my usual|mera usual|mera regular)\b", text
    )
    contextual = re.search(
        r"\b(?:weather|mausam|time of day|meal for this time|food for this time|for the current time)\b",
        text,
    )
    intent = Intent()
    restaurant = re.match(r"^(?:please )?(?:order|get|find|show)\s+from\s+([^,.!?]{1,120})", text)
    if restaurant:
        reference = re.split(
            r"\s+(?:under|below|without|within|with|no)\b", restaurant[1], maxsplit=1
        )[0].strip()
        intent.restaurant = reference
        # Restaurant names can contain dish or cuisine words. Only parse the remaining request.
        start = restaurant.start(1)
        text = text[:start] + text[start + len(reference) :]

    intent.q = _named_dish(text, dish_names)
    # "Chicken biryani" can match a variant such as Hyderabadi Chicken Biryani.
    if re.search(r"\bchicken biryanis?\b", text) and "hyderabadi" not in text:
        intent.q = "chicken biryani"
    intent.diet = "jain" if re.search(r"\bjain\b", text) else None
    if re.search(r"\b(?:vegetarian|veg)\b", text) and not re.search(
        r"\b(?:non[- ]?|not )veg", text
    ):
        intent.diet = intent.diet or "veg"
    if re.search(r"\beggetarian\b", text):
        intent.diet = "eggetarian"
    intent.allergens = _excluded_allergens(text)
    budget = re.search(
        r"\b(?:under|below|up to|max(?:imum)?|budget(?: of)?|within)\s*₹?\s*(\d{1,6})(?!\d)(?!\s*(?:mins?|minutes?)\b)",
        text,
    )
    if not budget:
        budget = re.search(
            r"(?:₹\s*(\d{1,6})(?!\d)|(\d{1,6})\s*(?:ke andar|me[in]*|rupees|inr)\b)", text
        )
    if budget:
        intent.max_total = int(next(part for part in budget.groups() if part is not None))
        if intent.max_total == 0:
            return Intent(action="invalid_budget")
    eta = re.search(r"\b(\d{1,3})\s*(?:minutes?|mins?)\b", text)
    intent.max_eta_minutes = (int(eta[1]) or None) if eta else None
    if re.search(r"\b(?:less|not|non|no)\s+spicy\b|\b(?:mild|less spice|less heat)\b", text):
        intent.max_spice_level = 3
    elif re.search(r"\b(?:spicy|extra spicy|teekha|tikha)\b", text):
        intent.min_spice_level = 4
    for cuisine in CUISINES:
        if cuisine == "Biryani":
            continue
        pattern = (
            r"\b(?:desserts?|deserts?|sweets?|meetha|mithai)\b"
            if cuisine == "Desserts"
            else rf"\b{cuisine.casefold()}\b"
        )
        if re.search(pattern, text):
            intent.cuisine = cuisine
            break
    if (
        intent.q is None
        and intent.cuisine is None
        and re.search(
            r"\b(?:light(?:\s*weight)?|healthy|halka)\b|\bless oily\b|\beasy to digest\b", text
        )
    ):
        intent.cuisine = "Healthy"
        intent.light_meal = True
        intent.stage_order = False
    if intent.q is None and intent.cuisine is None and re.search(r"\bbreakfast\b", text):
        intent.cuisine = "South Indian"
    item = re.search(r"\bd[0-9]{4}\b", text)
    intent.dish_id = item[0].upper() if item else None
    if re.search(r"\b(?:swap|replace)\b", text) or (
        intent.max_spice_level is not None
        and re.match(r"^(?:make (?:it|that) |something )?less spicy", text)
    ):
        intent.action = "swap"
        return intent
    if re.match(r"^(?:please )?remove\b", text):
        intent.action = "remove"
        return intent
    quantity_edit = re.match(
        rf"^(?:please )?(?:make (?:it|that|d[0-9]{{4}})|set (?:it|quantity|d[0-9]{{4}})(?: to)?)\s+{QUANTITY}\b",
        text,
    )
    if quantity_edit:
        intent.action = "quantity"
        intent.quantity = _number(quantity_edit[1])
        return intent
    selection = re.fullmatch(
        r"(?:please )?(?:(?:choose|pick|add|option)(?: option)?\s+|(?:the )?)([1-9])(?:st|nd|rd|th)?(?: one)?",
        simple,
    )
    if selection:
        intent.action = "select"
        intent.selection = int(selection[1])
        return intent
    if intent.dish_id and re.match(r"^(?:please )?(?:add|choose|order)\b", text):
        intent.action = "select"
        quantity = re.search(rf"\b(?:add|order)\s+{QUANTITY}\s+d[0-9]{{4}}\b", text)
        intent.quantity = _number(quantity[1]) if quantity else None
        return intent

    order_quantity = re.search(rf"\b(?:order|add|buy|get|want)\s+{QUANTITY}\b", text)
    servings = re.search(rf"\bfor\s+{QUANTITY}\b", text)
    if order_quantity or servings:
        intent.quantity = _number((order_quantity or servings)[1])
    intent.stage_order = bool(
        re.search(r"\b(?:order|add|buy|get me|i want)\b", text) or intent.quantity
    )
    if re.search(r"\b(?:do not|don't|never)\s+(?:order|add|buy)\b", text):
        intent.stage_order = False
    if re.match(r"^(?:please )?(?:show|find|browse|suggest|recommend)\b", text):
        intent.stage_order = False
    if usual:
        intent.action = "usual"
        ref = re.search(r"\bfrom ([^,!.?]+)", text)
        if ref:
            intent.restaurant = re.split(r"\s+(?:under|below|without|within|no)\b", ref[1])[
                0
            ].strip()
        return intent
    if contextual:
        intent.action = "contextual"
        intent.context = "weather" if contextual[0] in {"weather", "mausam"} else "time"
        return intent
    intent.refresh_results = bool(
        re.fullmatch(r"(?:what else|show more|more options|other options)", simple)
    )
    intent.refine_previous = bool(
        re.match(r"^(?:under|below|within|up to|without|no|budget|only|and)\b", simple)
        and not any((intent.q, intent.cuisine, intent.restaurant))
    )
    if any(
        (
            intent.q,
            intent.cuisine,
            intent.restaurant,
            intent.diet,
            intent.allergens,
            intent.max_total,
            intent.max_eta_minutes,
            intent.min_spice_level,
            intent.max_spice_level,
            intent.refresh_results,
        )
    ):
        intent.action = "search"
    return intent


class ModelCall(BaseModel):
    requested_model: str
    model_version: str | None = None
    latency_ms: int
    outcome: Literal["used", "http_error", "unavailable", "invalid_response"]
    http_status: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    cached_input_tokens: int | None = None
    request_limit: int = Field(default=30, exclude=True)
    attempts: int = 0
    function_calls: int = 0
    key_slots_used: list[str] = []
    key_failovers: int = 0
    retry_after_seconds: int | None = None
    transient_errors: list[str] = []


_MODEL_ID = re.compile(r"gemini-[a-zA-Z0-9._-]{1,100}")


def request_gemini(request: Request, call: ModelCall, read_response=None) -> dict:
    configured = configured_keys()
    if not configured:
        return _request_with_retries(request, call, read_response=read_response)
    ready, wait = available_keys()
    if not ready:
        call.retry_after_seconds = wait
        raise HTTPError(request.full_url, 429, "Configured projects are cooling down", {}, None)
    last_error = None
    for index, credential in enumerate(ready):
        if index:
            call.key_failovers += 1
        if credential.slot not in call.key_slots_used:
            call.key_slots_used.append(credential.slot)
        headers = {
            name: value
            for name, value in request.header_items()
            if name.casefold() != "x-goog-api-key"
        }
        selected = Request(
            request.full_url,
            data=request.data,
            headers=headers | {"x-goog-api-key": credential.secret},
            method=request.get_method(),
        )
        try:
            result = _request_with_retries(selected, call, credential, read_response)
            call.retry_after_seconds = None
            return result
        except HTTPError as error:
            if error.code != 429:
                raise
            last_error = error
    _, wait = available_keys()
    call.retry_after_seconds = wait
    raise last_error


def _request_with_retries(request, call, credential=None, read_response=None) -> dict:
    for attempt in range(3):
        if call.attempts >= call.request_limit:
            raise URLError("The configured provider request budget is exhausted")
        call.attempts += 1
        try:
            with urlopen(request, timeout=5) as response:
                return (
                    read_response(response) if read_response else json.loads(response.read(65_536))
                )
        except HTTPError as error:
            if error.code == 429 and credential is not None:
                call.transient_errors.append("http_429")
                delay = retry_delay(error)
                cool_down(credential, delay)
                call.retry_after_seconds = delay
                error.close()
                raise
            if error.code not in {408, 429, 500, 502, 503, 504}:
                raise
            call.transient_errors.append(f"http_{error.code}")
            error.close()
            if attempt == 2:
                raise
        except (OSError, HTTPException):
            call.transient_errors.append("connection_or_timeout")
            if attempt == 2:
                raise
        sleep(0.5 * 2**attempt + uniform(0, 0.25))
    raise RuntimeError("Provider retry loop exhausted")


def _token_count(usage: dict, name: str) -> int | None:
    value = usage.get(name)
    return value if type(value) is int and value >= 0 else None
