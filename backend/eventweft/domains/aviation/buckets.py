"""Airport-hour buckets (design 8.1): a flight is bucketed by its scheduled departure.

The bucket is (origin airport, k), where k is the number of whole hours from local midnight of the
flight date to the scheduled departure. Its UTC hour is the hour containing local midnight plus k hours.
An airport whose UTC offset is not a whole number of hours is a data-quality failure.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from eventweft.domains.aviation.adapter import AdapterError, flight_id


@dataclass(frozen=True, order=True)
class AirportHour:
    airport: str
    k: int
    utc_hour: datetime


def airport_hour_buckets(day_df: pd.DataFrame) -> dict[str, AirportHour]:
    """Bucket of every flight in the frame, keyed by flight id. Needs the `origin_tz` and `sched_dep_utc` columns."""
    out: dict[str, AirportHour] = {}
    for row in day_df.to_dict("records"):
        origin = str(row["Origin"]).strip()
        zone = ZoneInfo(str(row["origin_tz"]))
        date = pd.Timestamp(row["FlightDate"])
        midnight = datetime(date.year, date.month, date.day, tzinfo=zone)
        offset = midnight.utcoffset()
        assert offset is not None
        if offset.total_seconds() % 3600:
            raise AdapterError(f"{origin}: UTC offset {offset} is not a whole number of hours")
        scheduled = pd.Timestamp(row["sched_dep_utc"]).to_pydatetime()
        k = int((scheduled - midnight).total_seconds() // 3600)
        fid = flight_id(row["FlightDate"], str(row["Reporting_Airline"]).strip(),
                        int(float(row["Flight_Number_Reporting_Airline"])), origin, str(row["Dest"]).strip())
        out[fid] = AirportHour(origin, k, (midnight + timedelta(hours=k)).astimezone(UTC))
    return out