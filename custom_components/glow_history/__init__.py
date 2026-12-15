"""Glow History Import: imports Hildebrand Glow (DCC) readings into HA statistics."""

from __future__ import annotations

import logging
from uuid import uuid4

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .api import GlowApi, GlowApiError, GlowAuthError
from .const import (
    CONF_BACKFILL_DAYS,
    CONF_INCLUDE_STANDING,
    CONF_LOOKBACK_DAYS,
    CONF_SCAN_HOURS,
    CONF_TARIFFS,
    DEFAULT_TARIFF,
    DOMAIN,
    OLD_ELEC_RATE,
    OLD_ELEC_STANDING,
    OLD_GAS_RATE,
    OLD_GAS_STANDING,
    T_ELEC_STANDING,
    T_GAS_RATE,
    T_GAS_STANDING,
    T_ID,
    T_NAME,
    T_OFFPEAK,
    T_PEAK,
)
from .coordinator import STORE_VERSION, GlowHistoryCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type GlowConfigEntry = ConfigEntry[GlowHistoryCoordinator]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""

    async def _import_now(call: ServiceCall) -> None:
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state is ConfigEntryState.LOADED:
                await entry.runtime_data.async_refresh()

    async def _reprice(call: ServiceCall) -> None:
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state is ConfigEntryState.LOADED:
                entry.runtime_data.force_reprice = True
                await entry.runtime_data.async_refresh()

    hass.services.async_register(DOMAIN, "import_now", _import_now)
    hass.services.async_register(DOMAIN, "reprice_history", _reprice)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """1.0.x (one set of rates) -> 1.1 (tariff history). The old rates become the first tariff."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        old = dict(entry.options)
        rate = float(old.get(OLD_ELEC_RATE, DEFAULT_TARIFF[T_PEAK]))
        tariff = {
            **DEFAULT_TARIFF,
            T_ID: uuid4().hex[:8],
            T_NAME: "Original tariff",
            T_PEAK: rate,
            T_OFFPEAK: rate,
            T_ELEC_STANDING: float(old.get(OLD_ELEC_STANDING, DEFAULT_TARIFF[T_ELEC_STANDING])),
            T_GAS_RATE: float(old.get(OLD_GAS_RATE, DEFAULT_TARIFF[T_GAS_RATE])),
            T_GAS_STANDING: float(old.get(OLD_GAS_STANDING, DEFAULT_TARIFF[T_GAS_STANDING])),
        }
        new = {
            k: old[k]
            for k in (CONF_INCLUDE_STANDING, CONF_SCAN_HOURS, CONF_LOOKBACK_DAYS, CONF_BACKFILL_DAYS)
            if k in old
        }
        new[CONF_TARIFFS] = [tariff]
        hass.config_entries.async_update_entry(entry, options=new, minor_version=2)
        _LOGGER.info("Glow History Import: moved your rates into a first tariff (%s p/kWh)", rate)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Set up from a config entry."""
    api = GlowApi(
        async_get_clientsession(hass), entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD]
    )
    try:
        await api.authenticate()
    except GlowAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except GlowApiError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = GlowHistoryCoordinator(hass, entry, api)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # The first run may back-fill a year of data, so don't block startup on it.
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), f"{DOMAIN}_initial_import"
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget what the statistics were priced with."""
    await Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()


async def _async_reload(hass: HomeAssistant, entry: GlowConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
