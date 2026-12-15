"""'Off-peak now' binary sensor: on inside the tariff's off-peak window (clock window only).

E.ON's daytime smart-charging slots can't be seen ahead of time, so they don't turn this on.
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity

from .coordinator import GlowHistoryCoordinator
from .sensor import TariffClock, device_info


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([OffPeakNow(entry.runtime_data, entry.entry_id)])


class OffPeakNow(TariffClock, BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_name = "Off-peak now"
    _attr_icon = "mdi:weather-night"

    def __init__(self, coordinator: GlowHistoryCoordinator, entry_id: str) -> None:
        self.coordinator = coordinator
        self._attr_unique_id = f"{entry_id}_offpeak_now"
        self._attr_device_info = device_info(entry_id)

    @property
    def is_on(self) -> bool:
        return self._off_peak_now()
