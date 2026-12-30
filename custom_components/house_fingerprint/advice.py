"""The report in words: what to do next, and a summary to send to somebody."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from . import core

type Report = dict[str, Any]

# Asked for this long after a change
CURVE_QUESTION = timedelta(days=60)
READING_AGE = timedelta(days=10)
# Once the boiler is calibrated, a reading only keeps it so.
CALIBRATED_AGE = timedelta(days=35)


def _day(day: date) -> str:
    return f"{day.day} {day:%B}"


def _names(rooms: list[Report]) -> str:
    names = [r["name"] for r in rooms]
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def curve_text(step: core.Step, *, entered: bool) -> str:
    """entered: the curve was typed in, so a new one must be too."""
    now = f"{step.current:g} °C" if step.current is not None else ""
    if step.advice == "wait":
        return (
            f"{step.nights} of {core.TEST_NIGHTS} good nights with the present "
            "setting. Leave the heating curve as it is until then."
        )
    wish = f"{step.room} is at {step.temperature:.1f} °C at night"
    if step.advice == "raise":
        return (
            f"{wish}, and you want {step.target:g} °C. First open its valve fully. "
            f"If that does not help, raise the heating curve from {now} to "
            f"{step.flow:g} °C."
        )
    if step.advice == "mild":
        return (
            "It is too mild outside for a test. The rooms are warm enough with "
            f"{now}. Colder nights are needed to say more."
        )
    if step.advice == "goal":
        return f"The heating curve is at {now}, and no lower setting is useful."
    if step.advice == "limit":
        return (
            f"Stay at {now}. With 1 °C less, {step.room} would get only about "
            f"{step.temperature:.1f} °C at night, and you want {step.target:g} °C."
        )
    text = (
        f"Set the heating curve from {now} to {step.flow:g} °C on the coldest day, "
        f"with all valves open. In weather like now, {step.room} should then get "
        f"about {step.temperature:.1f} °C at night. If a room gets colder than you "
        f"like, for example in frost, go back. After {core.TEST_NIGHTS} good nights, "
        "the next step is shown here."
    )
    if entered:
        text += " Add the new setting as a heating curve on the same day."
    return text


def next_steps(report: Report, today: date) -> list[str]:
    """What only a person can do, the most urgent first."""
    steps = []
    rooms = [r for r in report["rooms"] if r["counts"]]
    house, curve = report["house"], report["curve"]
    if report["silent_sensors"]:
        steps.append(
            f"Check the sensors without data: {', '.join(report['silent_sensors'])}."
        )
    if not report["knows_flow"]:
        steps.append(report["detail"])

    done = [c for c in report["changes"] if c["done"]]
    if (
        done
        and curve
        and curve["start"] < done[-1]["start"]
        and today - done[-1]["end"] < CURVE_QUESTION
    ):
        steps.append(
            f"Is the heating curve still {curve['design_flow']:g} °C? If you changed "
            f"it after {done[-1]['name']}, add the new setting. Without it, the "
            "comparison is wrong."
        )
    for change in report["changes"]:
        if change["done"]:
            continue
        if change["started"]:
            steps.append(
                f"{change['name']}: leave the thermometers where they are. If the "
                "work takes longer, change its last day."
            )
            continue
        if missing := [r for r in rooms if r["nights"] < r["nights_needed"]]:
            steps.append(
                f"Before {change['name']} on {_day(change['start'])}: "
                f"cold nights with an open valve are missing for {_names(missing)}."
            )
        if not house["has_meter"] and house["periods"] < house["periods_needed"]:
            steps.append(
                f"Before {change['name']}: {house['periods']} of "
                f"{house['periods_needed']} cold weeks have a gas reading."
            )

    closed = [
        r
        for r in rooms
        if "needed_flow" not in r
        and r["skipped"].get("valve_closed", 0) > r["nights"] / 2
    ]
    if closed:
        steps.append(
            f"Open the valve of {_names(closed)} fully, day and night. Nights with a "
            "closed valve do not count. If you keep a room cool on purpose, switch "
            "off that it counts for the house."
        )
    boiler = report["boiler"]
    calibrated = bool(boiler and boiler["calibrated"])
    asked = False
    if boiler and not calibrated and not house["has_meter"]:
        first = boiler["first_reading"]
        again = _read_on(first) + timedelta(days=7) if first else None
        if again is None:
            steps.append(
                "Read the gas meter now, and again in a week. Then the energy that "
                "your boiler counts is as exact as the meter."
            )
            asked = True
        elif today >= again:
            steps.append("Read the gas meter. Then your boiler is calibrated.")
            asked = True
    age = CALIBRATED_AGE if calibrated else READING_AGE
    if (
        not asked
        and house["readings"]
        and not house["has_meter"]
        and not report["mild"]
        and (last := _read_on(house["readings"][-1]["time"])) <= today - age
    ):
        steps.append(f"Read the gas meter. The last reading is from {_day(last)}.")
    if not report["has_water_sensor"] and any(
        r.get("source") == "curve" for r in rooms
    ):
        steps.append(
            "Add sensors for the flow and return temperature. They make the results "
            "about twice as certain."
        )
    return steps


def pump_text(pump: Report, design: float) -> str:
    size = f"A heat pump with {pump['output']:g} kW at −7 °C"
    if not pump["missing"]:
        return f"{size} heats this house alone, also at {design:g} °C."
    text = (
        f"{size} heats this house alone down to about {pump['alone']:.0f} °C. At "
        f"{design:g} °C, about {pump['missing']:.1f} kW are missing. This is the house "
        "as it was measured, before any work that is still planned."
    )
    return text.replace(" -", " −")


def _read_on(stamp: int) -> date:
    return dt_util.as_local(dt_util.utc_from_timestamp(stamp)).date()


def summary(report: Report, today: date) -> str:
    """Plain text, for an installer or an energy consultant, and as a record."""
    design = f"{report['design_temperature']:g} °C"
    lines = [
        f"House Fingerprint, {_day(today)} {today.year}",
        "Measured from room temperatures at night. This is not a heat load "
        "calculation. ± is the 95 % range.",
        "",
        f"FLOW TEMPERATURE AT {design} OUTSIDE",
    ]
    ready = sorted(
        (r for r in report["rooms"] if "needed_flow" in r),
        key=lambda r: -r["needed_flow"],
    )
    for r in ready:
        notes = [
            f"{r['fit_nights']} nights, the coldest day at {r['coldest_night']:.0f} °C"
        ]
        if not r["counts"]:
            notes.append("not counted for the house")
        if r["held_back"]:
            notes.append("can be lower: the valve or the water did not follow")
        if r["outdated"]:
            notes.append("before the last change")
        most = "at most " if r["held_back"] else ""
        lines.append(
            f"- {r['name']}: {most}{r['needed_flow']:.0f} ± "
            f"{r['needed_flow_error']:.0f} °C for {r['target']:g} °C inside "
            f"({'; '.join(notes)})"
        )
    if waiting := [r for r in report["rooms"] if "needed_flow" not in r]:
        lines.append(f"- Not measured yet: {_names(waiting)}")

    if curve := report["curve"]:
        lines.append(
            f"The water temperature comes from the heating curve: "
            f"{curve['design_flow']:g} °C at {design}, set on "
            f"{_day(curve['start'])} {curve['start'].year}."
        )
    elif report["knows_flow"]:
        lines.append("The water temperature is measured.")

    house = report["house"]
    lines += ["", "WHOLE HOUSE"]
    if "heat_loss" in house:
        old = " (before the last change)" if house["outdated"] else ""
        lines += [
            f"- Heat load at {design}, with hot water: {house['heat_load']:.1f} ± "
            f"{house['heat_load_error']:.1f} kW{old}",
            f"- Heat loss: {house['heat_loss']:.0f} ± "
            f"{house['heat_loss_error']:.0f} W/K{old}",
            "- The kW and W/K also depend on the heat from 1 m³ of gas, which is not "
            "in the ±.",
        ]
    else:
        lines.append("- Not measured yet")

    if pump := house.get("pump"):
        lines.append(f"- {pump['text']}")

    if (boiler := report["boiler"]) and "gas" in boiler:
        lines += ["", f"BOILER, LAST {boiler['days']:.0f} DAYS"]
        sure = "" if boiler["calibrated"] else ", not compared with the gas meter yet"
        lines.append(f"- Gas: {boiler['gas']:.1f} m³ a day{sure}")
        if boiler["hot_water"] is not None:
            lines.append(f"- For hot water: {boiler['hot_water'] * 100:.0f} %")
        if boiler["efficiency"] is not None:
            lines.append(
                f"- Efficiency: about {boiler['efficiency'] * 100:.0f} ± "
                f"{boiler['efficiency_error'] * 100:.0f} % of the energy in the gas, "
                f"estimated from a return temperature of {boiler['back']:.0f} °C"
            )

    effects = [("Whole house, heat needed", c) for c in house["comparisons"]] + [
        (f"{r['name']}, heat lost", c)
        for r in report["rooms"]
        for c in r["comparisons"]
        if not c["changed_room"]
    ]
    if report["changes"]:
        lines += ["", "CHANGES"]
        lines += [
            f"- {c['name']}: {_day(c['start'])} to {_day(c['end'])} {c['end'].year}"
            for c in report["changes"]
        ]
    for name, c in effects:
        if c["heat_loss"] is None:
            continue
        unclear = "" if c["clear"] else ", not clear"
        lines.append(
            f"- {name}, after {' and '.join(c['changes'])}: "
            f"{c['heat_loss'] * 100:+.0f} % ± {c['error'] * 100:.0f} %{unclear}"
        )
    if house["readings"]:
        lines += ["", "GAS METER"]
        lines += [
            f"- {_read_on(x['time']).isoformat()}: {x['value']:.10g} m³"
            for x in house["readings"]
        ]
    return "\n".join(lines)
