"""Status sensors (how fresh the data is) and tariff sensors (rates in force now)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CLOCK_GMT, DOMAIN, FUELS
from .coordinator import GlowHistoryCoordinator
from .pricing import Tariff, in_offpeak_window, tariff_at


def device_info(entry_id: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Glow History Import",
        manufacturer="Hildebrand Glow (unofficial)",
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add status and tariff sensors."""
    coordinator: GlowHistoryCoordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        DataUntilSensor(coordinator, entry.entry_id, fuel) for fuel in FUELS
    ]
    entities.append(LastImportSensor(coordinator, entry.entry_id))
    cur = hass.config.currency or "GBP"
    for key, name, unit, icon in (
        ("electricity_rate", "Electricity rate", f"{cur}/kWh", "mdi:cash-clock"),
        ("electricity_day_rate", "Electricity day rate", f"{cur}/kWh", "mdi:weather-sunny"),
        ("electricity_night_rate", "Electricity night rate", f"{cur}/kWh", "mdi:weather-night"),
        ("electricity_standing_charge", "Electricity standing charge", f"{cur}/day", "mdi:calendar-today"),
        ("gas_rate", "Gas rate", f"{cur}/kWh", "mdi:fire"),
        ("gas_standing_charge", "Gas standing charge", f"{cur}/day", "mdi:calendar-today"),
        ("tariff", "Tariff", None, "mdi:file-document-outline"),
    ):
        entities.append(TariffSensor(coordinator, entry.entry_id, key, name, unit, icon))
    async_add_entities(entities)


# ---------------------------------------------------------------- status sensors
class _Base(CoordinatorEntity[GlowHistoryCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: GlowHistoryCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_device_info = device_info(entry_id)


class DataUntilSensor(_Base):
    """End of the newest half-hour of usage Glowmarkt has delivered."""

    def __init__(self, coordinator: GlowHistoryCoordinator, entry_id: str, fuel: str) -> None:
        super().__init__(coordinator, entry_id)
        self._fuel = fuel
        self._attr_name = f"{fuel.capitalize()} data available up to"
        self._attr_unique_id = f"{entry_id}_{fuel}_data_until"
        self._attr_icon = "mdi:lightning-bolt" if fuel == "electricity" else "mdi:fire"

    @property
    def native_value(self) -> datetime | None:
        return (self.coordinator.data or {}).get(self._fuel)


class LastImportSensor(_Base):
    """When the last successful import finished."""

    _attr_name = "Last import"
    _attr_icon = "mdi:database-import"

    def __init__(self, coordinator: GlowHistoryCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}_last_import"

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.last_import


# ---------------------------------------------------------------- tariff sensors
class TariffClock(Entity):
    """Mixin: re-evaluate every minute (window edges and tariff start dates)."""

    coordinator: GlowHistoryCoordinator

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(self.hass, self._tick, second=0)
        )

    @callback
    def _tick(self, _now: datetime) -> None:
        self.async_write_ha_state()

    def _now_tariff(self) -> Tariff:
        return tariff_at(self.coordinator.tariffs, dt_util.utcnow().timestamp())

    def _off_peak_now(self) -> bool:
        return in_offpeak_window(self._now_tariff(), dt_util.utcnow(), self.coordinator.tz)


class TariffSensor(TariffClock, SensorEntity):
    """A rate from the tariff in force now. Rates are in pounds (e.g. 0.3528 GBP/kWh)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator, entry_id, key, name, unit, icon) -> None:
        self.coordinator = coordinator
        self._key = key
        self._attr_name = name
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_device_info = device_info(entry_id)
        if unit:
            self._attr_suggested_display_precision = 4

    @property
    def native_value(self) -> Any:
        t = self._now_tariff()
        if self._key == "electricity_rate":
            return round((t.offpeak if self._off_peak_now() else t.peak) / 100, 6)
        if self._key == "electricity_day_rate":
            return round(t.peak / 100, 6)
        if self._key == "electricity_night_rate":
            return round(t.offpeak / 100, 6)
        if self._key == "electricity_standing_charge":
            return round(t.elec_standing / 100, 6)
        if self._key == "gas_rate":
            return round(t.gas_rate / 100, 6)
        if self._key == "gas_standing_charge":
            return round(t.gas_standing / 100, 6)
        return t.name

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._key != "tariff":
            return None
        t = self._now_tariff()
        hm = lambda m: f"{m // 60:02d}:{m % 60:02d}"  # noqa: E731
        return {
            "start": t.start.isoformat(),
            "two_rate": t.two_rate,
            "offpeak_window": f"{hm(t.op_start)}-{hm(t.op_end)}" if t.two_rate else None,
            "clock": "GMT all year" if t.clock == CLOCK_GMT else "UK clock time",
            "ev_hours_offpeak": t.ev_offpeak,
        }
