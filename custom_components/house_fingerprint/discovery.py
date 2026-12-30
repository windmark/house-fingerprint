"""Finds the thermometers of a home, so that nobody has to pick them from a long
list. Home Assistant knows the area of each sensor; most areas have several, and
only one of them is worth using."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta
from statistics import fmean
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import CONF_NAME, Platform, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import CONF_DEMAND, CONF_TARGET, CONF_TEMPERATURE, DOMAIN

OUTDOOR = re.compile(
    r"outside|outdoor|balcon|balkon|au(ß|ss)en|drau(ß|ss)en|garden"
    r"|(?<!winter)(?<!kinder)garten"
    r"|terras|terrac|patio|yard|utomhus|zewn[ąa]trz",
    re.IGNORECASE,
)
FLOW = re.compile(r"(?<![a-z])(cur)?flow_?temp|vorlauf|supply_?temp", re.IGNORECASE)
RETURN = re.compile(r"(?<![a-z])ret(urn)?_?temp|r(ü|ue)cklauf", re.IGNORECASE)
BURNER = re.compile(r"nrg_?total", re.IGNORECASE)
HOT_WATER = re.compile(r"dhw_?nrg", re.IGNORECASE)
CURVE_SETTING = re.compile(r"hc1_?designtemp", re.IGNORECASE)
DEMAND = re.compile(r"heating_(power|demand)|valve_(position|opening)", re.IGNORECASE)

# A room that is colder than this is probably not heated.
HEATED = 18.0
# A room that is usually this much warmer than the others, in K, gets a target of
# its own, up to the second number. A colder one gets none: that can be the best
# that the room gets, which is what the results must show.
WARMER = 1.0
WARMEST = 23.0
USUAL = timedelta(days=30)
# Stands in for a sensor that has not reported since a restart.
RECENT = timedelta(days=3)
WINTER = 12.0


@dataclass(frozen=True)
class Thermometer:
    entity_id: str
    area: str
    device: str
    celsius: float | None
    # Has a humidity sensor beside it, and no valve or heater
    is_room_sensor: bool
    outdoor: bool

    @property
    def label(self) -> str:
        now = "no data" if self.celsius is None else f"{self.celsius:.1f} °C"
        return f"{self.area}, {now} ({self.device})"

    @property
    def heated(self) -> bool:
        return self.celsius is not None and self.celsius >= HEATED


def _device_class(entry: er.RegistryEntry) -> str | None:
    return entry.device_class or entry.original_device_class


def _celsius(hass: HomeAssistant, entity_id: str) -> float | None:
    state = hass.states.get(entity_id)
    try:
        return TemperatureConverter.convert(
            float(state.state),  # type: ignore[union-attr]
            state.attributes.get("unit_of_measurement"),  # type: ignore[union-attr]
            UnitOfTemperature.CELSIUS,
        )
    except AttributeError, ValueError, HomeAssistantError:
        return None


def _area(hass: HomeAssistant, entry: er.RegistryEntry) -> str | None:
    device = entry.device_id and dr.async_get(hass).async_get(entry.device_id)
    area_id = entry.area_id or (device.area_id if device else None)
    area = area_id and ar.async_get(hass).async_get_area(area_id)
    return area.name if area else None


async def find_thermometers(hass: HomeAssistant) -> list[Thermometer]:
    """The best thermometer of each area, by name of the area."""
    registry = er.async_get(hass)
    beside: dict[str, set[str | None]] = defaultdict(set)
    for entry in registry.entities.values():
        if entry.device_id:
            beside[entry.device_id].add(
                _device_class(entry)
                if entry.domain == Platform.SENSOR
                else entry.domain
            )

    areas: dict[str, list[Thermometer]] = defaultdict(list)
    for entry in registry.entities.values():
        if (
            entry.domain != Platform.SENSOR
            or _device_class(entry) != SensorDeviceClass.TEMPERATURE
            or entry.platform == DOMAIN
            or entry.disabled
            or entry.hidden
            or entry.entity_category
            or not (area := _area(hass, entry))
        ):
            continue
        siblings = beside.get(entry.device_id or "", set())
        device = entry.device_id and dr.async_get(hass).async_get(entry.device_id)
        name = (device.name_by_user or device.name) if device else None
        areas[area].append(
            Thermometer(
                entry.entity_id,
                area,
                name or entry.name or entry.original_name or entry.entity_id,
                _celsius(hass, entry.entity_id),
                SensorDeviceClass.HUMIDITY in siblings
                and Platform.CLIMATE not in siblings,
                bool(OUTDOOR.search(f"{area} {entry.entity_id}")),
            )
        )
    silent = {t.entity_id for a in areas.values() for t in a if t.celsius is None}
    recent = await _usual(hass, silent, RECENT) if silent else {}
    for area, found in areas.items():
        areas[area] = [
            replace(t, celsius=recent.get(t.entity_id)) if t.celsius is None else t
            for t in found
        ]
    return [
        min(
            found,
            key=lambda t: (not t.is_room_sensor, t.celsius is None, t.entity_id),
        )
        for _, found in sorted(areas.items())
    ]


def find_water(hass: HomeAssistant, pattern: re.Pattern[str]) -> str | None:
    """A sensor of the flow or the return temperature, by its name."""
    return next(
        (
            state.entity_id
            for state in hass.states.async_all(Platform.SENSOR)
            if state.attributes.get("device_class") == SensorDeviceClass.TEMPERATURE
            and pattern.search(state.entity_id)
            # This integration's own results
            and not state.entity_id.endswith("_needed_flow_temperature")
        ),
        None,
    )


def find_entity(
    hass: HomeAssistant, pattern: re.Pattern[str], domain: Platform = Platform.SENSOR
) -> str | None:
    """An entity by its name, as EMS-ESP names them."""
    return next(
        (e for e in hass.states.async_entity_ids(domain) if pattern.search(e)), None
    )


def room_name(hass: HomeAssistant, entity_id: str) -> str:
    """The area of a thermometer, or else its own name."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry and (area := _area(hass, entry)):
        return area
    state = hass.states.get(entity_id)
    return state.name if state else entity_id


