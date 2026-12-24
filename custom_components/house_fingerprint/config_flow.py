"""Settings: the house, and a subentry for each room, heating curve and change."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector as sel

from .const import (
    CONF_CHANGED_ROOMS,
    CONF_DEMAND,
    CONF_DESIGN,
    CONF_DESIGN_FLOW,
    CONF_END,
    CONF_FLOW,
    CONF_GAS_FACTOR,
    CONF_METERS,
    CONF_NEW_HEATING,
    CONF_OFFSET,
    CONF_OUTDOOR,
    CONF_RETURN,
    CONF_ROOMS,
    CONF_SPREAD,
    CONF_START,
    CONF_TARGET,
    CONF_TEMPERATURE,
    DEFAULT_DESIGN,
    DEFAULT_GAS_FACTOR,
    DEFAULT_SPREAD,
    DEFAULT_TARGET,
    DOMAIN,
    SUBENTRY_CHANGE,
    SUBENTRY_CURVE,
    SUBENTRY_ROOM,
)


def _sensors(*device_classes: str, multiple: bool = False) -> sel.EntitySelector:
    return sel.EntitySelector(
        sel.EntitySelectorConfig(
            filter=sel.EntityWithDeviceFilterSelectorConfig(
                domain=Platform.SENSOR, device_class=list(device_classes)
            ),
            multiple=multiple,
        )
    )


def _number(low: float, high: float, step: float, unit: str) -> vol.All:
    return vol.All(
        sel.NumberSelector(
            sel.NumberSelectorConfig(
                min=low,
                max=high,
                step=step,
                unit_of_measurement=unit,
                mode=sel.NumberSelectorMode.BOX,
            )
        ),
        vol.Coerce(float),
    )


HOUSE = {
    vol.Required(CONF_OUTDOOR): _sensors("temperature", multiple=True),
    vol.Required(CONF_DESIGN, default=DEFAULT_DESIGN): _number(-40, 10, 0.1, "°C"),
    vol.Optional(CONF_FLOW): _sensors("temperature"),
    vol.Optional(CONF_RETURN): _sensors("temperature"),
    vol.Optional(CONF_METERS): _sensors("energy", "gas", multiple=True),
    vol.Required(CONF_GAS_FACTOR, default=DEFAULT_GAS_FACTOR): _number(
        1, 15, 0.1, "kWh/m³"
    ),
}
SETUP_SCHEMA = vol.Schema(
    {**HOUSE, vol.Required(CONF_ROOMS): _sensors("temperature", multiple=True)}
)
ROOM_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): sel.TextSelector(),
        vol.Required(CONF_TEMPERATURE): _sensors("temperature"),
        vol.Required(CONF_TARGET, default=DEFAULT_TARGET): _number(10, 28, 0.5, "°C"),
        vol.Optional(CONF_DEMAND): sel.EntitySelector(
            sel.EntitySelectorConfig(domain=Platform.SENSOR)
        ),
    }
)
CURVE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_START): sel.DateSelector(),
        vol.Required(CONF_DESIGN_FLOW): _number(25, 90, 0.5, "°C"),
        vol.Required(CONF_OFFSET, default=0): _number(-20, 20, 0.5, "K"),
        vol.Required(CONF_SPREAD, default=DEFAULT_SPREAD): _number(0, 30, 0.5, "K"),
    }
)


def _change_schema(entry: ConfigEntry) -> vol.Schema:
    rooms = [
        sel.SelectOptionDict(value=s.subentry_id, label=s.title)
        for s in entry.subentries.values()
        if s.subentry_type == SUBENTRY_ROOM
    ]
    return vol.Schema(
        {
            vol.Required(CONF_NAME): sel.TextSelector(),
            vol.Required(CONF_START): sel.DateSelector(),
            vol.Required(CONF_END): sel.DateSelector(),
            vol.Required(CONF_NEW_HEATING, default=False): sel.BooleanSelector(),
            vol.Optional(CONF_CHANGED_ROOMS): sel.SelectSelector(
                sel.SelectSelectorConfig(options=rooms, multiple=True)
            ),
        }
    )


def _room_name(hass: HomeAssistant, entity_id: str) -> str:
    """The area of a thermometer, or else its own name."""
    if entity := er.async_get(hass).async_get(entity_id):
        device = entity.device_id and dr.async_get(hass).async_get(entity.device_id)
        area_id = entity.area_id or (device.area_id if device else None)
        if area_id and (area := ar.async_get(hass).async_get_area(area_id)):
            return area.name
    state = hass.states.get(entity_id)
    return state.name if state else entity_id


class HouseFingerprintConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=SETUP_SCHEMA)
        rooms = [
            ConfigSubentryData(
                subentry_type=SUBENTRY_ROOM,
                title=(name := _room_name(self.hass, entity_id)),
                unique_id=None,
                data={
                    CONF_NAME: name,
                    CONF_TEMPERATURE: entity_id,
                    CONF_TARGET: DEFAULT_TARGET,
                },
            )
            for entity_id in user_input.pop(CONF_ROOMS)
        ]
        return self.async_create_entry(
            title="House Fingerprint", data={}, options=user_input, subentries=rooms
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:  # noqa: ARG004
        return HouseOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls,
        config_entry: ConfigEntry,  # noqa: ARG003
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {
            SUBENTRY_ROOM: RoomFlow,
            SUBENTRY_CURVE: CurveFlow,
            SUBENTRY_CHANGE: ChangeFlow,
        }


class HouseOptionsFlow(OptionsFlow):
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(HOUSE), self.config_entry.options
            ),
        )


class _SubentryFlow(ConfigSubentryFlow):
    """One form, to add a subentry and to change it."""

    def _schema(self) -> vol.Schema:
        raise NotImplementedError

    def _title(self, data: Mapping[str, Any]) -> str:
        return str(data[CONF_NAME])

    def _errors(self, _data: Mapping[str, Any]) -> dict[str, str]:
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self._step("user", user_input, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self._step(
            "reconfigure", user_input, self._get_reconfigure_subentry().data
        )

    def _step(
        self,
        step: str,
        user_input: dict[str, Any] | None,
        current: Mapping[str, Any] | None,
    ) -> SubentryFlowResult:
        errors = self._errors(user_input) if user_input is not None else {}
        if user_input is None or errors:
            return self.async_show_form(
                step_id=step,
                data_schema=self.add_suggested_values_to_schema(
                    self._schema(), user_input or current
                ),
                errors=errors,
            )
        title = self._title(user_input)
        if current is None:
            return self.async_create_entry(title=title, data=user_input)
        return self.async_update_and_abort(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            title=title,
            data=user_input,
        )


class RoomFlow(_SubentryFlow):
    def _schema(self) -> vol.Schema:
        return ROOM_SCHEMA


class CurveFlow(_SubentryFlow):
    def _schema(self) -> vol.Schema:
        return CURVE_SCHEMA

    def _title(self, data: Mapping[str, Any]) -> str:
        return f"{data[CONF_DESIGN_FLOW]:g} °C from {data[CONF_START]}"


class ChangeFlow(_SubentryFlow):
    def _schema(self) -> vol.Schema:
        return _change_schema(self._get_entry())

    def _errors(self, data: Mapping[str, Any]) -> dict[str, str]:
        # ISO dates sort as text.
        if data[CONF_END] < data[CONF_START]:
            return {CONF_END: "end_before_start"}
        return {}
