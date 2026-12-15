"""Unit tests for pricing.py: tariff history, day/night split, clock changes, EV hours."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from custom_components.glow_history.pricing import (
    accumulate,
    day_hours,
    earliest_change,
    offpeak_fraction,
    parse_tariffs,
    price_hours,
    tariff_at,
)

LON = ZoneInfo("Europe/London")
OLD = {"name": "Pledge Tracker", "start": "2000-01-01", "electricity_peak_rate": 24.47,
       "electricity_offpeak_rate": 24.47, "electricity_standing_charge": 47.81,
       "gas_unit_rate": 7.64, "gas_standing_charge": 29.16}
NEW = {"name": "Next Drive Smart V8.1", "start": "2026-12-15", "electricity_peak_rate": 35.28,
       "electricity_offpeak_rate": 6.50, "offpeak_start": "00:00:00", "offpeak_end": "06:00:00",
       "clock": "local", "electricity_standing_charge": 57.14, "gas_unit_rate": 9.69,
       "gas_standing_charge": 29.10, "ev_hours_offpeak": True}


def utc(*a):
    return int(datetime(*a, tzinfo=timezone.utc).timestamp())


def day_hours_utc(y, m, d):
    """UTC hour starts covering the local day y-m-d."""
    start = int(datetime(y, m, d, tzinfo=LON).timestamp())
    n = day_hours(start, LON)
    return [start + 3600 * i for i in range(n)]


def test_tariff_lookup_and_boundary():
    ts = parse_tariffs([NEW, OLD], LON)  # unsorted on purpose
    assert [t.name for t in ts] == ["Pledge Tracker", "Next Drive Smart V8.1"]
    assert tariff_at(ts, utc(2026, 12, 14, 23)).name == "Pledge Tracker"  # 23:00 GMT = local 23:00
    assert tariff_at(ts, utc(2026, 12, 15, 0)).name == "Next Drive Smart V8.1"
    assert tariff_at(ts, utc(1999, 1, 1, 0)).name == "Pledge Tracker"  # before first start


def test_window_winter_and_summer_local_clock():
    t = parse_tariffs([NEW], LON)[0]
    winter = [offpeak_fraction(t, h, LON) for h in day_hours_utc(2026, 12, 16)]
    assert winter == [1.0] * 6 + [0.0] * 18
    # Summer: local midnight = 23:00 UTC the day before; window still 00:00-06:00 on the clock
    summer = [offpeak_fraction(t, h, LON) for h in day_hours_utc(2027, 6, 1)]
    assert summer == [1.0] * 6 + [0.0] * 18
    assert offpeak_fraction(t, utc(2027, 6, 1, 5), LON) == 0.0  # 06:00 BST


def test_window_gmt_all_year():
    t = parse_tariffs([{**NEW, "clock": "gmt"}], LON)[0]
    summer = [offpeak_fraction(t, h, LON) for h in day_hours_utc(2027, 6, 1)]
    # On the clock that is 01:00-07:00 BST
    assert summer == [0.0] + [1.0] * 6 + [0.0] * 17


def test_clock_change_nights():
    t = parse_tariffs([NEW], LON)[0]
    spring = day_hours_utc(2027, 3, 28)
    autumn = day_hours_utc(2027, 10, 31)
    assert len(spring) == 23 and len(autumn) == 25
    assert sum(offpeak_fraction(t, h, LON) for h in spring) == 5  # 00:00-06:00 is 5 real hours
    assert sum(offpeak_fraction(t, h, LON) for h in autumn) == 7


def test_half_hour_and_wrapping_windows():
    t = parse_tariffs([{**NEW, "offpeak_start": "23:30", "offpeak_end": "05:30"}], LON)[0]
    fr = [offpeak_fraction(t, h, LON) for h in day_hours_utc(2026, 12, 16)]
    assert fr[:5] == [1.0] * 5 and fr[5] == 0.5 and fr[23] == 0.5 and sum(fr) == 6
    empty = parse_tariffs([{**NEW, "offpeak_start": "00:00", "offpeak_end": "00:00"}], LON)[0]
    assert offpeak_fraction(empty, utc(2026, 12, 16, 2), LON) == 0.0


def test_price_day_and_standing_sums():
    ts = parse_tariffs([OLD, NEW], LON)
    hours = [(h, 1.0) for h in day_hours_utc(2026, 12, 16)]
    p = price_hours("electricity", hours, ts, LON)
    assert sum(x.offpeak_kwh for x in p) == 6
    assert sum(x.usage_cost for x in p) == pytest.approx(6 * 0.065 + 18 * 0.3528)
    assert sum(x.standing for x in p) == pytest.approx(0.5714)
    assert sum(x.cost for x in p) == pytest.approx(6 * 0.065 + 18 * 0.3528 + 0.5714)
    peak_cost = sum(x.cost - x.offpeak_cost for x in p)
    assert sum(x.offpeak_cost for x in p) + peak_cost == pytest.approx(sum(x.cost for x in p))
    assert sum(x.offpeak_standing for x in p) == pytest.approx(0.5714 * 6 / 24)
    # 25-hour day still adds exactly one day's standing charge
    p2 = price_hours("electricity", [(h, 0.0) for h in day_hours_utc(2027, 10, 31)], ts, LON)
    assert sum(x.standing for x in p2) == pytest.approx(0.5714)
    nos = price_hours("electricity", hours, ts, LON, include_standing=False)
    assert sum(x.standing for x in nos) == 0


def test_gas_and_old_tariff_unchanged():
    ts = parse_tariffs([OLD, NEW], LON)
    old_day = [(h, 2.0) for h in day_hours_utc(2026, 12, 14)]
    g = price_hours("gas", old_day, ts, LON)
    assert sum(x.usage_cost for x in g) == pytest.approx(48 * 0.0764)
    assert sum(x.offpeak_kwh for x in g) == 0
    e = price_hours("electricity", old_day, ts, LON)
    assert sum(x.usage_cost for x in e) == pytest.approx(48 * 0.2447)  # single rate
    assert sum(x.offpeak_kwh for x in e) == 12  # clock split still recorded
    new_gas = price_hours("gas", [(h, 2.0) for h in day_hours_utc(2026, 12, 15)], ts, LON)
    assert sum(x.cost for x in new_gas) == pytest.approx(48 * 0.0969 + 0.2910)


def test_ev_hours_are_offpeak_only_on_tariffs_that_say_so():
    ts = parse_tariffs([OLD, NEW], LON)
    h14 = utc(2026, 12, 16, 14)
    h14_old = utc(2026, 12, 10, 14)
    p = price_hours("electricity", [(h14, 2.0), (h14_old, 2.0)], ts, LON, ev_hours={h14, h14_old})
    assert p[0].offpeak_kwh == 2.0 and p[0].usage_cost == pytest.approx(0.13)
    assert p[1].offpeak_kwh == 0.0 and p[1].usage_cost == pytest.approx(2 * 0.2447)


def test_accumulate():
    assert accumulate([(1, 0.5), (2, 0.25)], 10) == [(1, 0.5, 10.5), (2, 0.25, 10.75)]


def test_earliest_change():
    new_ts = int(datetime(2026, 12, 15, tzinfo=LON).timestamp())
    assert earliest_change(None, [OLD], LON) == "all"
    assert earliest_change([OLD], [OLD], LON) is None
    assert earliest_change([OLD], [{**OLD, "name": "renamed"}], LON) is None
    assert earliest_change([OLD], [OLD, NEW], LON) == new_ts
    assert earliest_change([OLD, NEW], [OLD], LON) == new_ts
    assert earliest_change([OLD, NEW], [OLD, {**NEW, "gas_unit_rate": 9.7}], LON) == new_ts
    assert earliest_change([OLD, NEW], [{**OLD, "gas_unit_rate": 7.0}, NEW], LON) == "all"
    moved = {**NEW, "start": "2026-12-16"}
    assert earliest_change([OLD, NEW], [OLD, moved], LON) == new_ts
