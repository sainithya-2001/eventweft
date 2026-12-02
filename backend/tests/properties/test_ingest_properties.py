"""Ingestion property tests (task 9.4; requirements 3.2, 3.3, 3.6, 13.1).

Random BTS-style rows, valid and invalid. The checks hold for whatever the rows contain: every normalized
timestamp is timezone-aware UTC, nothing is dropped or double counted, and the adapter accepts what ingestion keeps.
Dates avoid daylight-saving changes so local times round-trip exactly; the converter's behaviour on those dates has
its own unit tests.
"""
from __future__ import annotations

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
import pytest
from hypothesis import event, given, note
from hypothesis import strategies as st

from eventweft.domains.aviation import AdapterParams, build
from eventweft.ingest.bts import BTS_COLUMNS, NORMALIZED_COLUMNS, UTC_COLUMNS, normalize_frame, write_rows
from eventweft.ingest.quality import REASONS, QualityReport
from eventweft.ingest.timezones import airport_timezone, utc_to_local_hhmm

pytestmark = pytest.mark.ingest

DAYS = ["2023-01-04", "2023-01-11", "2023-02-01", "2023-07-12"]
AIRPORTS = ["JFK", "ORD", "LAX", "HNL", "ANC", "ZZZ", "PBI"]  # ZZZ is unknown; PBI is resolved by the zone override
AIRLINES = ["AA", "DL", "UA"]


def hhmm(minutes: int) -> str:
    return f"{minutes // 60 % 24:02d}{minutes % 60:02d}"


@st.composite
def raw_rows(draw: st.DrawFn) -> dict[str, Any]:
    """One raw BTS row. Mostly coherent, with some invalid or missing values."""
    crs_min = draw(st.integers(0, 1439))
    delay = draw(st.integers(0, 600))
    crs_text = draw(st.sampled_from([hhmm(crs_min)] * 12 + ["", "2460", "abcd"] + (["2400"] if crs_min == 0 else [])))
    dep_text = draw(st.sampled_from([hhmm(crs_min + delay)] * 12 + ["", "9999"] + (["2400"] if (crs_min + delay) % 1440 == 0 else [])))
    flags = draw(st.sampled_from([("0.00", "0.00")] * 10 + [("1.00", "0.00"), ("0.00", "1.00"), ("", "0.00"), ("0.00", ""), ("1.00", "1.00"), ("2", "0.00")]))
    cancelled = flags[0] == "1.00"
    elapsed = draw(st.sampled_from([str(x) + ".00" for x in (45, 90, 150, 300)] * 4 + ["", "0.00", "abc"]))
    arr_delay = draw(st.integers(0, 600))
    arr_text = draw(st.sampled_from([hhmm(draw(st.integers(0, 1439)))] * 5 + [""]))
    row: dict[str, Any] = {
        "FlightDate": draw(st.sampled_from(DAYS * 8 + ["2023-02-30", ""])),
        "Reporting_Airline": draw(st.sampled_from(AIRLINES * 6 + [""])),
        "Tail_Number": draw(st.sampled_from(["N1", "N2", "N3", "N4", ""])),
        "Flight_Number_Reporting_Airline": draw(st.sampled_from([str(n) for n in range(1, 30)] * 3 + ["", "x"])),
        "Origin": draw(st.sampled_from(AIRPORTS + AIRPORTS[:5] + [""])),
        "Dest": draw(st.sampled_from(AIRPORTS + AIRPORTS[:5] + [""])),
        "CRSDepTime": crs_text,
        "DepTime": "" if cancelled else dep_text,
        "DepDelayMinutes": f"{delay}.00",
        "CRSArrTime": hhmm(crs_min + 120),
        "ArrTime": arr_text,
        "ArrDelayMinutes": f"{arr_delay}.00",
        "CRSElapsedTime": elapsed,
        "Cancelled": flags[0],
        "CancellationCode": "B" if cancelled else "",
        "Diverted": flags[1],
        "CarrierDelay": draw(st.sampled_from(["", "", "0.00", "12.00"])),
        "WeatherDelay": "",
        "NASDelay": "",
        "SecurityDelay": "",
        "LateAircraftDelay": "",
    }
    return row


row_lists = st.lists(raw_rows(), min_size=1, max_size=25)


def to_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=list(BTS_COLUMNS))


