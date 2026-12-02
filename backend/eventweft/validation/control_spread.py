"""How much the accepted control days differ from each other, hour by hour (design 8.1).

The recovery thresholds and the minimum |D| for percentage error are set from this spread, so they
describe ordinary day-to-day variation and not the incident. Only control days are read here.

Each flight is bucketed by the scheduled local hour `k` at its origin. A control day is aligned to the
incident by local clock hour: `k` maps to the UTC hour containing local midnight of the incident day
plus `k` hours. The network value of a UTC hour sums the airport-hours that map to it. The normalized
value pools minutes and scheduled departures within the day first, then divides.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd


class SpreadError(ValueError):
    """The data cannot be bucketed as the design requires."""


def local_hour_index(crs_dep_local_raw: pd.Series) -> pd.Series:
    """`k`: the hour of the scheduled local departure; `2400` is 24."""
    text = crs_dep_local_raw.astype(str).str.strip().str.zfill(4)
    if not text.str.fullmatch(r"\d{4}").all():
        raise SpreadError("a scheduled departure time is not hhmm")
    k = text.str[:2].astype(int)
    if (k > 24).any():
        raise SpreadError("a scheduled departure hour is above 24")
    return k


def incident_midnight_utc(tz: str, incident: date) -> datetime:
    """Local midnight of the incident day in `tz`, in UTC. The offset must be a whole number of hours."""
    local = datetime.combine(incident, time(0), tzinfo=ZoneInfo(tz))
    offset = local.utcoffset()
    assert offset is not None
    if offset.total_seconds() % 3600:
        raise SpreadError(f"{tz} has a UTC offset that is not a whole number of hours")
    return local.astimezone(UTC)


def hourly_totals(day: pd.DataFrame, incident: date) -> pd.DataFrame:
    """One day's network totals per aligned UTC hour: `minutes` (eligible flights) and `n_sched` (all)."""
    k = local_hour_index(day["crs_dep_local_raw"])
    midnight = {tz: incident_midnight_utc(tz, incident) for tz in sorted(day["origin_tz"].unique())}
    base = day["origin_tz"].map(midnight)
    hour = pd.to_datetime(base, utc=True) + pd.to_timedelta(k, unit="h")
    cancelled = pd.to_numeric(day["Cancelled"], errors="coerce").eq(1)
    diverted = pd.to_numeric(day["Diverted"], errors="coerce").eq(1)
    delay = pd.to_numeric(day["DepDelayMinutes"], errors="coerce")
    eligible = ~cancelled & ~diverted & delay.notna()
    minutes = delay.where(eligible, 0.0).clip(lower=0.0)
    frame = pd.DataFrame({"hour": hour, "minutes": minutes, "n_sched": 1})
    return frame.groupby("hour").sum().sort_index()


def spread_table(
    per_day: Mapping[str, pd.DataFrame], window: list[datetime], metric: str
) -> pd.DataFrame:
    """Per window hour: mean, min, max, SD (n-1) and the largest leave-one-out deviation across the days.

    `metric` is `raw` (minutes) or `norm` (minutes per scheduled departure, pooled within each day).
    """
    if len(per_day) < 2:
        raise SpreadError("a spread needs at least two control days")
    cols = {}
    for name, totals in per_day.items():
        t = totals.reindex(pd.DatetimeIndex(window, tz="UTC"))
        minutes = t["minutes"].fillna(0.0)
        n = t["n_sched"].fillna(0.0)
        if metric == "raw":
            cols[name] = minutes
        elif metric == "norm":
            cols[name] = (minutes / n).where(n > 0)
        else:
            raise SpreadError(f"unknown metric {metric!r}")
    values = pd.DataFrame(cols)
    count = len(cols)
    others_mean = (values.sum(axis=1).to_frame().values - values.values) / (count - 1)
    loo = pd.DataFrame(np.abs(values.values - others_mean), index=values.index)
    return pd.DataFrame(
        {
            "mean": values.mean(axis=1),
            "min": values.min(axis=1),
            "max": values.max(axis=1),
            "sd": values.std(axis=1, ddof=1),
            "loo_max_dev": loo.max(axis=1),
        }
    )


def window_hours(start: datetime, end: datetime) -> list[datetime]:
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        raise SpreadError("the window needs aware datetimes with end after start")
    out = []
    t = start
    while t < end:
        out.append(t)
        t += timedelta(hours=1)
    return out


def summarize(table: pd.DataFrame) -> dict[str, float]:
    """Single numbers from a spread table, for choosing a threshold. Reported, not decided here."""
    return {
        "median_sd": float(table["sd"].median()),
        "p90_sd": float(table["sd"].quantile(0.9)),
        "median_range": float((table["max"] - table["min"]).median()),
        "max_range": float((table["max"] - table["min"]).max()),
        "median_loo_dev": float(table["loo_max_dev"].median()),
        "p90_loo_dev": float(table["loo_max_dev"].quantile(0.9)),
        "max_loo_dev": float(table["loo_max_dev"].max()),
    }
