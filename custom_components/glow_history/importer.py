"""Write Glowmarkt readings, and the costs worked out from them, into long-term statistics."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .api import GlowApi
from .calc import build_hourly, latest_data_ts
from .const import (
    CHUNK_DAYS,
    CONF_BACKFILL_DAYS,
    CONF_EV_ENTITY,
    CONF_EV_THRESHOLD,
    CONF_INCLUDE_STANDING,
    CONF_LOOKBACK_DAYS,
    DOMAIN,
)
from .pricing import Tariff, accumulate, price_hours

_LOGGER = logging.getLogger(__name__)

FAR_PAST = datetime(2000, 1, 1, tzinfo=timezone.utc)


def stat_ids(fuel: str) -> tuple[str, str]:
    """Statistic IDs for (consumption, cost). Unchanged since v1.0."""
    return f"{DOMAIN}:{fuel}_consumption", f"{DOMAIN}:{fuel}_cost"


def derived_ids(fuel: str) -> list[str]:
    """Statistics worked out from consumption + tariff (all re-priceable)."""
    ids = [f"{DOMAIN}:{fuel}_cost", f"{DOMAIN}:{fuel}_usage_cost"]
    if fuel == "electricity":
        ids += [
            f"{DOMAIN}:electricity_peak_consumption",
            f"{DOMAIN}:electricity_offpeak_consumption",
            f"{DOMAIN}:electricity_peak_cost",
            f"{DOMAIN}:electricity_offpeak_cost",
        ]
    return ids


def _meta(hass: HomeAssistant, statistic_id: str) -> StatisticMetaData:
    name = statistic_id.split(":", 1)[1]
    fuel, rest = name.split("_", 1)
    label = {
        "consumption": "consumption",
        "cost": "cost",
        "usage_cost": "usage cost (excl. standing charge)",
        "peak_consumption": "peak consumption",
        "offpeak_consumption": "off-peak consumption",
        "peak_cost": "peak cost",
        "offpeak_cost": "off-peak cost",
    }[rest]
    is_energy = rest.endswith("consumption")
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=f"Glow {fuel.capitalize()} {label}",
        source=DOMAIN,
        statistic_id=statistic_id,
        unit_class="energy" if is_energy else None,
        unit_of_measurement="kWh" if is_energy else (hass.config.currency or "GBP"),
    )


def _to_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromtimestamp(float(value), tz=timezone.utc)


async def _last_row(hass: HomeAssistant, statistic_id: str) -> dict | None:
    rows = await get_instance(hass).async_add_executor_job(
        get_last_statistics, hass, 1, statistic_id, True, {"sum"}
    )
    lst = rows.get(statistic_id) or []
    return lst[0] if lst else None


async def _sum_before(hass: HomeAssistant, statistic_id: str, before: datetime) -> float:
    """Running total of the last statistic row that starts before ``before``."""
    for days in (35, 400, 4000):
        rows = await get_instance(hass).async_add_executor_job(
            statistics_during_period,
            hass,
            before - timedelta(days=days),
            before,
            {statistic_id},
            "hour",
            None,
            {"sum"},
        )
        lst = rows.get(statistic_id) or []
        if lst:
            return float(lst[-1].get("sum") or 0.0)
    return 0.0


async def flush(hass: HomeAssistant) -> None:
    """Wait until the recorder has written everything queued so far."""
    await get_instance(hass).async_block_till_done()


async def missing_derived(hass: HomeAssistant, fuel: str) -> bool:
    """True if consumption exists but any worked-out statistic doesn't (e.g. just upgraded)."""
    if await _last_row(hass, stat_ids(fuel)[0]) is None:
        return False
    for sid in derived_ids(fuel):
        if await _last_row(hass, sid) is None:
            return True
    return False


async def _ev_hours(
    hass: HomeAssistant, options: dict[str, Any], start: datetime, end: datetime
) -> frozenset[int]:
    """Hour starts (epoch) in which the EV energy statistic rose by at least the threshold."""
    entity = options.get(CONF_EV_ENTITY)
    if not entity:
        return frozenset()
    threshold = float(options.get(CONF_EV_THRESHOLD) or 0.1)
    try:
        rows = await get_instance(hass).async_add_executor_job(
            statistics_during_period, hass, start, end, {entity}, "hour", None, {"change"}
        )
    except Exception as err:  # noqa: BLE001 - a missing EV statistic must never stop pricing
        _LOGGER.warning("Could not read EV statistic %s: %s", entity, err)
        return frozenset()
    return frozenset(
        int(_to_dt(r["start"]).timestamp())
        for r in rows.get(entity) or []
        if isinstance(r.get("change"), (int, float)) and r["change"] >= threshold
    )


