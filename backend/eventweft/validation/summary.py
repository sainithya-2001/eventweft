"""Summary metrics over the summary window W (design 8.2).

- Totals over W: raw values add; the normalized value is pooled over W within each day first.
- Peak hour: the hour in W with the largest network D (signed), the earliest on a tie. Raw and normalized each have one.
- Recovery: the start of the first hour h0 at or after the hour containing T0 such that value(h0) < theta and
  value(h0 + 1) < theta, with both hours in W. Null if there is none. The same rule on M gives the modelled recovery.
  Raw and normalized have separate thresholds. An undefined value never counts as below the threshold.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction

from eventweft.validation.metrics import Metrics, Validation

HOUR = timedelta(hours=1)


NOT_RECOVERED = "not recovered within summary window"


def recovery_text(hour: str | datetime | None) -> str:
    """How a recovery hour is shown. A null (no pair of hours below the threshold in the window) is never shown as null."""
    if hour is None:
        return NOT_RECOVERED
    return hour if isinstance(hour, str) else hour.strftime("%Y-%m-%dT%H:%M:%SZ")


class SummaryError(ValueError):
    """The window or the threshold is not usable."""


def window_hours(start: datetime, end: datetime) -> list[datetime]:
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        raise SummaryError("the window needs aware datetimes with end after start")
    hours = []
    h = start
    while h < end:
        hours.append(h)
        h += HOUR
    return hours


def floor_hour(t: datetime) -> datetime:
    return t.replace(minute=0, second=0, microsecond=0)


def peak_hour(values: Mapping[datetime, Fraction | None], hours: Sequence[datetime]) -> datetime | None:
    """The hour with the largest value, the earliest on a tie. Undefined hours are skipped."""
    best: datetime | None = None
    for h in hours:
        v = values.get(h)
        if v is None:
            continue
        if best is None or v > values[best]:  # type: ignore[operator]
            best = h
    return best


def recovery_hour(
    values: Mapping[datetime, Fraction | None], hours: Sequence[datetime], t0: datetime, theta: Fraction
) -> datetime | None:
    """Start of the first hour h0 >= the hour containing T0 with value(h0) and value(h0 + 1) both below theta."""
    in_window = set(hours)
    first = floor_hour(t0)
    for h0 in sorted(hours):
        if h0 < first:
            continue
        h1 = h0 + HOUR
        if h1 not in in_window:
            continue
        a, b = values.get(h0), values.get(h1)
        if a is not None and b is not None and a < theta and b < theta:
            return h0
    return None


@dataclass(frozen=True)
class Summary:
    window_start: datetime
    window_end: datetime
    total: Metrics
    peak_d_raw: datetime | None
    peak_d_norm: datetime | None
    peak_m_raw: datetime | None
    peak_m_norm: datetime | None
    recovery_d_raw: datetime | None
    recovery_d_norm: datetime | None
    recovery_m_raw: datetime | None
    recovery_m_norm: datetime | None


def summarize(
    v: Validation,
    start: datetime,
    end: datetime,
    t0: datetime,
    theta_raw: Fraction,
    theta_norm: Fraction,
    series: Mapping[datetime, Metrics] | None = None,
) -> Summary:
    """Network summary over [start, end). `series` is the network metrics per UTC hour, built if not given."""
    hours = window_hours(start, end)
    series = series if series is not None else {h: v.network_hour(h) for h in hours}
    d_raw = {h: series[h].d_raw for h in hours}
    m_raw = {h: series[h].m_raw for h in hours}
    d_norm = {h: series[h].d_norm for h in hours}
    m_norm = {h: series[h].m_norm for h in hours}
    return Summary(
        start, end, v.metrics(v.window_keys(start, end)),
        peak_hour(d_raw, hours), peak_hour(d_norm, hours), peak_hour(m_raw, hours), peak_hour(m_norm, hours),
        recovery_hour(d_raw, hours, t0, theta_raw), recovery_hour(d_norm, hours, t0, theta_norm),
        recovery_hour(m_raw, hours, t0, theta_raw), recovery_hour(m_norm, hours, t0, theta_norm),
    )  # fmt: skip
