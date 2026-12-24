"""The next step for the heating curve must be small and must keep rooms warm."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from itertools import pairwise

import pytest

from custom_components.house_fingerprint.advice import curve_text
from custom_components.house_fingerprint.core import (
    TEST_SAG,
    TEST_STEP,
    Curve,
    Night,
    Tested,
    fit_room,
    judge_nights,
    next_step,
)
from tests.simulation import DESIGN, TZ, flows, room, stamp, weather

DEC = date(2026, 12, 1)


def a_room(curve_flow, *, loss=45, target=20.0, mean=0.0, name="Study"):
    """A room after 25 days with one curve."""
    outdoor = weather(DEC, 25, mean)
    curve = Curve(DEC - timedelta(days=9), curve_flow)
    indoor = room(outdoor, flows(outdoor, curve), loss=loss)
    judged = judge_nights(indoor, outdoor, {}, {}, {}, [curve], DESIGN, TZ).values()
    nights = [n for n in judged if isinstance(n, Night)]
    return Tested(name, target, fit_room(nights), nights[-3:])


def test_a_warm_house_goes_down_by_one_small_step():
    step = next_step([a_room(65)], 65, None, DESIGN)
    assert step.advice == "lower"
    assert step.flow == 65 - TEST_STEP
    assert "from 65 °C to 62 °C" in curve_text(step, entered=True)


def test_the_step_never_goes_below_the_goal():
    warm = a_room(65)
    assert next_step([warm], 65, 63.5, DESIGN).flow == 63.5
    assert next_step([warm], 65, 65, DESIGN).advice == "goal"


def test_the_coldest_room_decides():
    warm, cold = a_room(65), a_room(65, loss=58, name="Corner")
    step = next_step([warm, cold], 65, None, DESIGN)
    assert step.room == "Corner"


def test_a_room_that_is_too_cold_gets_warmer_water():
    step = next_step([a_room(48)], 48, 45, DESIGN)
    assert step.advice == "raise"
    assert step.flow == 48 + TEST_STEP


def test_mild_weather_and_few_nights_say_nothing():
    warm = a_room(65)
    spring = replace(warm, nights=[replace(n, outdoor=9.0) for n in warm.nights])
    assert next_step([spring], 65, None, DESIGN).advice == "mild"
    few = Tested(warm.name, warm.target, warm.fit, warm.nights[:2])
    assert next_step([few], 65, None, DESIGN) == next_step([few], 65, 40, DESIGN)
    assert next_step([few], 65, None, DESIGN).advice == "wait"
    assert next_step([], 65, None, DESIGN).advice == "wait"


def test_with_sensors_the_setting_comes_from_the_nights():
    step = next_step([a_room(65)], None, None, DESIGN)
    assert step.current == pytest.approx(65, abs=1)
    assert step.advice == "lower"


@pytest.mark.parametrize("loss", (38, 45, 52))
@pytest.mark.parametrize("seed", (1, 2, 3))
def test_following_the_advice_never_makes_a_room_much_too_cold(loss, seed):
    """Follow each step for a winter. The curve ends where the room is just
    warm enough, and no calm night is far below what was promised."""
    outdoor = weather(DEC, 90, 0, seed)
    curves = [Curve(DEC - timedelta(days=9), 66.0)]
    flow = flows(outdoor, curves[0])
    for _ in range(25):
        indoor = room(outdoor, flow, loss=loss)
        now = curves[-1]
        first = max(now.start, DEC + timedelta(days=11))
        judged = judge_nights(indoor, outdoor, {}, {}, {}, curves, DESIGN, TZ)
        nights = [n for n in judged.values() if isinstance(n, Night)]
        # Each evening, look at what the card says.
        for day in (first + timedelta(days=i) for i in range(90)):
            seen = [n for n in nights if n.day <= day]
            recent = [
                n
                for n in seen
                if n.day > now.start + timedelta(days=1)
                and n.day > day - timedelta(days=7)
            ][-3:]
            fit = fit_room(seen)
            step = (
                next_step([Tested("a", 20.0, fit, recent)], now.design_flow, 0, DESIGN)
                if fit
                else None
            )
            if step and step.advice in ("lower", "raise"):
                break
        else:
            break
        if day > DEC + timedelta(days=85):
            break
        curves.append(Curve(day, step.flow))
        new = flows(outdoor, curves[-1])
        flow = {h: new[h] if h >= stamp(day) else f for h, f in flow.items()}
    assert len(curves) > 2
    steps = [b.design_flow - a.design_flow for a, b in pairwise(curves)]
    assert min(steps) >= -TEST_STEP
    assert min(n.indoor for n in nights) > 20 - TEST_SAG - 0.8
