from datetime import datetime, timedelta, timezone
from functools import lru_cache
from time import time

import httpx

from app.constants import CITY_CENTRES

IST = timezone(timedelta(hours=5, minutes=30))


@lru_cache(maxsize=24)
def current_weather(city: str, interval: int) -> tuple[float, int] | None:
    lat, lng = CITY_CENTRES[city]
    try:
        response = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": lat, "longitude": lng, "current": "temperature_2m,weather_code"},
            timeout=3,
        )
        response.raise_for_status()
        current = response.json()["current"]
        return float(current["temperature_2m"]), int(current["weather_code"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def recommendation(city, context, now=None):
    if context == "weather" and city in CITY_CENTRES:
        current = current_weather(city, int(time() // 600))
        if current:
            temperature, code = current
            if code in {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}:
                return (
                    f"Open-Meteo reports wet weather near {city} city centre. Here are warm meal ideas.",
                    "South Indian",
                )
            if temperature >= 30:
                return (
                    f"Open-Meteo reports {temperature:g}°C near {city} city centre. Here are lighter meal ideas.",
                    "Healthy",
                )
            return (
                f"Open-Meteo reports {temperature:g}°C near {city} city centre. Here are warm meal ideas.",
                "North Indian",
            )
    hour = (now or datetime.now(IST)).astimezone(IST).hour
    if 5 <= hour < 11:
        meal, cuisine = "breakfast", "South Indian"
    elif 11 <= hour < 16:
        meal, cuisine = "lunch", "Healthy"
    elif 16 <= hour < 19:
        meal, cuisine = "an evening snack", "Street Food"
    else:
        meal, cuisine = "dinner", "North Indian"
    prefix = "Weather is unavailable for your city. " if context == "weather" else ""
    return f"{prefix}Here are ideas for {meal} based on India time.", cuisine
