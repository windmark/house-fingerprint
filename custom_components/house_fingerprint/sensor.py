"""The results as sensors."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_BURNER, CONF_PUMP, DOMAIN, SUBENTRY_ROOM
from .coordinator import FingerprintConfigEntry, FingerprintCoordinator, Report


@dataclass(frozen=True, kw_only=True)
class ReportDescription(SensorEntityDescription):
    value: Callable[[Report], float | str | None]
    details: Callable[[Report], Mapping[str, Any]] = lambda _: {}


HOUSE = (
    ReportDescription(
        key="needed_flow",
        translation_key="needed_flow",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda r: r["needed_flow"],
        details=lambda r: {
            "error": _round(r.get("needed_flow_error")),
            "limiting_room": r["limiting_room"],
            "outdated": r.get("outdated"),
            "design_temperature": r["design_temperature"],
        },
    ),
    ReportDescription(
        key="limiting_room",
        translation_key="limiting_room",
        value=lambda r: r["limiting_room"],
    ),
    ReportDescription(
        key="heat_loss",
        translation_key="heat_loss",
        native_unit_of_measurement="W/K",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda r: r["house"].get("heat_loss"),
        details=lambda r: {
            "error": _round(r["house"].get("heat_loss_error")),
            "periods": r["house"].get("fit_periods", r["house"]["periods"]),
            "outdated": r["house"].get("outdated"),
        },
    ),
    ReportDescription(
        key="heat_load",
        translation_key="heat_load",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=lambda r: r["house"].get("heat_load"),
        details=lambda r: {
            "error": _round(r["house"].get("heat_load_error")),
            "design_temperature": r["design_temperature"],
        },
    ),
    ReportDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=["ready", "collecting", "no_water", "no_data"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda r: r["status"],
        details=lambda r: {
            "detail": r["detail"],
            "first_result": r["first_result"],
            "nights": {x["name"]: x["nights"] for x in r["rooms"]},
            "gas_readings": len(r["house"]["readings"]),
            "silent_sensors": r["silent_sensors"],
            "next_steps": r["next_steps"],
            "curve_advice": r["test"]["text"],
        },
    ),
)

BOILER = (
    ReportDescription(
        key="gas_per_day",
        translation_key="gas_per_day",
        native_unit_of_measurement="m³/d",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=lambda r: _boiler(r, "gas"),
        details=lambda r: {
            "calibrated": _boiler(r, "calibrated"),
            "days": _round(_boiler(r, "days")),
        },
    ),
    ReportDescription(
        key="hot_water_share",
        translation_key="hot_water_share",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda r: _percent(_boiler(r, "hot_water")),
    ),
    ReportDescription(
        key="boiler_efficiency",
        translation_key="boiler_efficiency",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda r: _percent(_boiler(r, "efficiency")),
        details=lambda r: {
            "error": _percent(_boiler(r, "efficiency_error")),
            "return_temperature": _round(_boiler(r, "back")),
        },
    ),
)

PUMP = ReportDescription(
    key="heat_pump_alone",
    translation_key="heat_pump_alone",
    device_class=SensorDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    state_class=SensorStateClass.MEASUREMENT,
    suggested_display_precision=0,
    value=lambda r: r["house"].get("pump", {}).get("alone"),
    details=lambda r: {
        "missing_on_the_coldest_day": _round(r["house"].get("pump", {}).get("missing"))
    },
)

ROOM = (
    ReportDescription(
        key="room_needed_flow",
        translation_key="room_needed_flow",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda r: r.get("needed_flow"),
        details=lambda r: {
            "error": _round(r.get("needed_flow_error")),
            "nights": r.get("fit_nights", r["nights"]),
            "outdated": r.get("outdated"),
            # Then it needs cooler water than this.
            "valve_holds_back": r.get("held_back"),
            "coldest_night": _round(r.get("coldest_night")),
            "target_temperature": r["target"],
            "counts_for_the_house": r["counts"],
        },
    ),
    ReportDescription(
        key="room_nights",
        translation_key="room_nights",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda r: r["nights"],
        details=lambda r: {
            "nights_needed": r["nights_needed"],
            **{f"skipped_{reason}": n for reason, n in r["skipped"].items()},
        },
    ),
)


def _boiler(report: Report, key: str) -> Any:
    return (report["boiler"] or {}).get(key)


def _percent(share: float | None) -> float | None:
    return None if share is None else round(share * 100, 1)


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FingerprintConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    house = [
        *HOUSE,
        *(BOILER if entry.options.get(CONF_BURNER) else ()),
        *((PUMP,) if entry.options.get(CONF_PUMP) else ()),
    ]
    sensors = [ReportSensor(coordinator, d) for d in house] + [
        ReportSensor(coordinator, d, subentry.subentry_id)
        for d in ROOM
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_ROOM
    ]
    _tidy(hass, entry, {sensor.unique_id for sensor in sensors})
    async_add_entities(sensors)


def _tidy(
    hass: HomeAssistant, entry: FingerprintConfigEntry, current: set[str | None]
) -> None:
    """Remove the sensors of removed rooms, and the devices that each room had
    before version 0.3."""
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if (DOMAIN, entry.entry_id) not in device.identifiers:
            devices.async_remove_device(device.id)
    entities = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        if entity.unique_id not in current:
            entities.async_remove(entity.entity_id)


class ReportSensor(CoordinatorEntity[FingerprintCoordinator], SensorEntity):
    """One number of the report, of the house or of a room."""

    entity_description: ReportDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: FingerprintCoordinator,
        description: ReportDescription,
        room: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._room = room
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{room or entry_id}_{description.key}"
        if room:
            self._attr_translation_placeholders = {"room": self._part["name"]}
        # One device: Home Assistant asks for the area of each new device, and
        # nobody wants to answer that for every room.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="House Fingerprint",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def _part(self) -> Report:
        report = self.coordinator.data
        if self._room is None:
            return report
        room: Report = next(r for r in report["rooms"] if r["id"] == self._room)
        return room

    @property
    def native_value(self) -> float | str | None:
        return self.entity_description.value(self._part)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        return self.entity_description.details(self._part)
