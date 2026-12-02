"""The hand-built 1-day, 3-airport fixture (task 6.1).

Checks that the normalized columns written by hand agree with the raw BTS rows and with an
independent timezone conversion, so the adapter tests start from correct inputs. Task 9 must
reproduce these normalized columns from the raw rows.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

pytestmark = pytest.mark.adapter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "aviation"
RAW = FIXTURES / "bts_day_fixture.csv"
NORMALIZED = FIXTURES / "bts_day_fixture_normalized.csv"
UTC_COLUMNS = ["sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc"]
BTS_COLUMNS = [
    "FlightDate", "Reporting_Airline", "Tail_Number", "Flight_Number_Reporting_Airline", "Origin", "Dest",
    "CRSDepTime", "DepTime", "DepDelayMinutes", "CRSArrTime", "ArrTime", "ArrDelayMinutes", "CRSElapsedTime",
    "Cancelled", "CancellationCode", "Diverted", "CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay",
    "LateAircraftDelay",
]  # fmt: skip
ZONES = {"JFK": "America/New_York", "ORD": "America/Chicago", "LAX": "America/Los_Angeles"}


def read(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def local_to_utc(date: str, hhmm: str, zone: str, day_offset: int = 0) -> datetime:
    local = datetime.fromisoformat(date).replace(
        hour=int(hhmm[:2]) % 24, minute=int(hhmm[2:]), tzinfo=ZoneInfo(zone)
    )
    return (local + timedelta(days=day_offset + (1 if hhmm == "2400" else 0))).astimezone(UTC)


def test_the_fixture_has_the_approved_shape() -> None:
    raw = read(RAW)
    assert list(raw.columns) == BTS_COLUMNS
    assert len(raw) == 15
    assert set(raw["Origin"]) | set(raw["Dest"]) == set(ZONES)
    assert set(raw["FlightDate"]) == {"2023-01-11"}
    assert raw["Cancelled"].astype(int).sum() == 2 and raw["Diverted"].astype(int).sum() == 1
    assert (raw["Tail_Number"] == "").sum() == 2
    assert raw["Tail_Number"].replace("", pd.NA).nunique() == 6


def test_normalized_file_repeats_the_raw_bts_columns_exactly() -> None:
    raw, norm = read(RAW), read(NORMALIZED)
    assert list(norm.columns[: len(BTS_COLUMNS)]) == BTS_COLUMNS
    assert norm[BTS_COLUMNS].equals(raw)
    assert list(norm.columns[len(BTS_COLUMNS) :]) == [
        "sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc",
        "crs_dep_local_raw", "dep_local_raw", "crs_arr_local_raw", "arr_local_raw", "origin_tz", "dest_tz",
    ]  # fmt: skip


def test_zones_and_original_local_text_are_preserved() -> None:
    n = read(NORMALIZED)
    assert (n["origin_tz"] == n["Origin"].map(ZONES)).all()
    assert (n["dest_tz"] == n["Dest"].map(ZONES)).all()
    assert (n["crs_dep_local_raw"] == n["CRSDepTime"]).all() and (n["dep_local_raw"] == n["DepTime"]).all()
    assert (n["crs_arr_local_raw"] == n["CRSArrTime"]).all() and (n["arr_local_raw"] == n["ArrTime"]).all()


def test_hand_computed_utc_values_match_an_independent_conversion() -> None:
    n = read(NORMALIZED)
    for _, r in n.iterrows():
        date = r["FlightDate"]
        sched = local_to_utc(date, r["CRSDepTime"], r["origin_tz"])
        assert pd.Timestamp(r["sched_dep_utc"]) == sched, r["Flight_Number_Reporting_Airline"]
        # Scheduled arrival is scheduled departure plus CRSElapsedTime (design section 4).
        arr = sched + timedelta(minutes=int(r["CRSElapsedTime"]))
        assert pd.Timestamp(r["sched_arr_utc"]) == arr
        assert arr.astimezone(ZoneInfo(r["dest_tz"])).strftime("%H%M") == r["CRSArrTime"]
        if r["DepTime"]:
            assert pd.Timestamp(r["actual_dep_utc"]) == local_to_utc(date, r["DepTime"], r["origin_tz"])
        else:
            assert r["actual_dep_utc"] == ""
        if r["ArrTime"]:
            actual_arr = pd.Timestamp(r["actual_arr_utc"])
            assert actual_arr.tz_convert(r["dest_tz"]).strftime("%H%M") == r["ArrTime"]
            # The local arrival date is the flight date, even when UTC has rolled over (the LAX to JFK row).
            assert actual_arr.tz_convert(r["dest_tz"]).strftime("%Y-%m-%d") == date
        else:
            assert r["actual_arr_utc"] == ""


def test_departure_delay_columns_agree_with_the_times() -> None:
    n = read(NORMALIZED)
    for _, r in n[n["DepTime"] != ""].iterrows():
        late = (pd.Timestamp(r["actual_dep_utc"]) - pd.Timestamp(r["sched_dep_utc"])).total_seconds() / 60
        assert late == int(r["DepDelayMinutes"])


def test_cancelled_and_diverted_rows_have_the_expected_blanks() -> None:
    n = read(NORMALIZED)
    cancelled = n[n["Cancelled"] == "1"]
    assert list(cancelled["Flight_Number_Reporting_Airline"]) == ["301", "501"]
    assert (cancelled["DepTime"] == "").all() and (cancelled["ArrTime"] == "").all()
    assert list(cancelled["CancellationCode"]) == ["B", "A"]
    diverted = n[n["Diverted"] == "1"]
    assert list(diverted["Flight_Number_Reporting_Airline"]) == ["701"]
    assert diverted.iloc[0]["DepTime"] == "0900" and diverted.iloc[0]["ArrTime"] == ""
