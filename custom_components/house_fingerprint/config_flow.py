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
from homeassistant.const import CONF_ENABLED, CONF_NAME, WEEKDAYS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector as sel

from .const import (
    CONF_BURNER,
    CONF_CHANGED_ROOMS,
    CONF_COUNTS,
    CONF_CURVE_SETTING,
    CONF_DAY,
    CONF_DEMAND,
    CONF_DESIGN,
    CONF_DESIGN_FLOW,
    CONF_END,
    CONF_FLOW,
    CONF_GAS_FACTOR,
    CONF_GOAL,
    CONF_HOT_WATER,
    CONF_METERS,
    CONF_MORE_ROOMS,
    CONF_NEW_HEATING,
    CONF_NIGHT_REDUCTION,
    CONF_OFFSET,
    CONF_OUTDOOR,
    CONF_PHONES,
    CONF_PUMP,
    CONF_REMINDER,
    CONF_RETURN,
    CONF_ROOMS,
    CONF_SPREAD,
    CONF_START,
    CONF_TARGET,
    CONF_TEMPERATURE,
    CONF_TIME,
    DEFAULT_DESIGN,
    DEFAULT_DESIGN_FLOW,
    DEFAULT_GAS_FACTOR,
    DEFAULT_SPREAD,
    DEFAULT_TARGET,
    DOMAIN,
    SUBENTRY_CHANGE,
    SUBENTRY_CURVE,
    SUBENTRY_ROOM,
)
from .coordinator import curve_title
from .discovery import (
    BURNER,
    CURVE_SETTING,
    FLOW,
    HOT_WATER,
    RETURN,
    Thermometer,
    describe_rooms,
    find_entity,
    find_thermometers,
    find_water,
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
    vol.Required(CONF_TARGET, default=DEFAULT_TARGET): _number(10, 28, 0.5, "°C"),
    vol.Required(CONF_DESIGN, default=DEFAULT_DESIGN): _number(-40, 10, 0.1, "°C"),
    vol.Optional(CONF_GOAL): _number(25, 75, 1, "°C"),
    vol.Optional(CONF_FLOW): _sensors("temperature", multiple=True),
    vol.Optional(CONF_RETURN): _sensors("temperature", multiple=True),
    vol.Optional(CONF_BURNER): _sensors("energy", multiple=True),
    vol.Optional(CONF_HOT_WATER): _sensors("energy", multiple=True),
    vol.Optional(CONF_CURVE_SETTING): sel.EntitySelector(
        sel.EntitySelectorConfig(domain=[Platform.NUMBER, Platform.SENSOR])
    ),
    vol.Optional(CONF_PUMP): _number(1, 50, 0.1, "kW"),
    vol.Optional(CONF_METERS): _sensors("energy", "gas", multiple=True),
    vol.Required(CONF_GAS_FACTOR, default=DEFAULT_GAS_FACTOR): _number(
        1, 15, 0.1, "kWh/m³"
    ),
}
CURVE = {
    vol.Required(CONF_DESIGN_FLOW, default=DEFAULT_DESIGN_FLOW): _number(
        25, 90, 0.5, "°C"
    ),
    vol.Required(CONF_START): sel.DateSelector(),
    vol.Required(CONF_SPREAD, default=DEFAULT_SPREAD): _number(0, 30, 0.5, "K"),
    vol.Required(CONF_NIGHT_REDUCTION, default=0): _number(0, 30, 0.5, "K"),
}


