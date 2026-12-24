"""Actions: read the results, and note the gas meter by hand."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType, json_loads_object

from .const import DOMAIN
from .coordinator import FingerprintCoordinator

ATTR_VALUE = "value"
ATTR_TIME = "time"
ATTR_REPLACES = "replaces"
# No house burns more gas than this, in m³ a day. A missing decimal point does.
MOST_GAS = 100.0


def _coordinator(hass: HomeAssistant) -> FingerprintCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            coordinator: FingerprintCoordinator = entry.runtime_data
            return coordinator
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="not_loaded"
    )


def _hour(call: ServiceCall, attribute: str = ATTR_TIME) -> int:
    """The full hour before the reading, as statistics are hourly."""
    time = call.data.get(attribute)
    now = dt_util.utcnow().timestamp()
    stamp = dt_util.as_utc(time).timestamp() if time else now
    if stamp > now:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="future_reading"
        )
    return int(stamp // 3600) * 3600


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def get_results(_call: ServiceCall) -> ServiceResponse:
        # Dates become text, so the answer can go over the WebSocket.
        result: JsonObjectType = json_loads_object(json_dumps(_coordinator(hass).data))
        return result

    async def add_reading(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        time, value = _hour(call), call.data[ATTR_VALUE]
        others = dict(coordinator.readings)
        if ATTR_REPLACES in call.data:
            if others.pop(_hour(call, ATTR_REPLACES), None) is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="no_such_reading"
                )
            if time in others:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="reading_exists"
                )
        others.pop(time, None)
        for t, v in sorted(others.items()):
            if (v > value) if t < time else (v < value):
                day = dt_util.as_local(dt_util.utc_from_timestamp(t))
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="reading_out_of_order",
                    translation_placeholders={
                        "value": f"{v:.10g}",
                        "date": f"{day.day} {day:%B %Y}",
                    },
                )
            if abs(v - value) > MOST_GAS * max(1.0, abs(t - time) / 86400):
                rate = abs(v - value) / max(1.0, abs(t - time) / 86400)
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="too_much_gas",
                    translation_placeholders={"rate": f"{rate:.0f}"},
                )
        await coordinator.async_save_readings(others | {time: value})

    async def remove_reading(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        time = _hour(call)
        if time not in coordinator.readings:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_such_reading"
            )
        await coordinator.async_save_readings(
            {t: v for t, v in coordinator.readings.items() if t != time}
        )

    hass.services.async_register(
        DOMAIN,
        "get_results",
        get_results,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "add_meter_reading",
        add_reading,
        schema=vol.Schema(
            {
                vol.Required(ATTR_VALUE): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=1e9)
                ),
                vol.Optional(ATTR_TIME): cv.datetime,
                vol.Optional(ATTR_REPLACES): cv.datetime,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "remove_meter_reading",
        remove_reading,
        schema=vol.Schema({vol.Required(ATTR_TIME): cv.datetime}),
    )
