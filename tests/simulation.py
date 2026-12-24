"""A simulated house with known heat losses, to check the method against."""

from __future__ import annotations

import math
import random
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from custom_components.house_fingerprint.core import EXPONENT, HOUR, Curve, curve_flow

TZ = ZoneInfo("Europe/Berlin")
DESIGN = -14.0


def stamp(day: date) -> int:
    return int(datetime.combine(day, time(), TZ).timestamp())


def weather(start: date, days: int, mean: float, seed: int = 1) -> dict[int, float]:
    """Hourly outdoor temperature: slow weather plus day and night."""
    rng = random.Random(seed)
    slow, out = 0.0, {}
    for i in range(days * 24):
        slow = 0.985 * slow + rng.gauss(0, 0.6)
        day = 2.0 * math.sin(2 * math.pi * (i % 24 - 9) / 24)
        out[stamp(start) + i * HOUR] = mean + slow + day
    return out


def room(
    outdoor: dict[int, float],
    flow: dict[int, float],
    *,
    radiator: float = 14.0,
    loss: float = 45.0,
    gains: float = 60.0,
    half_spread: float = 2.5,
    seed: int = 2,
) -> dict[int, float]:
    """A room of 2.5 kWh/K with a radiator (W/K^1.3), a heat loss (W/K) and
    free heat (W), stepped hour by hour. The thermometer reads to 0.1 K."""
    rng = random.Random(seed)
    now, out = 20.0, {}
    for hour, outside in outdoor.items():
        for _ in range(4):
            water = flow[hour] - half_spread
            heat = radiator * max(0.0, water - now) ** EXPONENT
            free = gains * rng.uniform(0.5, 1.5)
            now += (heat + free - loss * (now - outside)) / 2500 / 4
        out[hour] = round(now + rng.gauss(0, 0.05), 1)
    return out


def flows(outdoor: dict[int, float], curve: Curve, seed: int = 3) -> dict[int, float]:
    rng = random.Random(seed)
    return {
        h: curve_flow(t, curve, DESIGN) + rng.gauss(0, 0.5) for h, t in outdoor.items()
    }


def heat_by_day(
    outdoor: dict[int, float], loss: float, hot_water_kw: float = 0.4, seed: int = 4
) -> dict[int, float]:
    """The heat of a whole house, in kWh for each hour."""
    rng = random.Random(seed)
    return {
        h: max(0.0, loss / 1000 * (17 - t)) + hot_water_kw * rng.uniform(0.5, 1.5)
        for h, t in outdoor.items()
    }
