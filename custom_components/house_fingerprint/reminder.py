"""A weekly notification that asks for the gas meter, and takes the reply."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from homeassistant.const import CONF_ENABLED, WEEKDAYS
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import CONF_DAY, CONF_PHONES, CONF_REMINDER, CONF_TIME, DOMAIN
from .coordinator import FingerprintConfigEntry

_LOGGER = logging.getLogger(__name__)
ACTION = "HOUSE_FINGERPRINT_READING"
EVENT = "mobile_app_notification_action"
TITLE = "Gas meter"


def _last(entry: FingerprintConfigEntry) -> tuple[int, float] | None:
    return max(entry.runtime_data.readings.items(), default=None)


def _date(stamp: int) -> str:
    day = dt_util.as_local(dt_util.utc_from_timestamp(stamp))
    return f"{day.day} {day:%B}"


def async_setup_reminder(hass: HomeAssistant, entry: FingerprintConfigEntry) -> None:
    settings = entry.options.get(CONF_REMINDER, {})
    if not settings.get(CONF_ENABLED):
        return

    async def send(message: str, *, ask: bool) -> None:
        # The same tag, so an answer takes the place of the question.
        data: dict[str, Any] = {"tag": DOMAIN}
        if ask:
            data["actions"] = [
                {
                    "action": ACTION,
                    "title": "Enter reading",
                    "behavior": "textInput",
                    "textInputButtonTitle": "Save",
                    "textInputPlaceholder": "m³",
                }
            ]
        for phone in settings[CONF_PHONES]:
            try:
                await hass.services.async_call(
                    "notify",
                    phone,
                    {"title": TITLE, "message": message, "data": data},
                    blocking=True,
                )
            except HomeAssistantError as err:
                _LOGGER.warning("No gas meter notification to %s: %s", phone, err)

    async def remind(now: datetime) -> None:
        if WEEKDAYS[now.weekday()] != settings[CONF_DAY]:
            return
        message = "What does the gas meter show?"
        if last := _last(entry):
            message += f" Last: {last[1]:.10g} m³ on {_date(last[0])}."
        await send(message, ask=True)

    async def reply(event: Event) -> None:
        if event.data.get("action") != ACTION:
            return
        text = re.sub(r"\s|m[³3]$", "", str(event.data.get("reply_text") or ""))
        if not re.fullmatch(r"\d+([.,]\d+)?", text):
            await send("That is not a number. Type it like 12345.6.", ask=True)
            return
        before = _last(entry)
        try:
            await hass.services.async_call(
                DOMAIN,
                "add_meter_reading",
                {"value": float(text.replace(",", "."))},
                blocking=True,
            )
        except ServiceValidationError as err:
            await send(f"Not saved. {err}", ask=True)
            return
        time, value = max(entry.runtime_data.readings.items())
        message = f"Saved: {value:.10g} m³."
        # A typing mistake shows in the use per day.
        if before and (days := (time - before[0]) / 86400) >= 1:
            rate = (value - before[1]) / days
            message += f" That is {rate:.1f} m³ a day since {_date(before[0])}."
        await send(message, ask=False)

    at = dt_util.parse_time(settings[CONF_TIME])
    assert at  # From a time selector.
    entry.async_on_unload(
        async_track_time_change(
            hass, remind, hour=at.hour, minute=at.minute, second=at.second
        )
    )
    entry.async_on_unload(hass.bus.async_listen(EVENT, reply))
