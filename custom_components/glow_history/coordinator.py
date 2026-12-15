"""Coordinator: imports on a schedule and keeps costs in step with the tariff history."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import GlowApi, GlowApiError, GlowAuthError
from .const import (
    CONF_EV_ENTITY,
    CONF_EV_THRESHOLD,
    CONF_INCLUDE_STANDING,
    CONF_SCAN_HOURS,
    CONF_TARIFFS,
    DEFAULT_SETTINGS,
    DOMAIN,
    FUELS,
)
from .importer import flush, import_fuel, missing_derived, reprice_fuel
from .pricing import earliest_change, normalise, parse_tariffs

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1


def merged_options(entry: ConfigEntry) -> dict:
    return {**DEFAULT_SETTINGS, **entry.options}


class GlowHistoryCoordinator(DataUpdateCoordinator[dict[str, datetime | None]]):
    """Fetches readings, writes statistics and re-prices after tariff changes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: GlowApi) -> None:
        options = merged_options(entry)
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(hours=int(options[CONF_SCAN_HOURS])),
        )
        self.api = api
        self.options = options
        self.tz = dt_util.get_time_zone(hass.config.time_zone) or dt_util.UTC
        self.tariffs = parse_tariffs(options.get(CONF_TARIFFS), self.tz)
        self.resources: dict[str, str] | None = None
        self.last_import: datetime | None = None
        self.force_reprice = False
        self.store: Store = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._lock = asyncio.Lock()

    def _applied_now(self) -> dict:
        """What the worked-out statistics are priced with once this run finishes."""
        return {
            "tariffs": normalise(self.options.get(CONF_TARIFFS) or []),
            "settings": {
                CONF_INCLUDE_STANDING: bool(self.options.get(CONF_INCLUDE_STANDING, True)),
                CONF_EV_ENTITY: self.options.get(CONF_EV_ENTITY) or None,
                CONF_EV_THRESHOLD: float(self.options.get(CONF_EV_THRESHOLD) or 0.1),
            },
        }

    async def _reprice_if_needed(self) -> None:
        """Re-price from the earliest hour whose price changed since the last run."""
        stored = await self.store.async_load() or {}
        now_applied = self._applied_now()
        if self.force_reprice or stored.get("settings") != now_applied["settings"]:
            change: int | str | None = "all"
        else:
            change = earliest_change(stored.get("tariffs"), self.options.get(CONF_TARIFFS) or [], self.tz)
        for fuel in FUELS:
            start = "all" if await missing_derived(self.hass, fuel) else change
            if start is not None:
                await reprice_fuel(self.hass, fuel, start, self.options, self.tariffs, self.tz)
        await flush(self.hass)
        self.force_reprice = False
        if stored != now_applied:
            await self.store.async_save(now_applied)

    async def _async_update_data(self) -> dict[str, datetime | None]:
        async with self._lock:
            result = dict(self.data or {})
            errors: list[str] = []
            try:
                if self.resources is None:
                    found = await self.api.get_resources()
                    self.resources = {
                        fuel: found[cls] for fuel, cls in FUELS.items() if cls in found
                    }
                    if not self.resources:
                        self.resources = None
                        errors.append("No electricity or gas consumption found on this Bright account")
                    _LOGGER.debug("Glowmarkt resources: %s", self.resources)
            except GlowAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except GlowApiError as err:
                errors.append(str(err))

            imported = 0
            for fuel, resource_id in (self.resources or {}).items():
                try:
                    result[fuel] = await import_fuel(
                        self.hass, self.api, fuel, resource_id, self.options, self.tariffs, self.tz
                    )
                    imported += 1
                except GlowAuthError as err:
                    raise ConfigEntryAuthFailed(str(err)) from err
                except GlowApiError as err:
                    _LOGGER.warning("Importing %s failed: %s", fuel, err)
                    errors.append(f"{fuel}: {err}")

            # Re-pricing only uses statistics already stored, so it runs even if Glowmarkt is down.
            await flush(self.hass)
            await self._reprice_if_needed()

            if errors and not imported:
                raise UpdateFailed("; ".join(errors))
            self.last_import = dt_util.utcnow()
            return result