async def write_derived(
    hass: HomeAssistant,
    fuel: str,
    hours: list[tuple[int, float]],
    options: dict[str, Any],
    tariffs: list[Tariff],
    tz: tzinfo,
    zero_bases: bool,
) -> None:
    """Price ``hours`` and write every worked-out statistic, continuing each running total."""
    if not hours:
        return
    first = _to_dt(hours[0][0])
    ev = await _ev_hours(hass, options, first, _to_dt(hours[-1][0] + 3600))
    priced = price_hours(
        fuel, hours, tariffs, tz, ev, bool(options.get(CONF_INCLUDE_STANDING, True))
    )
    series: dict[str, list[tuple[int, float]]] = {
        f"{DOMAIN}:{fuel}_cost": [(p.ts, p.cost) for p in priced],
        f"{DOMAIN}:{fuel}_usage_cost": [(p.ts, p.usage_cost) for p in priced],
    }
    if fuel == "electricity":
        series.update(
            {
                f"{DOMAIN}:electricity_peak_consumption": [(p.ts, p.kwh - p.offpeak_kwh) for p in priced],
                f"{DOMAIN}:electricity_offpeak_consumption": [(p.ts, p.offpeak_kwh) for p in priced],
                f"{DOMAIN}:electricity_peak_cost": [(p.ts, p.cost - p.offpeak_cost) for p in priced],
                f"{DOMAIN}:electricity_offpeak_cost": [(p.ts, p.offpeak_cost) for p in priced],
            }
        )
    for sid, values in series.items():
        base = 0.0 if zero_bases else await _sum_before(hass, sid, first)
        rows = accumulate(values, base)
        async_add_external_statistics(
            hass,
            _meta(hass, sid),
            [StatisticData(start=_to_dt(ts), state=v, sum=s) for ts, v, s in rows],
        )


async def reprice_fuel(
    hass: HomeAssistant,
    fuel: str,
    start: int | str,
    options: dict[str, Any],
    tariffs: list[Tariff],
    tz: tzinfo,
) -> None:
    """Re-work out costs (and the day/night split) from ``start`` using stored hourly kWh.

    ``start`` is an epoch time or "all". No Glowmarkt calls are made.
    """
    energy_id = stat_ids(fuel)[0]
    since = FAR_PAST if start == "all" else _to_dt(start)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, since, None, {energy_id}, "hour", None, {"state"}
    )
    hours = [
        (int(_to_dt(r["start"]).timestamp()), float(r.get("state") or 0.0))
        for r in rows.get(energy_id) or []
    ]
    if not hours:
        return
    await write_derived(hass, fuel, hours, options, tariffs, tz, zero_bases=start == "all")
    _LOGGER.info(
        "Re-priced %s hours of %s from %s", len(hours), fuel, _to_dt(hours[0][0])
    )


async def import_fuel(
    hass: HomeAssistant,
    api: GlowApi,
    fuel: str,
    resource_id: str,
    options: dict[str, Any],
    tariffs: list[Tariff],
    tz: tzinfo,
) -> datetime | None:
    """Import recent (or, on first run, historic) readings for one fuel.

    Returns the end time of the newest half-hour with real usage, if known.
    """
    energy_id = stat_ids(fuel)[0]
    now = dt_util.utcnow()
    last = await _last_row(hass, energy_id)

    if last is None:
        first_run = True
        last_start = None
        window_start = now - timedelta(days=int(options[CONF_BACKFILL_DAYS]))
    else:
        first_run = False
        last_start = _to_dt(last["start"])
        window_start = min(last_start, now) - timedelta(days=int(options[CONF_LOOKBACK_DAYS]))
    window_start = window_start.replace(minute=0, second=0, microsecond=0)

    await api.catchup(resource_id)

    readings: dict[int, float] = {}
    chunk_start = window_start
    while chunk_start < now:
        chunk_end = min(chunk_start + timedelta(days=CHUNK_DAYS), now)
        readings.update(await api.readings(resource_id, chunk_start, chunk_end))
        chunk_start = chunk_end
        if chunk_start < now:
            await asyncio.sleep(0.5)  # be gentle during backfill

    newest = latest_data_ts(readings)
    newest_dt = _to_dt(newest) if newest else None

    hours = build_hourly(readings, int(window_start.timestamp()), trim_leading=first_run)
    if not hours:
        _LOGGER.warning(
            "Glowmarkt returned no half-hourly %s usage between %s and %s", fuel, window_start, now
        )
        return newest_dt or (last_start + timedelta(hours=1) if last_start else None)

    if last_start is not None and hours[-1][0] < last_start.timestamp():
        # Glowmarkt returned less than we already hold - don't truncate history.
        _LOGGER.warning(
            "Glowmarkt returned %s data only up to %s, older than what is already "
            "imported (%s); skipping this run",
            fuel,
            _to_dt(hours[-1][0]),
            last_start,
        )
        return last_start + timedelta(hours=1)

    base_energy = 0.0 if first_run else await _sum_before(hass, energy_id, _to_dt(hours[0][0]))
    async_add_external_statistics(
        hass,
        _meta(hass, energy_id),
        [StatisticData(start=_to_dt(ts), state=v, sum=s) for ts, v, s in accumulate(hours, base_energy)],
    )
    await write_derived(hass, fuel, hours, options, tariffs, tz, zero_bases=first_run)
    _LOGGER.info(
        "Imported %s hours of %s data (%s to %s)",
        len(hours),
        fuel,
        _to_dt(hours[0][0]),
        _to_dt(hours[-1][0]),
    )
    return newest_dt