def _setup_schema(found: list[Thermometer]) -> vol.Schema:
    """The rooms and the outside, filled in as far as they can be found."""
    rooms = [t for t in found if not t.outdoor]
    outdoor = [t.entity_id for t in found if t.outdoor and t.celsius is not None]
    outdoor_key = (
        vol.Required(CONF_OUTDOOR, default=outdoor)
        if outdoor
        else vol.Required(CONF_OUTDOOR)
    )
    fields: dict[vol.Marker, Any] = {}
    if rooms:
        fields[
            vol.Required(CONF_ROOMS, default=[t.entity_id for t in rooms if t.heated])
        ] = sel.SelectSelector(
            sel.SelectSelectorConfig(
                options=[
                    sel.SelectOptionDict(value=t.entity_id, label=t.label)
                    for t in rooms
                ],
                multiple=True,
                mode=sel.SelectSelectorMode.LIST,
            )
        )
    fields[vol.Optional(CONF_MORE_ROOMS)] = _sensors("temperature", multiple=True)
    fields[outdoor_key] = HOUSE[CONF_OUTDOOR]
    fields[vol.Required(CONF_TARGET, default=DEFAULT_TARGET)] = HOUSE[CONF_TARGET]
    fields[vol.Required(CONF_DESIGN, default=DEFAULT_DESIGN)] = HOUSE[CONF_DESIGN]
    return vol.Schema(fields)


ROOM_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): sel.TextSelector(),
        vol.Required(CONF_TEMPERATURE): _sensors("temperature", multiple=True),
        vol.Optional(CONF_TARGET): _number(10, 28, 0.5, "°C"),
        vol.Required(CONF_COUNTS, default=True): sel.BooleanSelector(),
        vol.Optional(CONF_DEMAND): sel.EntitySelector(
            sel.EntitySelectorConfig(domain=Platform.SENSOR)
        ),
    }
)
CURVE_SCHEMA = vol.Schema(
    {**CURVE, vol.Required(CONF_OFFSET, default=0): _number(-20, 20, 0.5, "K")}
)


def _reminder_schema(hass: HomeAssistant, saved: list[str]) -> vol.Schema:
    prefix = "mobile_app_"
    # A saved phone stays in the list when its app is not loaded.
    phones = {
        name
        for name in hass.services.async_services().get("notify", {})
        if name.startswith(prefix)
    }.union(saved)
    return vol.Schema(
        {
            vol.Required(CONF_ENABLED, default=False): sel.BooleanSelector(),
            vol.Optional(CONF_PHONES): sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=[
                        sel.SelectOptionDict(
                            value=name,
                            label=name.removeprefix(prefix).replace("_", " "),
                        )
                        for name in sorted(phones)
                    ],
                    multiple=True,
                )
            ),
            vol.Required(CONF_DAY, default="sun"): sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=WEEKDAYS,
                    translation_key="weekday",
                    mode=sel.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_TIME, default="10:00:00"): sel.TimeSelector(),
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


def _subentry(kind: str, title: str, data: dict[str, Any]) -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_type=kind, title=title, unique_id=None, data=data
    )


