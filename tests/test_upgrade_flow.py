"""End to end in a real Home Assistant + recorder: upgrade from 1.0.x, add a tariff, EV hours,
edit and remove a tariff, sensors. Glowmarkt is faked."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.glow_history.const import DOMAIN

UTC = timezone.utc
ELEC, GAS = "elec-res", "gas-res"
D = "glow_history:"
ALL_ELEC = ["electricity_consumption", "electricity_cost", "electricity_usage_cost",
            "electricity_peak_consumption", "electricity_offpeak_consumption",
            "electricity_peak_cost", "electricity_offpeak_cost"]
ALL_GAS = ["gas_consumption", "gas_cost", "gas_usage_cost"]
NEW_TARIFF = {
    "name": "Next Drive Smart V8.1", "start": "2026-12-15",
    "electricity_peak_rate": 35.28, "electricity_offpeak_rate": 6.50,
    "offpeak_start": "00:00:00", "offpeak_end": "06:00:00", "clock": "local",
    "electricity_standing_charge": 57.14, "gas_unit_rate": 9.69, "gas_standing_charge": 29.10,
    "ev_hours_offpeak": True,
}


class FakeApi:
    available_until: datetime
    calls = 0

    def __init__(self, *_a):
        pass

    async def authenticate(self):
        return None

    async def get_resources(self):
        return {"electricity.consumption": ELEC, "gas.consumption": GAS}

    async def catchup(self, _rid):
        return None

    async def readings(self, rid, start, end):
        FakeApi.calls += 1
        out, t = {}, start
        while t < end:
            ok = t < FakeApi.available_until
            out[int(t.timestamp())] = (0.5 if rid == ELEC else 1.0) if ok else 0.0
            t += timedelta(minutes=30)
        return out


def h(y, m, d, hh=0):
    return datetime(y, m, d, hh, tzinfo=UTC)  # December: UK time = UTC


async def _rows(hass, sid, start=h(2026, 11, 1), end=None):
    r = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, end, {sid}, "hour", None, {"state", "sum"}
    )
    return r.get(sid, [])


async def _between(hass, sid, start, end):
    """Sum of hourly values for hours starting in [start, end)."""
    return sum(r["state"] for r in await _rows(hass, sid, start, end))


async def _settle(hass):
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


def _meta(sid, unit, unit_class, source=DOMAIN, name=None):
    return {"mean_type": StatisticMeanType.NONE, "has_sum": True, "name": name, "source": source,
            "statistic_id": sid, "unit_class": unit_class, "unit_of_measurement": unit}


async def _check_continuity(hass, sids):
    for sid in sids:
        rows = await _rows(hass, D + sid)
        assert rows, sid
        for a, b in zip(rows, rows[1:]):
            assert b["start"] - a["start"] == 3600, f"{sid} gap"
            assert b["sum"] - a["sum"] == pytest.approx(b["state"], abs=1e-5), f"{sid} jump at {b['start']}"


async def _options_flow(hass, entry, step, data, pick=None):
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.MENU
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": step})
    if pick is not None:
        r = await hass.config_entries.options.async_configure(r["flow_id"], {"tariff": pick})
    if data is not None:
        assert r["type"] is FlowResultType.FORM, r
        r = await hass.config_entries.options.async_configure(r["flow_id"], data)
    assert r["type"] is FlowResultType.CREATE_ENTRY, r
    await _settle(hass)


async def test_upgrade_add_edit_remove(
    recorder_mock, enable_custom_integrations, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/London")
    await hass.config.async_update(currency="GBP")
    freezer.move_to(h(2026, 12, 17, 12))
    FakeApi.available_until = h(2026, 12, 16, 12)  # data up to 16 Dec 11:59

    # --- history written by v1.0.x: 1-14 Dec, 1 kWh/h electricity, 2 kWh/h gas, single rate
    hours = [h(2026, 12, 1) + timedelta(hours=i) for i in range(14 * 24)]
    for fuel, kwh, rate, st in (("electricity", 1.0, 24.47, 47.81), ("gas", 2.0, 7.64, 29.16)):
        async_add_external_statistics(hass, _meta(f"{D}{fuel}_consumption", "kWh", "energy"),
            [{"start": t, "state": kwh, "sum": kwh * (i + 1)} for i, t in enumerate(hours)])
        c = kwh * rate / 100 + st / 100 / 24
        async_add_external_statistics(hass, _meta(f"{D}{fuel}_cost", "GBP", None),
            [{"start": t, "state": c, "sum": c * (i + 1)} for i, t in enumerate(hours)])
    # --- Tesla charging statistic: 2 kWh at 10 Dec 13:00 (old tariff) and 15 Dec 13:00 (new)
    ev_rows, total = [], 0.0
    for i in range(18 * 24):
        t = h(2026, 12, 1) + timedelta(hours=i)
        if t in (h(2026, 12, 10, 13), h(2026, 12, 15, 13)):
            total += 2.0
        ev_rows.append({"start": t, "state": total, "sum": total})
    async_import_statistics(hass, _meta("sensor.ev_total", "kWh", "energy", source="recorder"), ev_rows)
    hass.states.async_set("sensor.ev_total", str(total), {"unit_of_measurement": "kWh"})
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(
        domain=DOMAIN, version=1, minor_version=1, unique_id="a@b.c",
        data={"username": "a@b.c", "password": "x"},
        options={"electricity_unit_rate": 24.47, "electricity_standing_charge": 47.81,
                 "gas_unit_rate": 7.64, "gas_standing_charge": 29.16,
                 "include_standing_charge": True, "scan_interval_hours": 1,
                 "lookback_days": 7, "backfill_days": 395},
    )
    entry.add_to_hass(hass)

    async def no_sleep(_s):
        return None

    with patch("custom_components.glow_history.GlowApi", FakeApi), \
         patch("custom_components.glow_history.importer.asyncio.sleep", no_sleep):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await _settle(hass)
        assert entry.state is ConfigEntryState.LOADED

        # ---- 1. migration: old rates became the first tariff, settings kept
        assert entry.minor_version == 2
        t0 = entry.options["tariffs"][0]
        assert t0["electricity_peak_rate"] == t0["electricity_offpeak_rate"] == 24.47
        assert t0["gas_unit_rate"] == 7.64 and entry.options["scan_interval_hours"] == 1

        # ---- 2. after upgrade: history continues, new statistics back-filled from 1 Dec
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)
        n = 15 * 24 + 12  # 1 Dec 00:00 .. 16 Dec 11:00
        assert len(await _rows(hass, D + "electricity_consumption")) == n
        assert len(await _rows(hass, D + "electricity_offpeak_cost")) == n
        tot = lambda sid: _between(hass, D + sid, h(2026, 11, 1), h(2026, 12, 17))
        assert await tot("electricity_cost") == pytest.approx(n * 0.2447 + 0.4781 * n / 24, abs=1e-4)
        assert await tot("electricity_usage_cost") == pytest.approx(n * 0.2447, abs=1e-4)
        assert await tot("electricity_offpeak_consumption") == pytest.approx(16 * 6, abs=1e-4)
        assert await tot("electricity_peak_consumption") == pytest.approx(n - 96, abs=1e-4)
        assert await tot("gas_cost") == pytest.approx(n * 2 * 0.0764 + 0.2916 * n / 24, abs=1e-4)
        assert hass.states.get("sensor.glow_history_import_tariff").state == "Original tariff"
        assert hass.states.get("sensor.glow_history_import_electricity_rate").state == "0.2447"
        assert hass.states.get("binary_sensor.glow_history_import_off_peak_now").state == "off"
        old_before = await _between(hass, D + "electricity_cost", h(2026, 12, 1), h(2026, 12, 15))

        # ---- 3. set the EV sensor, then add Next Drive Smart from 15 Dec
        await _options_flow(hass, entry, "settings", {
            "include_standing_charge": True, "scan_interval_hours": 1, "lookback_days": 7,
            "backfill_days": 395, "ev_energy_entity": "sensor.ev_total", "ev_threshold_kwh": 0.1})
        await _options_flow(hass, entry, "add_tariff", NEW_TARIFF)
        assert [t["name"] for t in entry.options["tariffs"]] == ["Original tariff", "Next Drive Smart V8.1"]
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)

        # before 15 Dec: untouched (the 10 Dec EV hour is NOT off-peak on the old tariff)
        assert await _between(hass, D + "electricity_cost", h(2026, 12, 1), h(2026, 12, 15)) == pytest.approx(old_before, abs=1e-4)
        # 15 Dec: 6 night hours + 1 smart-charge hour at 6.50p, 17 at 35.28p, + standing
        day15 = await _between(hass, D + "electricity_cost", h(2026, 12, 15), h(2026, 12, 16))
        assert day15 == pytest.approx(7 * 0.065 + 17 * 0.3528 + 0.5714, abs=1e-4)
        assert await _between(hass, D + "electricity_offpeak_consumption", h(2026, 12, 15), h(2026, 12, 16)) == pytest.approx(7, abs=1e-4)
        assert await _between(hass, D + "electricity_usage_cost", h(2026, 12, 15), h(2026, 12, 16)) == pytest.approx(7 * 0.065 + 17 * 0.3528, abs=1e-4)
        pk = await _between(hass, D + "electricity_peak_cost", h(2026, 12, 15), h(2026, 12, 16))
        op = await _between(hass, D + "electricity_offpeak_cost", h(2026, 12, 15), h(2026, 12, 16))
        assert pk + op == pytest.approx(day15, abs=1e-4)
        assert op == pytest.approx(7 * 0.065 + 0.5714 * 7 / 24, abs=1e-4)
        # 16 Dec 00:00-11:00 (12 hours)
        day16 = await _between(hass, D + "electricity_cost", h(2026, 12, 16), h(2026, 12, 17))
        assert day16 == pytest.approx(6 * 0.065 + 6 * 0.3528 + 0.5714 / 2, abs=1e-4)
        gas15 = await _between(hass, D + "gas_cost", h(2026, 12, 15), h(2026, 12, 16))
        assert gas15 == pytest.approx(48 * 0.0969 + 0.2910, abs=1e-4)
        assert await _between(hass, D + "gas_cost", h(2026, 12, 1), h(2026, 12, 15)) == pytest.approx(
            14 * (48 * 0.0764 + 0.2916), abs=1e-4)

        # sensors: daytime now
        assert hass.states.get("sensor.glow_history_import_tariff").state == "Next Drive Smart V8.1"
        assert hass.states.get("sensor.glow_history_import_electricity_rate").state == "0.3528"
        assert hass.states.get("sensor.glow_history_import_electricity_night_rate").state == "0.065"
        assert hass.states.get("sensor.glow_history_import_gas_standing_charge").state == "0.291"
        # 02:00 next night: off-peak
        freezer.move_to(h(2026, 12, 18, 2))
        async_fire_time_changed(hass, h(2026, 12, 18, 2))
        await hass.async_block_till_done()
        assert hass.states.get("binary_sensor.glow_history_import_off_peak_now").state == "on"
        assert hass.states.get("sensor.glow_history_import_electricity_rate").state == "0.065"

        # ---- 4. a new day's data arrives on a normal run: continues correctly, no re-price needed
        FakeApi.available_until = h(2026, 12, 17, 12)
        await hass.services.async_call(DOMAIN, "import_now", blocking=True)
        await _settle(hass)
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)
        d16 = await _between(hass, D + "electricity_cost", h(2026, 12, 16), h(2026, 12, 17))
        assert d16 == pytest.approx(6 * 0.065 + 18 * 0.3528 + 0.5714, abs=1e-4)

        # ---- 5. edit the new tariff's gas rate: only 15 Dec onwards changes
        new_id = entry.options["tariffs"][1]["id"]
        await _options_flow(hass, entry, "pick_edit", {**NEW_TARIFF, "gas_unit_rate": 10.0}, pick=new_id)
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)
        assert await _between(hass, D + "gas_cost", h(2026, 12, 15), h(2026, 12, 16)) == pytest.approx(48 * 0.10 + 0.2910, abs=1e-4)
        assert await _between(hass, D + "gas_cost", h(2026, 12, 1), h(2026, 12, 15)) == pytest.approx(
            14 * (48 * 0.0764 + 0.2916), abs=1e-4)

        # ---- 6. remove it: 15 Dec onwards goes back to the original tariff
        await _options_flow(hass, entry, "pick_remove", None, pick=new_id)
        await _check_continuity(hass, ALL_ELEC + ALL_GAS)
        assert await _between(hass, D + "electricity_cost", h(2026, 12, 15), h(2026, 12, 16)) == pytest.approx(
            24 * 0.2447 + 0.4781, abs=1e-4)
        assert len(entry.options["tariffs"]) == 1

        # ---- 7. the only tariff can't be removed; duplicate start date is refused
        r = await hass.config_entries.options.async_init(entry.entry_id)
        r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "pick_remove"})
        assert r["type"] is FlowResultType.ABORT and r["reason"] == "last_tariff"
        r = await hass.config_entries.options.async_init(entry.entry_id)
        r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "add_tariff"})
        r = await hass.config_entries.options.async_configure(r["flow_id"], {**NEW_TARIFF, "start": "2000-01-01"})
        assert r["type"] is FlowResultType.FORM and r["errors"] == {"start": "duplicate_start"}
