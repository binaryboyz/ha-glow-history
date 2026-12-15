"""Fresh install through the login screen: back-fill, worked-out statistics, and no needless re-pricing."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.glow_history import importer
from custom_components.glow_history.const import DOMAIN

from .test_upgrade_flow import ALL_ELEC, ALL_GAS, D, FakeApi, _between, _check_continuity, _rows, _settle, h


async def test_fresh_install(
    recorder_mock, enable_custom_integrations, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(h(2026, 12, 17, 12))
    FakeApi.available_until = h(2026, 12, 16, 12)
    data_start = h(2026, 12, 6)

    real = FakeApi.readings

    async def readings(self, rid, start, end):  # history only exists from 6 Dec
        out = await real(self, rid, max(start, data_start), end) if end > data_start else {}
        return out

    calls = []
    real_reprice = importer.reprice_fuel

    async def spy(*a, **k):
        calls.append(a[1:3])
        return await real_reprice(*a, **k)

    async def no_sleep(_s):
        return None

    with patch("custom_components.glow_history.GlowApi", FakeApi), \
         patch("custom_components.glow_history.config_flow.GlowApi", FakeApi), \
         patch.object(FakeApi, "readings", readings), \
         patch("custom_components.glow_history.coordinator.reprice_fuel", spy), \
         patch("custom_components.glow_history.importer.asyncio.sleep", no_sleep):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"username": "x@y.z", "password": "p"})
        assert r["type"] is FlowResultType.CREATE_ENTRY
        entry = r["result"]
        assert entry.minor_version == 2 and len(entry.options["tariffs"]) == 1
        await _settle(hass)

        n = 10 * 24 + 12  # 6 Dec 00:00 .. 16 Dec 11:00
        assert len(await _rows(hass, D + "electricity_consumption")) == n
        assert len(await _rows(hass, D + "electricity_peak_cost")) == n
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)
        cost = await _between(hass, D + "electricity_cost", h(2026, 12, 1), h(2026, 12, 18))
        assert cost == pytest.approx(n * (0.2447 + 0.4781 / 24), abs=1e-4)
        first_calls = len(calls)  # first run prices everything once

        # A normal run with nothing changed: imports, but no re-pricing
        FakeApi.available_until = h(2026, 12, 17, 0)
        await hass.services.async_call(DOMAIN, "import_now", blocking=True)
        await _settle(hass)
        assert len(calls) == first_calls
        assert len(await _rows(hass, D + "electricity_offpeak_consumption")) == n + 12
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)

        # The manual action re-prices everything
        await hass.services.async_call(DOMAIN, "reprice_history", blocking=True)
        await _settle(hass)
        assert len(calls) == first_calls + 2
        assert all(c[1] == "all" for c in calls[-2:])
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)