class HouseFingerprintConfigFlow(ConfigFlow, domain=DOMAIN):
    """The rooms first, then the heating water."""

    VERSION = 2

    def __init__(self) -> None:
        self._house: dict[str, Any] = {}
        self._rooms: list[str] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            rooms = user_input.pop(CONF_ROOMS, []) + user_input.pop(CONF_MORE_ROOMS, [])
            self._rooms = list(dict.fromkeys(rooms))
            self._house = user_input | {CONF_GAS_FACTOR: DEFAULT_GAS_FACTOR}
            if not self._rooms:
                errors["base"] = "no_rooms"
            elif not user_input[CONF_OUTDOOR]:
                errors[CONF_OUTDOOR] = "no_outdoor"
            else:
                return await self.async_step_water()
        return self.async_show_form(
            step_id="user",
            data_schema=_setup_schema(await find_thermometers(self.hass)),
            errors=errors,
        )

    async def async_step_water(
        self,
        _user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="water", menu_options=["curve", "sensors", "later"]
        )

    async def async_step_curve(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="curve", data_schema=vol.Schema(CURVE))
        curve = user_input | {CONF_OFFSET: 0.0}
        return await self._finish(_subentry(SUBENTRY_CURVE, curve_title(curve), curve))

    async def async_step_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            schema = vol.Schema(
                {
                    vol.Required(CONF_FLOW): HOUSE[CONF_FLOW],
                    **{
                        vol.Optional(key): HOUSE[key]
                        for key in (
                            CONF_RETURN,
                            CONF_BURNER,
                            CONF_HOT_WATER,
                            CONF_CURVE_SETTING,
                        )
                    },
                }
            )
            found = {
                CONF_FLOW: find_water(self.hass, FLOW),
                CONF_RETURN: find_water(self.hass, RETURN),
                CONF_BURNER: find_entity(self.hass, BURNER),
                CONF_HOT_WATER: find_entity(self.hass, HOT_WATER),
            }
            suggested: dict[str, Any] = {k: [v] for k, v in found.items() if v}
            if setting := find_entity(self.hass, CURVE_SETTING, Platform.NUMBER):
                suggested[CONF_CURVE_SETTING] = setting
            return self.async_show_form(
                step_id="sensors",
                data_schema=self.add_suggested_values_to_schema(schema, suggested),
            )
        self._house |= user_input
        return await self._finish()

    async def async_step_later(
        self,
        _user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._finish()

    async def _finish(self, *more: ConfigSubentryData) -> ConfigFlowResult:
        rooms = await describe_rooms(
            self.hass,
            self._rooms,
            self._house[CONF_OUTDOOR],
            self._house[CONF_TARGET],
        )
        return self.async_create_entry(
            title="House Fingerprint",
            data={},
            options=self._house,
            subentries=[
                *(_subentry(SUBENTRY_ROOM, r[CONF_NAME], r) for r in rooms),
                *more,
            ],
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
        errors = {}
        if user_input is not None:
            reminder = user_input[CONF_REMINDER]
            if not user_input[CONF_OUTDOOR]:
                errors[CONF_OUTDOOR] = "no_outdoor"
            elif reminder[CONF_ENABLED] and not reminder.get(CONF_PHONES):
                errors["base"] = "no_phones"
            else:
                return self.async_create_entry(data=user_input)
        saved = self.config_entry.options.get(CONF_REMINDER, {})
        reminder_schema = _reminder_schema(self.hass, saved.get(CONF_PHONES, []))
        schema = vol.Schema(
            {
                **HOUSE,
                vol.Required(CONF_REMINDER): section(
                    reminder_schema, {"collapsed": "base" not in errors}
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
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
    """Adding a room takes its thermometer. The rest is found, and can be changed."""

    def _schema(self) -> vol.Schema:
        return ROOM_SCHEMA

    def _errors(self, data: Mapping[str, Any]) -> dict[str, str]:
        if not data[CONF_TEMPERATURE]:
            return {CONF_TEMPERATURE: "no_thermometer"}
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema(
                    {vol.Required(CONF_TEMPERATURE): _sensors("temperature")}
                ),
            )
        (room,) = await describe_rooms(
            self.hass,
            [user_input[CONF_TEMPERATURE]],
            self._get_entry().options[CONF_OUTDOOR],
            self._get_entry().options.get(CONF_TARGET, DEFAULT_TARGET),
        )
        return self.async_create_entry(title=room[CONF_NAME], data=room)


class CurveFlow(_SubentryFlow):
    def _schema(self) -> vol.Schema:
        return CURVE_SCHEMA

    def _title(self, data: Mapping[str, Any]) -> str:
        return curve_title(data)


class ChangeFlow(_SubentryFlow):
    def _schema(self) -> vol.Schema:
        return _change_schema(self._get_entry())

    def _errors(self, data: Mapping[str, Any]) -> dict[str, str]:
        # ISO dates sort as text.
        if data[CONF_END] < data[CONF_START]:
            return {CONF_END: "end_before_start"}
        same = [
            s.subentry_id
            for s in self._get_entry().subentries.values()
            if s.subentry_type == SUBENTRY_CHANGE
            and s.title == data[CONF_NAME]
            and s.subentry_id != self.context.get("subentry_id")
        ]
        return {CONF_NAME: "same_name"} if same else {}