def classify(rows: list[dict[str, Any]], report: QualityReport) -> None:
    note(repr(rows))
    summary = report.to_dict()
    if summary["totals"]["rows_excluded"]:
        event("some_rows_excluded")
    if summary["totals"]["rows_included"]:
        event("some_rows_included")
    for key, count in summary["excluded_by_reason"].items():
        if count:
            event(f"reason:{key}")
    for day in summary["days"]:
        for key in ("actual_departure_next_day", "actual_departure_previous_day", "crs_dep_time_2400", "dep_time_2400"):
            if day["notes"][key]:
                event(f"note:{key}")
    if summary["airports_missing_from_airportsdata"]:
        event("unknown_airport_present")
    if summary["zone_override_applied"]:
        event("zone_override_applied")


def every_value(rows: list[dict[str, Any]]) -> list[tuple[str, datetime]]:
    return [(c, r[c]) for r in rows for c in UTC_COLUMNS if r[c] is not None]


@given(row_lists)
def test_every_normalized_timestamp_is_timezone_aware_utc(rows: list[dict[str, Any]]) -> None:
    report = QualityReport()
    result = normalize_frame(to_frame(rows), report=report)
    classify(rows, report)
    for day in result.values():
        for r in (*day.included, *day.excluded):
            for column in UTC_COLUMNS:
                value = r[column]
                assert value is None or (isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() == timedelta(0)), (column, value)
    # The same holds after a round trip through Parquet, which is what the next stage reads.
    with tempfile.TemporaryDirectory() as tmp:
        for name, day in result.items():
            if day.included:
                path = Path(tmp) / f"{name}.parquet"
                write_rows(path, day.included, NORMALIZED_COLUMNS)
                table = pq.read_table(path)
                for column in UTC_COLUMNS:
                    assert str(table.schema.field(column).type) == "timestamp[ms, tz=UTC]"
                back = table.to_pandas()
                for column in UTC_COLUMNS:
                    for original, stored in zip((r[column] for r in day.included), back[column], strict=True):
                        assert (original is None and pd.isna(stored)) or pd.Timestamp(stored).to_pydatetime() == original


@given(row_lists)
def test_no_row_is_dropped_or_double_counted(rows: list[dict[str, Any]]) -> None:
    report = QualityReport()
    result = normalize_frame(to_frame(rows), report=report)
    classify(rows, report)
    included = [r for d in result.values() for r in d.included]
    excluded = [r for d in result.values() for r in d.excluded]
    assert len(included) + len(excluded) == len(rows)
    summary = report.to_dict()
    assert summary["totals"] == {"rows_read": len(rows), "rows_included": len(included), "rows_excluded": len(excluded)}
    recount: dict[str, int] = dict.fromkeys(REASONS, 0)
    for r in excluded:
        reasons = r["exclusion_reasons"].split(";")
        assert reasons and reasons == sorted(reasons) and set(reasons) <= set(REASONS)
        for reason in reasons:
            recount[reason] += 1
    assert summary["excluded_by_reason"] == recount  # every exclusion is counted under every reason that applies
    # A zone override is counted by row, in whichever role, and never as an exclusion.
    override = summary["zone_override_applied"].get("PBI", {"rows": 0, "rows_as_origin": 0, "rows_as_dest": 0})
    assert override["rows"] == sum(r["Origin"] == "PBI" or r["Dest"] == "PBI" for r in rows)
    assert override["rows_as_origin"] == sum(r["Origin"] == "PBI" for r in rows)
    assert override["rows_as_dest"] == sum(r["Dest"] == "PBI" for r in rows)
    assert not summary["airports_missing_from_airportsdata"].get("PBI")
    assert all("exclusion_reasons" not in r for r in included)


@given(row_lists)
def test_rows_ingestion_keeps_have_what_the_adapter_requires(rows: list[dict[str, Any]]) -> None:
    report = QualityReport()
    result = normalize_frame(to_frame(rows), report=report)
    classify(rows, report)
    for r in (x for d in result.values() for x in d.included):
        for column in ("FlightDate", "Reporting_Airline", "Flight_Number_Reporting_Airline", "Origin", "Dest", "CRSElapsedTime", "Cancelled", "Diverted"):
            assert r[column] is not None, column
        assert r["sched_dep_utc"] is not None and r["sched_arr_utc"] is not None and r["origin_tz"] is not None
        assert float(r["CRSElapsedTime"]) >= 1 and float(r["Cancelled"]) in (0.0, 1.0) and float(r["Diverted"]) in (0.0, 1.0)
        assert not (float(r["Cancelled"]) == 1.0 and float(r["Diverted"]) == 1.0)
        if float(r["Cancelled"]) == 0.0 and float(r["Diverted"]) == 0.0:
            assert r["actual_dep_utc"] is not None  # an operated flight keeps its actual departure
        else:
            assert r["actual_arr_utc"] is None or float(r["Cancelled"]) == 0.0
    for r in (x for d in result.values() for x in d.excluded):
        assert r["exclusion_reasons"]  # an excluded row always says why


