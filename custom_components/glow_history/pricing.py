"""Tariff history and hour-by-hour pricing (no Home Assistant imports, so it can be unit tested).

Every hour is priced by the tariff in force at that hour. Electricity can have a day (peak)
and night (off-peak) rate: the off-peak share of each hour is worked out from the tariff's
off-peak window, in UK clock time (follows BST) or GMT all year. Hours where an EV was
charging can also count as off-peak (E.ON Next Drive Smart charges the whole home at the
off-peak rate during smart-charging slots).
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from collections.abc import Iterable
from typing import Any

from .const import (
    CLOCK_GMT,
    CLOCK_LOCAL,
    DEFAULT_TARIFF,
    PRICE_FIELDS,
    T_CLOCK,
    T_ELEC_STANDING,
    T_EV_OFFPEAK,
    T_GAS_RATE,
    T_GAS_STANDING,
    T_NAME,
    T_OFFPEAK,
    T_OP_END,
    T_OP_START,
    T_PEAK,
    T_START,
)

HOUR = 3600


def _minutes(value: Any) -> int:
    """'HH:MM' or 'HH:MM:SS' -> minutes after midnight."""
    parts = str(value).split(":")
    return (int(parts[0]) * 60 + int(parts[1])) % 1440


@dataclass(frozen=True)
class Tariff:
    """One tariff, valid from its start (local midnight) until the next tariff starts."""

    name: str
    start: date
    start_ts: int
    peak: float  # p/kWh
    offpeak: float  # p/kWh
    op_start: int  # minutes after midnight
    op_end: int
    clock: str
    elec_standing: float  # p/day
    gas_rate: float  # p/kWh
    gas_standing: float  # p/day
    ev_offpeak: bool

    @property
    def two_rate(self) -> bool:
        return abs(self.peak - self.offpeak) > 1e-9


def _start_ts(d: date, tz: tzinfo) -> int:
    return int(datetime.combine(d, time(0), tzinfo=tz).timestamp())


def parse_tariffs(raw: Iterable[dict] | None, tz: tzinfo) -> list[Tariff]:
    """Options list -> sorted Tariff list. Never empty."""
    out: list[Tariff] = []
    for item in raw or []:
        t = {**DEFAULT_TARIFF, **item}
        d = date.fromisoformat(str(t[T_START])[:10])
        out.append(
            Tariff(
                name=str(t.get(T_NAME) or "Tariff"),
                start=d,
                start_ts=_start_ts(d, tz),
                peak=float(t[T_PEAK]),
                offpeak=float(t[T_OFFPEAK]),
                op_start=_minutes(t[T_OP_START]),
                op_end=_minutes(t[T_OP_END]),
                clock=CLOCK_GMT if t[T_CLOCK] == CLOCK_GMT else CLOCK_LOCAL,
                elec_standing=float(t[T_ELEC_STANDING]),
                gas_rate=float(t[T_GAS_RATE]),
                gas_standing=float(t[T_GAS_STANDING]),
                ev_offpeak=bool(t[T_EV_OFFPEAK]),
            )
        )
    if not out:
        return parse_tariffs([DEFAULT_TARIFF], tz)
    out.sort(key=lambda x: x.start_ts)
    return out


def tariff_at(tariffs: list[Tariff], ts: float) -> Tariff:
    """Tariff in force at ts. The first tariff also covers everything before it starts."""
    starts = [t.start_ts for t in tariffs]
    i = bisect_right(starts, ts) - 1
    return tariffs[max(0, i)]


def offpeak_fraction(t: Tariff, ts: int, tz: tzinfo) -> float:
    """Share (0..1) of the hour starting at ts that falls in the tariff's off-peak window."""
    s, e = t.op_start, t.op_end
    if s == e:
        return 0.0
    dt = datetime.fromtimestamp(ts, timezone.utc)
    wall = dt.astimezone(tz) if t.clock == CLOCK_LOCAL else dt
    a = wall.hour * 60 + wall.minute
    b = a + 60
    windows = [(s, e)] if s < e else [(s, 1440), (0, e)]
    overlap = 0
    for day in (0, 1440):  # the hour can run past wall-clock midnight
        for ws, we in windows:
            overlap += max(0, min(b, we + day) - max(a, ws + day))
    return min(1.0, overlap / 60)


