"""Normalized BTS rows to `Flight`s, and the modelled delay of each eligible incident-day flight (design 8.1).

A flight is bucketed by its scheduled departure: `k` is the whole number of hours from local midnight of its
`FlightDate` to `sched_dep_utc`, and its aligned UTC hour is local midnight of the incident day plus `k` hours.
A control day therefore lines up with the incident day by local clock hour at each airport.

The modelled delay is read from a stored run result. A simulated flight has `max(0, sim_start - scheduled_start)`;
a flight that had already departed at T0 (`fixed`) has its observed `DepDelayMinutes`. Nothing here reads a
result for any other purpose.
"""
from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

import pandas as pd

from eventweft.domains.aviation.adapter import flight_id
from eventweft.validation.metrics import Flight, MetricsError, Modelled, Parts

UNKNOWN_CHAIN_STATUSES = frozenset({"after_removed", "broken"})  # position status `unknown` (design 5.2b)


def local_midnight_utc(tz: str, day: date) -> datetime:
    """Local midnight of `day` in `tz`, as UTC. The UTC offset must be a whole number of hours."""
    local = datetime.combine(day, time(0), tzinfo=ZoneInfo(tz))
    offset = local.utcoffset()
    assert offset is not None
    if offset.total_seconds() % 3600:
        raise MetricsError(f"{tz}: UTC offset {offset} is not a whole number of hours")
    return local.astimezone(UTC)


def _flag(value: object, name: str, fid: str) -> bool:
    try:
        number = float(str(value))
    except ValueError as error:
        raise MetricsError(f"{fid}: {name} is not a number: {value!r}") from error
    if number not in (0.0, 1.0):
        raise MetricsError(f"{fid}: {name} must be 0 or 1, not {value!r}")
    return number == 1.0


def delay_seconds(value: object) -> int | None:
    """DepDelayMinutes as integer seconds, negatives clipped to 0. None when absent or not a finite number."""
    if value is None:
        return None
    try:
        minutes = float(str(value))
    except ValueError:
        return None
    if not math.isfinite(minutes):
        return None
    return max(0, round(minutes * 60))


def hour_index(moment: datetime, local_midnight: datetime) -> int:
    return int((moment - local_midnight).total_seconds() // 3600)


def flights_from_frame(
    day_df: pd.DataFrame, incident: date, position_unknown: Collection[str] = ()
) -> list[Flight]:
    """Every row of one normalized day as a `Flight`, in input order. Needs `origin_tz` and `sched_dep_utc`."""
    unknown = set(position_unknown)
    incident_midnight: dict[str, datetime] = {}
    flight_midnight: dict[tuple[str, date], datetime] = {}
    out: list[Flight] = []
    for row in cast(list[dict[str, Any]], day_df.to_dict("records")):
        origin = str(row["Origin"]).strip()
        fid = flight_id(
            row["FlightDate"], str(row["Reporting_Airline"]).strip(),
            int(float(row["Flight_Number_Reporting_Airline"])), origin, str(row["Dest"]).strip(),
        )  # fmt: skip
        tz = str(row["origin_tz"])
        day = pd.Timestamp(row["FlightDate"]).date()
        if tz not in incident_midnight:
            incident_midnight[tz] = local_midnight_utc(tz, incident)
        if (tz, day) not in flight_midnight:
            flight_midnight[(tz, day)] = local_midnight_utc(tz, day)
        sched = pd.Timestamp(row["sched_dep_utc"]).to_pydatetime()
        k = hour_index(sched, flight_midnight[(tz, day)])
        cancelled = _flag(row["Cancelled"], "Cancelled", fid)
        diverted = _flag(row["Diverted"], "Diverted", fid)
        delay = None if cancelled or diverted else delay_seconds(row["DepDelayMinutes"])
        out.append(
            Flight(fid, origin, k, incident_midnight[tz] + timedelta(hours=k), cancelled, diverted, delay, fid in unknown)
        )  # fmt: skip
    return out


def unknown_positions(annotations: Collection[Any]) -> set[str]:
    """Flight ids whose position status is unknown, from the adapter's annotations."""
    return {a.flight_id for a in annotations if a.position_unknown}


def activities_by_id(result: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {str(a["activity_id"]): a for a in result["activities"]}


def modelled_delay(activity: Mapping[str, Any], observed_s: int) -> tuple[int, Parts]:
    """The modelled delay of one activity in seconds, and its components. A fixed activity has its observed delay."""
    if activity["fixed"]:
        return observed_s, (0, 0, 0, 0)
    delay = max(0, int(activity["sim_start"]) - int(activity["scheduled_start"]))
    parts: Parts = (
        int(activity["pre_t0_backlog"]), int(activity["rotation_wait"]),
        int(activity["outage_hold"]), int(activity["capacity_queue"]),
    )  # fmt: skip
    return delay, parts


def attach_modelled(
    flights: list[Flight], base: Mapping[str, Any], outage: Mapping[str, Any]
) -> list[Flight]:
    """Give every eligible flight its modelled delay in the two runs. Both runs must hold the same activities."""
    a, b = activities_by_id(base), activities_by_id(outage)
    if a.keys() != b.keys():
        raise MetricsError(f"the runs differ in activities: {sorted(a.keys() ^ b.keys())[:5]}")
    out: list[Flight] = []
    for f in flights:
        if not f.eligible:
            out.append(f)
            continue
        if f.flight_id not in a:
            raise MetricsError(f"{f.flight_id}: an eligible flight is not in the runs")
        assert f.delay_s is not None
        if int(a[f.flight_id]["scheduled_start"]) != int(b[f.flight_id]["scheduled_start"]):
            raise MetricsError(f"{f.flight_id}: the runs disagree on the scheduled start")
        d_base, p_base = modelled_delay(a[f.flight_id], f.delay_s)
        d_out, p_out = modelled_delay(b[f.flight_id], f.delay_s)
        out.append(
            Flight(
                f.flight_id, f.airport, f.k, f.hour, f.cancelled, f.diverted, f.delay_s, f.position_unknown,
                Modelled(d_base, d_out, p_base, p_out),
            )
        )  # fmt: skip
    return out


def unknown_in_result(result: Mapping[str, Any]) -> set[str]:
    """Flight ids with position status `unknown` according to a stored run's chain statuses."""
    return {str(a["activity_id"]) for a in result["activities"] if a["chain_status"] in UNKNOWN_CHAIN_STATUSES}
