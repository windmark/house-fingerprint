"""House Fingerprint: the heat each room needs, and what a renovation changed."""

from __future__ import annotations

import hashlib
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import FingerprintConfigEntry, FingerprintCoordinator, readings_store
from .reminder import async_setup_reminder
from .services import async_setup_services

PLATFORMS = (Platform.SENSOR,)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARD = "house-fingerprint-card.js"


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    async_setup_services(hass)
    await _async_register_card(hass)
    return True


async def _async_register_card(hass: HomeAssistant) -> None:
    """Serve the card and load it on every page."""
    if not {"frontend", "http"} <= hass.config.components:
        return
    from homeassistant.components.frontend import add_extra_js_url

    folder = Path(__file__).parent / "frontend"
    content = await hass.async_add_executor_job((folder / CARD).read_bytes)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"/{DOMAIN}", str(folder), cache_headers=True)]
    )
    # A new version gets a new address, so no browser keeps the old one.
    version = hashlib.sha256(content).hexdigest()[:12]
    add_extra_js_url(hass, f"/{DOMAIN}/{CARD}?v={version}")


async def async_setup_entry(hass: HomeAssistant, entry: FingerprintConfigEntry) -> bool:
    coordinator = FingerprintCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    # After the night that the results use.
    entry.async_on_unload(
        async_track_time_change(
            hass, coordinator.async_scheduled_refresh, hour=7, minute=0, second=0
        )
    )
    async_setup_reminder(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: FingerprintConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: FingerprintConfigEntry
) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: FingerprintConfigEntry
) -> None:
    await readings_store(hass, entry.entry_id).async_remove()