def _find_demand(hass: HomeAssistant, room: str) -> str | None:
    """The valve or heating demand of a room, in %, by its area or its device."""
    registry = er.async_get(hass)
    for state in hass.states.async_all(Platform.SENSOR):
        if state.attributes.get("unit_of_measurement") != "%" or not DEMAND.search(
            state.entity_id
        ):
            continue
        entry = registry.async_get(state.entity_id)
        if not entry:
            continue
        device = entry.device_id and dr.async_get(hass).async_get(entry.device_id)
        if room in (
            _area(hass, entry),
            (device.name_by_user or device.name) if device else None,
        ):
            return state.entity_id
    return None


async def _usual(
    hass: HomeAssistant, entity_ids: set[str], period: timedelta = USUAL
) -> dict[str, float]:
    """The mean temperature of each sensor in the last days or weeks."""
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        dt_util.utcnow() - period,
        None,
        entity_ids,
        "day",
        {"temperature": UnitOfTemperature.CELSIUS},
        {"mean"},
    )
    return {
        entity_id: fmean(means)
        for entity_id, days in rows.items()
        if (means := [m for d in days if (m := d.get("mean")) is not None])
    }


async def describe_rooms(
    hass: HomeAssistant, thermometers: list[str], outdoor: list[str], wanted: float
) -> list[dict[str, Any]]:
    """The settings of a room for each thermometer. A room that is kept warmer in
    winter, like a bathroom, gets its own target.

    wanted: the temperature that all other rooms should have."""
    usual = await _usual(hass, {*thermometers, *outdoor})
    outside = [usual[e] for e in outdoor if e in usual]
    winter = bool(outside) and min(outside) < WINTER
    rooms = []
    for entity_id in thermometers:
        name = room_name(hass, entity_id)
        room: dict[str, Any] = {CONF_NAME: name, CONF_TEMPERATURE: [entity_id]}
        if winter and usual.get(entity_id, 0.0) >= wanted + WARMER:
            room[CONF_TARGET] = round(min(usual[entity_id], WARMEST) * 2) / 2
        if demand := _find_demand(hass, name):
            room[CONF_DEMAND] = demand
        rooms.append(room)
    return rooms