@given(row_lists)
def test_local_times_round_trip_and_actual_times_sit_near_their_expected_instants(rows: list[dict[str, Any]]) -> None:
    result = normalize_frame(to_frame(rows))
    for r in (x for d in result.values() for x in (*d.included, *d.excluded)):
        if r["sched_dep_utc"] is not None:
            crs = r["CRSDepTime"].zfill(4)
            assert utc_to_local_hhmm(r["sched_dep_utc"], r["origin_tz"]) == ("0000" if crs == "2400" else crs)
            assert r["sched_arr_utc"] is None or r["sched_arr_utc"] - r["sched_dep_utc"] == timedelta(minutes=float(r["CRSElapsedTime"]))
        if r["actual_dep_utc"] is not None:
            dep = r["DepTime"].zfill(4)
            assert utc_to_local_hhmm(r["actual_dep_utc"], r["origin_tz"]) == ("0000" if dep == "2400" else dep)
            expected = r["sched_dep_utc"] + timedelta(minutes=float(r["DepDelayMinutes"]))
            assert abs(r["actual_dep_utc"] - expected) <= timedelta(hours=12)  # the nearest of three candidate dates
        if r["actual_arr_utc"] is not None:
            arr = r["ArrTime"].zfill(4)
            assert utc_to_local_hhmm(r["actual_arr_utc"], r["dest_tz"]) == ("0000" if arr == "2400" else arr)
        assert r["origin_tz"] == (airport_timezone(r["Origin"]) if r["Origin"] else None)
        assert r["dest_tz"] == (airport_timezone(r["Dest"]) if r["Dest"] else None)
        for raw, kept in (("CRSDepTime", "crs_dep_local_raw"), ("DepTime", "dep_local_raw"), ("CRSArrTime", "crs_arr_local_raw"), ("ArrTime", "arr_local_raw")):
            assert r[kept] == r[raw]  # the original local text is always kept


@given(row_lists, st.randoms(use_true_random=False))
def test_ingestion_is_deterministic_and_keeps_input_order_within_a_day(rows: list[dict[str, Any]], rng: Any) -> None:
    first = normalize_frame(to_frame(rows))
    again = normalize_frame(to_frame(rows))
    assert first == again
    def key_of(r: dict[str, Any]) -> tuple[str | None, ...]:
        return tuple(r[c] or None for c in BTS_COLUMNS)

    def is_subsequence(part: list[Any], whole: list[Any]) -> bool:
        it = iter(whole)
        return all(any(x == y for y in it) for x in part)

    for day, result in first.items():
        in_order = [key_of(r) for r in rows if (r["FlightDate"] or "invalid-date") == day]
        # Included rows and excluded rows each keep the order of the input.
        assert is_subsequence([key_of(r) for r in result.included], in_order)
        assert is_subsequence([key_of(r) for r in result.excluded], in_order)
        assert len(result.included) + len(result.excluded) == len(in_order)
    shuffled = list(rows)
    rng.shuffle(shuffled)
    other = normalize_frame(to_frame(shuffled))
    key = lambda r: tuple(str(r[c]) for c in NORMALIZED_COLUMNS)  # noqa: E731
    for day in first:
        assert sorted(map(key, first[day].included)) == sorted(map(key, other[day].included))
        assert len(first[day].excluded) == len(other[day].excluded)


@given(row_lists)
def test_the_adapter_accepts_every_row_ingestion_keeps_when_the_day_has_no_blockers(rows: list[dict[str, Any]]) -> None:
    report = QualityReport()
    result = normalize_frame(to_frame(rows), report=report)
    classify(rows, report)
    for day, day_rows in result.items():
        if not day_rows.included or day in report.duplicate_flight_ids or day in report.tails_with_several_airlines:
            continue
        df = pd.DataFrame(day_rows.included)
        origins = sorted(set(df["Origin"]))
        params = AdapterParams(
            t0_utc=datetime(2023, 1, 11, 12, 30, tzinfo=UTC),
            departure_rate_per_hour=dict.fromkeys(origins, 20),
            min_turnaround_s=dict.fromkeys(sorted(set(df["Reporting_Airline"])), 2700),
            rate_classification="assumed",
        )
        out = build(df, params)  # raises AdapterError if ingestion kept a row the adapter would refuse
        assert len(out.flights) == len(day_rows.included)
        event("adapter_built_a_day")