def in_offpeak_window(t: Tariff, when: datetime, tz: tzinfo) -> bool:
    """Is ``when`` (aware) inside the tariff's off-peak window? False for single-rate tariffs."""
    if not t.two_rate or t.op_start == t.op_end:
        return False
    utc_when = when.astimezone(timezone.utc)
    wall = utc_when.astimezone(tz) if t.clock == CLOCK_LOCAL else utc_when
    m = wall.hour * 60 + wall.minute
    s, e = t.op_start, t.op_end
    return s <= m < e if s < e else (m >= s or m < e)


def day_hours(ts: int, tz: tzinfo) -> int:
    """Hours in the local day containing ts (23 or 25 on clock-change days)."""
    d = datetime.fromtimestamp(ts, tz).date()
    return round((_start_ts(d + timedelta(days=1), tz) - _start_ts(d, tz)) / HOUR)


@dataclass
class PricedHour:
    ts: int
    kwh: float
    offpeak_kwh: float
    usage_cost: float  # GBP, no standing charge
    offpeak_usage_cost: float
    standing: float  # GBP, this hour's share of the daily standing charge (0 if excluded)
    offpeak_standing: float

    @property
    def cost(self) -> float:
        return self.usage_cost + self.standing

    @property
    def offpeak_cost(self) -> float:
        return self.offpeak_usage_cost + self.offpeak_standing


def price_hours(
    fuel: str,
    hours: list[tuple[int, float]],
    tariffs: list[Tariff],
    tz: tzinfo,
    ev_hours: set[int] | frozenset[int] = frozenset(),
    include_standing: bool = True,
) -> list[PricedHour]:
    """Price (hour_start_ts, kWh) pairs."""
    out: list[PricedHour] = []
    for ts, kwh in hours:
        t = tariff_at(tariffs, ts)
        if fuel == "electricity":
            frac = 1.0 if (t.ev_offpeak and ts in ev_hours) else offpeak_fraction(t, ts, tz)
            op_kwh = kwh * frac
            pk_kwh = kwh - op_kwh
            op_cost = op_kwh * t.offpeak / 100
            usage = op_cost + pk_kwh * t.peak / 100
            daily = t.elec_standing
        else:
            frac = 0.0
            op_kwh = 0.0
            op_cost = 0.0
            usage = kwh * t.gas_rate / 100
            daily = t.gas_standing
        standing = daily / 100 / day_hours(ts, tz) if include_standing else 0.0
        out.append(
            PricedHour(
                ts=ts,
                kwh=kwh,
                offpeak_kwh=op_kwh,
                usage_cost=usage,
                offpeak_usage_cost=op_cost,
                standing=standing,
                offpeak_standing=standing * frac,
            )
        )
    return out


def accumulate(values: list[tuple[int, float]], base: float) -> list[tuple[int, float, float]]:
    """(ts, value) -> (ts, value, running total), continuing from base."""
    total = base
    out = []
    for ts, v in values:
        total += v
        out.append((ts, round(v, 6), round(total, 6)))
    return out


def _price_key(t: Tariff) -> tuple:
    return (t.peak, t.offpeak, t.op_start, t.op_end, t.clock,
            t.elec_standing, t.gas_rate, t.gas_standing, t.ev_offpeak)


def earliest_change(old_raw: list[dict] | None, new_raw: list[dict], tz: tzinfo) -> str | int | None:
    """Where prices differ between two tariff lists.

    Returns "all" (re-price everything), an epoch time (re-price from there) or None (no change).
    Names don't affect prices, so renaming a tariff returns None.
    """
    if old_raw is None:
        return "all"
    old, new = parse_tariffs(old_raw, tz), parse_tariffs(new_raw, tz)
    if _price_key(old[0]) != _price_key(new[0]):
        return "all"  # the first tariff also covers everything before it
    for b in sorted({t.start_ts for t in old} | {t.start_ts for t in new}):
        if _price_key(tariff_at(old, b)) != _price_key(tariff_at(new, b)):
            return b
    return None


def normalise(raw: list[dict]) -> list[dict]:
    """Price-relevant fields only, sorted by start: what gets stored as 'applied'."""
    rows = [{k: ({**DEFAULT_TARIFF, **t})[k] for k in PRICE_FIELDS} for t in raw or []]
    return sorted(rows, key=lambda r: str(r[T_START]))
