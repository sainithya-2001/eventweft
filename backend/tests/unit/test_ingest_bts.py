"""BTS ingestion (tasks 9.3 and 9.5; requirements 3.1 to 3.6).

The central check: ingesting the raw hand-built fixture reproduces `bts_day_fixture_normalized.csv`, whose UTC values
were computed by hand, exactly. That is the independent cross-check of the conversion code.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
import pytest

from eventweft.domains.aviation import AdapterError, AdapterParams, build
from eventweft.ingest import bts
from eventweft.ingest.bts import (
    BTS_COLUMNS,
    EXCLUDED_COLUMNS,
    NORMALIZED_COLUMNS,
    IngestError,
    ingest,
    normalize_frame,
    normalize_row,
    read_bts,
    read_day,
    replay_days,
)
from eventweft.ingest.quality import REASONS, QualityReport

pytestmark = pytest.mark.ingest

REPO = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "aviation"
RAW_FIXTURE = FIXTURES / "bts_day_fixture.csv"
NORMALIZED_FIXTURE = FIXTURES / "bts_day_fixture_normalized.csv"
DAY = "2023-01-11"


def text(value: Any) -> str:
    """The text form used in the fixture CSV: blank for null, ISO `...Z` for UTC times."""
    if value is None or pd.isna(value):
        return ""
    if hasattr(value, "strftime"):
        return str(value.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return str(value)


def fixture_rows() -> list[dict[str, Any]]:
    raw, _ = read_bts(RAW_FIXTURE, [DAY])
    return raw.to_dict("records")  # type: ignore[return-value]


def row(flight_number: str = "101", **changes: Any) -> dict[str, Any]:
    """A fixture row, with columns changed. A value of None blanks the column."""
    base = next(r for r in fixture_rows() if r["Flight_Number_Reporting_Airline"] == flight_number)
    return {**base, **{k: ("" if v is None else v) for k, v in changes.items()}}


def frame(*rows: dict[str, Any]) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=list(BTS_COLUMNS))


# --- the independent cross-check --------------------------------------------------------------------------

def test_ingesting_the_raw_fixture_reproduces_the_hand_computed_normalized_csv_exactly() -> None:
    raw, total = read_bts(RAW_FIXTURE, [DAY])
    assert total == 15 and list(raw.columns) == list(BTS_COLUMNS)
    result = normalize_frame(raw)
    assert list(result) == [DAY] and result[DAY].excluded == []
    expected = pd.read_csv(NORMALIZED_FIXTURE, dtype=str, keep_default_na=False)
    assert list(NORMALIZED_COLUMNS) == list(expected.columns)  # the same columns, in the same order
    produced = pd.DataFrame(
        [{c: text(r[c]) for c in NORMALIZED_COLUMNS} for r in result[DAY].included], columns=list(NORMALIZED_COLUMNS)
    )
    assert len(produced) == len(expected) == 15
    for column in NORMALIZED_COLUMNS:
        assert list(produced[column]) == list(expected[column]), column
    pd.testing.assert_frame_equal(produced, expected)  # every cell, every row, in order


def test_the_fixture_has_no_exclusions_and_the_report_says_so() -> None:
    report = QualityReport()
    normalize_frame(read_bts(RAW_FIXTURE, [DAY])[0], report=report)
    summary = report.to_dict()
    assert summary["totals"] == {"rows_read": 15, "rows_included": 15, "rows_excluded": 0}
    assert set(summary["excluded_by_reason"].values()) == {0}
    assert summary["airports_missing_from_airportsdata"] == {} and summary["adapter_ready"] is True
    day = summary["days"][0]
    assert (day["cancelled"], day["diverted"]) == (2, 1)
    assert day["notes"]["actual_arrival_null_diverted"] == 0  # the fixture's diverted flight has no ArrTime


def test_the_normalized_fixture_rows_are_accepted_by_the_adapter() -> None:
    result = normalize_frame(read_bts(RAW_FIXTURE, [DAY])[0])
    df = pd.DataFrame(result[DAY].included)
    params = AdapterParams(
        t0_utc=pd.Timestamp("2023-01-11T12:30:00Z").to_pydatetime(),
        departure_rate_per_hour={"JFK": 12, "ORD": 12, "LAX": 6},
        min_turnaround_s={"AA": 2700, "DL": 2400},
        rate_classification="assumed",
    )
    out = build(df, params)
    assert len(out.flights) == 15 and out.quality.position_unknown_flights == 5


# --- exclusions are explicit and counted ------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("changes", "reasons"),
    [
        ({"CRSElapsedTime": None}, {"missing_crs_elapsed_time"}),
        ({"CRSElapsedTime": "0"}, {"invalid_crs_elapsed_time"}),
        ({"CRSElapsedTime": "abc"}, {"invalid_crs_elapsed_time"}),
        ({"CRSElapsedTime": "12.5"}, {"invalid_crs_elapsed_time"}),
        ({"Cancelled": None}, {"missing_cancelled_flag"}),
        ({"Cancelled": "2"}, {"invalid_cancelled_flag"}),
        ({"Diverted": None}, {"missing_diverted_flag"}),
        ({"Diverted": "x"}, {"invalid_diverted_flag"}),
        ({"Cancelled": "1", "Diverted": "1"}, {"cancelled_and_diverted"}),
        ({"CRSDepTime": None}, {"missing_crs_dep_time"}),
        ({"CRSDepTime": "2460"}, {"invalid_crs_dep_time"}),
        ({"Reporting_Airline": None}, {"missing_reporting_airline"}),
        ({"Flight_Number_Reporting_Airline": None}, {"missing_flight_number"}),
        ({"Flight_Number_Reporting_Airline": "x"}, {"invalid_flight_number"}),
        ({"Origin": None}, {"missing_origin"}),
        ({"Dest": None}, {"missing_dest"}),
        ({"FlightDate": "2023-02-30"}, {"invalid_flight_date"}),
        ({"Origin": "ZZZ"}, {"unknown_origin_airport"}),
        ({"DepTime": None}, {"operated_without_actual_departure"}),
        ({"DepTime": "9999"}, {"invalid_dep_time"}),
        ({"CRSElapsedTime": None, "DepTime": None}, {"missing_crs_elapsed_time", "operated_without_actual_departure"}),
    ],
)
def test_each_reason_for_exclusion(changes: dict[str, Any], reasons: set[str]) -> None:
    result = normalize_row(row(**changes))
    assert set(result.reasons) == reasons
    assert set(result.reasons) <= set(REASONS)


def test_reasons_that_do_not_exclude() -> None:
    assert normalize_row(row("301")).reasons == ()  # cancelled, no DepTime
    assert normalize_row(row("701")).reasons == ()  # diverted, no ArrTime
    assert normalize_row(row("601", Tail_Number=None)).reasons == ()  # a missing tail is handled by the adapter
    assert normalize_row(row(Tail_Number=None)).reasons == ()
    assert normalize_row(row("301", DepTime=None, ArrTime=None)).reasons == ()
    assert normalize_row(row("701", DepTime=None)).reasons == ()  # a diverted flight needs no actual departure


def test_excluded_rows_are_kept_with_their_reasons_and_counted_by_reason() -> None:
    rows = [
        row("101"),
        row("102", CRSElapsedTime=None),
        row("103", DepTime=None),
        row("201", CRSElapsedTime=None, DepTime=None),
        row("202", Origin="ZZZ"),
    ]
    report = QualityReport()
    result = normalize_frame(frame(*rows), report=report)[DAY]
    assert len(result.included) == 1 and len(result.excluded) == 4
    assert len(result.included) + len(result.excluded) == len(rows)  # nothing disappears
    by_number = {r["Flight_Number_Reporting_Airline"]: r["exclusion_reasons"] for r in result.excluded}
    assert by_number == {
        "102": "missing_crs_elapsed_time",
        "103": "operated_without_actual_departure",
        "201": "missing_crs_elapsed_time;operated_without_actual_departure",
        "202": "unknown_origin_airport",
    }
    summary = report.to_dict()
    assert summary["excluded_by_reason"]["missing_crs_elapsed_time"] == 2
    assert summary["excluded_by_reason"]["operated_without_actual_departure"] == 2
    assert summary["excluded_by_reason"]["unknown_origin_airport"] == 1
    assert summary["totals"] == {"rows_read": 5, "rows_included": 1, "rows_excluded": 4}  # a row with two reasons counts once
    assert summary["days"][0]["rows_excluded"] == 4
    assert all(set(r) == set(EXCLUDED_COLUMNS) for r in result.excluded)


@pytest.mark.parametrize(
    ("changes", "adapter_message"),
    [
        ({"CRSElapsedTime": None}, "required fields"),
        ({"Cancelled": None}, "required fields"),
        ({"Diverted": None}, "required fields"),
        ({"Cancelled": "1", "Diverted": "1"}, "both cancelled and diverted"),
        ({"CRSDepTime": None}, "required fields"),
        ({"CRSDepTime": "2460"}, "required fields"),
        ({"Reporting_Airline": None}, "required fields"),
        ({"Flight_Number_Reporting_Airline": None}, "required fields"),
        ({"Origin": None}, "required fields"),
        ({"Dest": None}, "required fields"),
        ({"Origin": "ZZZ"}, "required fields"),
        ({"DepTime": None}, "actual departure"),
    ],
)
def test_every_row_ingestion_excludes_would_have_been_refused_by_the_adapter(
    changes: dict[str, Any], adapter_message: str
) -> None:
    """The reasons above are the adapter's own refusals, so excluding them is explicit instead of a crash later."""
    result = normalize_frame(frame(row(**changes)))[DAY]
    assert len(result.excluded) == 1 and not result.included
    df = pd.DataFrame(result.excluded)
    params = AdapterParams(
        t0_utc=pd.Timestamp("2023-01-11T12:30:00Z").to_pydatetime(),
        departure_rate_per_hour={"JFK": 12, "ORD": 12, "LAX": 6, "ZZZ": 1},
        min_turnaround_s={"AA": 2700, "DL": 2400},
        rate_classification="assumed",
    )
    with pytest.raises(AdapterError, match=adapter_message):
        build(df, params)


def test_airports_missing_from_airportsdata_are_reported_by_code_with_row_counts() -> None:
    rows = [
        row("101", Origin="ZZZ"),  # origin unknown: excluded
        row("102", Origin="ZZY", Dest="ZZZ"),  # both unknown: excluded
        row("103", Dest="ZZZ"),  # destination unknown: kept, with no destination time zone or arrival
        row("201", Origin="ZZZ", Dest="ZZZ"),  # one code in both roles counts as one row
        row("202"),
    ]
    report = QualityReport()
    out = normalize_frame(frame(*rows), report=report)[DAY]
    assert [r["Flight_Number_Reporting_Airline"] for r in out.included] == ["103", "202"]
    kept = out.included[0]
    assert kept["dest_tz"] is None and kept["actual_arr_utc"] is None and kept["sched_arr_utc"] is not None
    airports = report.to_dict()["airports_missing_from_airportsdata"]
    assert airports == {
        "ZZY": {"rows": 1, "rows_as_dest": 0, "rows_as_origin": 1},
        "ZZZ": {"rows": 4, "rows_as_dest": 3, "rows_as_origin": 2},
    }
    assert report.to_dict()["days"][0]["notes"]["actual_arrival_unresolved"] >= 1


def test_an_injected_zone_lookup_is_used() -> None:
    def zones(code: str) -> str | None:
        return {"JFK": "America/New_York", "ORD": "America/Chicago"}.get(code)

    out = normalize_frame(frame(row("101"), row("102")), zone_of=zones)[DAY]  # JFK to ORD, then ORD to LAX
    assert [r["Flight_Number_Reporting_Airline"] for r in out.included] == ["101", "102"]
    assert out.included[1]["dest_tz"] is None


# --- the zone override ----------------------------------------------------------------------------------------------

def test_a_zone_override_is_applied_and_counted_not_excluded() -> None:
    rows = [
        row("101", Origin="PBI", Dest="ORD"),  # origin through the override
        row("102", Origin="ORD", Dest="PBI"),  # destination through the override
        row("103", Origin="PBI", Dest="PBI"),  # one code in both roles: one row
        row("201"),  # JFK to ORD: airportsdata only
    ]
    report = QualityReport()
    out = normalize_frame(frame(*rows), report=report)[DAY]
    assert len(out.included) == 4 and out.excluded == []  # an override is not an exclusion
    pbi_origin, pbi_dest = out.included[0], out.included[1]
    assert pbi_origin["origin_tz"] == "America/New_York" and pbi_origin["sched_dep_utc"] is not None
    assert pbi_dest["dest_tz"] == "America/New_York" and pbi_dest["actual_arr_utc"] is not None
    summary = report.to_dict()
    assert summary["zone_override_applied"] == {
        "PBI": {
            "zone": "America/New_York",
            "source_note": "FAA/IATA airport location: Palm Beach International, West Palm Beach, Florida (Eastern time).",
            "rows_as_origin": 2, "rows_as_dest": 2, "rows": 3,
        }  # fmt: skip
    }
    assert summary["airports_missing_from_airportsdata"] == {}  # PBI is no longer missing
    assert summary["excluded_by_reason"]["unknown_origin_airport"] == 0
    assert summary["totals"] == {"rows_read": 4, "rows_included": 4, "rows_excluded": 0}


def test_the_fixture_uses_no_override() -> None:
    report = QualityReport()
    normalize_frame(read_bts(RAW_FIXTURE, [DAY])[0], report=report)
    assert report.to_dict()["zone_override_applied"] == {}


def test_a_zone_override_is_not_counted_for_a_code_the_lookup_resolved_itself() -> None:
    # With a lookup that knows PBI, the default override check still says PBI came from the table; a custom check overrides that.
    report = QualityReport()
    normalize_frame(frame(row("101", Origin="PBI")), override_of=lambda code: False, report=report)
    assert report.to_dict()["zone_override_applied"] == {}


def test_an_override_changes_the_time_conversion_only_for_the_overridden_airport() -> None:
    with_override = normalize_row(row("101", Origin="PBI"))
    jfk_like = normalize_row(row("101", Origin="JFK"))
    assert with_override.values["sched_dep_utc"] == jfk_like.values["sched_dep_utc"]  # both are Eastern time
    assert normalize_row(row("101", Origin="ZZZ")).reasons == ("unknown_origin_airport",)  # no override for other codes


# --- time rules ------------------------------------------------------------------------------------------------------

def test_a_departure_after_midnight_is_placed_on_the_next_local_date_and_counted() -> None:
    late = row("101", CRSDepTime="2330", DepTime="0015", DepDelayMinutes="45.00", CRSArrTime="0200", ArrTime="0247")
    report = QualityReport()
    r = normalize_frame(frame(late), report=report)[DAY].included[0]
    assert r["sched_dep_utc"].isoformat() == "2023-01-12T04:30:00+00:00"  # 23:30 EST on Jan 11
    assert r["actual_dep_utc"].isoformat() == "2023-01-12T05:15:00+00:00"  # 00:15 EST on Jan 12
    assert (r["crs_dep_local_raw"], r["dep_local_raw"]) == ("2330", "0015")  # original text kept
    assert report.to_dict()["days"][0]["notes"]["actual_departure_next_day"] == 1


def test_an_early_departure_across_midnight_is_placed_on_the_previous_date_and_counted() -> None:
    early = row("101", CRSDepTime="0005", DepTime="2355", DepDelayMinutes="0.00", ArrTime="0745")
    report = QualityReport()
    r = normalize_frame(frame(early), report=report)[DAY].included[0]
    assert r["actual_dep_utc"].isoformat() == "2023-01-11T04:55:00+00:00"
    assert report.to_dict()["days"][0]["notes"]["actual_departure_previous_day"] == 1


def test_2400_is_midnight_at_the_end_of_the_date_and_counted() -> None:
    r2400 = row("101", CRSDepTime="2400", DepTime="2400", DepDelayMinutes="0.00")
    report = QualityReport()
    r = normalize_frame(frame(r2400), report=report)[DAY].included[0]
    assert r["sched_dep_utc"].isoformat() == "2023-01-12T05:00:00+00:00"
    assert r["actual_dep_utc"] == r["sched_dep_utc"]
    notes = report.to_dict()["days"][0]["notes"]
    assert (notes["crs_dep_time_2400"], notes["dep_time_2400"]) == (1, 1)


def test_scheduled_arrival_adds_the_elapsed_time_and_crosses_utc_midnight() -> None:
    r = normalize_frame(frame(row("103")))[DAY].included[0]  # LAX to JFK, 12:00 PST for 300 min
    assert r["sched_arr_utc"].isoformat() == "2023-01-12T01:00:00+00:00"
    assert r["actual_arr_utc"].isoformat() == "2023-01-12T01:00:00+00:00"


def test_diverted_flights_have_no_actual_arrival_and_cancelled_flights_no_actual_times() -> None:
    diverted = row("701", ArrTime="1042", ArrDelayMinutes="12.00")  # BTS can fill ArrTime for a diverted flight
    cancelled = row("301", DepTime="0800", ArrTime="1130")
    report = QualityReport()
    out = normalize_frame(frame(diverted, cancelled), report=report)[DAY].included
    assert out[0]["actual_arr_utc"] is None and out[0]["actual_dep_utc"] is not None  # it did depart
    assert out[1]["actual_dep_utc"] is None and out[1]["actual_arr_utc"] is None
    assert (out[0]["arr_local_raw"], out[1]["dep_local_raw"]) == ("1042", "0800")  # the original text stays
    notes = report.to_dict()["days"][0]["notes"]
    assert notes["actual_arrival_null_diverted"] == 1 and notes["cancelled_with_actual_times"] == 1


def test_bts_columns_are_kept_as_the_raw_text() -> None:
    real_style = row("102", CRSElapsedTime="270.00", Cancelled="0.00", Diverted="0.00", DepDelayMinutes="25.00", CarrierDelay="0.00")
    r = normalize_frame(frame(real_style))[DAY].included[0]
    assert (r["CRSElapsedTime"], r["Cancelled"], r["Diverted"], r["DepDelayMinutes"]) == ("270.00", "0.00", "0.00", "25.00")
    assert r["CarrierDelay"] == "0.00" and r["NASDelay"] == "13"  # the delay-cause fields are unchanged
    assert r["CancellationCode"] is None  # blank becomes null


def test_delay_cause_fields_are_noted_and_checked_against_the_15_minute_rule() -> None:
    report = QualityReport()
    normalize_frame(frame(row("102"), row("101", NASDelay="5", ArrDelayMinutes="3")), report=report)
    notes = report.to_dict()["days"][0]["notes"]
    assert notes["cause_fields_populated"] == 2 and notes["cause_fields_populated_below_15_min"] == 1


def test_adapter_blockers_are_reported_not_hidden() -> None:
    rows = [row("101"), row("101", Tail_Number="N999ZZ"), row("102", Tail_Number="N777AA"), row("202", Tail_Number="N777AA", Reporting_Airline="DL")]
    report = QualityReport()
    normalize_frame(frame(*rows), report=report)
    blockers = report.to_dict()["adapter_blockers"]
    assert report.adapter_ready is False
    assert blockers["duplicate_flight_ids"] == {DAY: ["20230111-AA0101-JFKORD"]}
    assert blockers["tails_with_several_airlines"] == {DAY: ["N777AA"]}


def test_whole_hour_offsets_are_checked_per_airport() -> None:
    def zones(code: str) -> str | None:
        return {"JFK": "Asia/Kolkata", "ORD": "America/Chicago"}.get(code)

    report = QualityReport()
    normalize_frame(frame(row("101")), zone_of=zones, report=report)
    assert report.to_dict()["airports_with_non_whole_hour_offset"] == ["JFK"]


# --- reading and writing -------------------------------------------------------------------------------------------------

def make_zip(path: Path, csv_name: str = "On_Time_Reporting_Carrier_On_Time_Performance_(1987_present)_2023_1.csv") -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(csv_name, RAW_FIXTURE.read_text(encoding="utf-8"))
        z.writestr("readme.html", "<html></html>")
    return path


def test_read_bts_reads_a_zip_and_filters_the_days(tmp_path: Path) -> None:
    z = make_zip(tmp_path / "month.zip")
    df, total = read_bts(z, [DAY])
    assert total == 15 and len(df) == 15
    none, total = read_bts(z, ["2023-01-12"])
    assert total == 15 and len(none) == 0
    assert read_bts(z, None)[0].equals(read_bts(RAW_FIXTURE, None)[0])


def test_a_zip_with_two_csv_files_is_refused(tmp_path: Path) -> None:
    with zipfile.ZipFile(tmp_path / "bad.zip", "w") as z:
        z.writestr("a.csv", "x")
        z.writestr("b.csv", "y")
    with pytest.raises(IngestError, match="one CSV"):
        read_bts(tmp_path / "bad.zip")


def test_ingest_writes_parquet_manifest_and_quality_report(tmp_path: Path) -> None:
    raw = tmp_path / "raw.csv"
    lines = RAW_FIXTURE.read_text(encoding="utf-8").splitlines()
    lines[2] = lines[2].replace(",270,0,,0,", ",,0,,0,")  # blank the elapsed time of the second row
    raw.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    manifest = ingest([raw], [DAY], out)
    assert sorted(p.name for p in out.iterdir()) == [f"{DAY}.excluded.parquet", f"{DAY}.parquet", "data_quality.json", "manifest.json"]
    kinds = {f["kind"]: f for f in manifest["files"]}
    assert (kinds["model_input"]["rows"], kinds["excluded"]["rows"]) == (14, 1)
    for entry in manifest["files"]:
        path = out / entry["path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]
        assert pq.ParquetFile(path).metadata.num_rows == entry["rows"]
    quality = json.loads((out / "data_quality.json").read_text(encoding="utf-8"))
    assert hashlib.sha256((out / "data_quality.json").read_bytes()).hexdigest() == manifest["data_quality"]["sha256"]
    assert quality["totals"] == {"rows_read": 15, "rows_included": 14, "rows_excluded": 1}
    assert quality["excluded_by_reason"]["missing_crs_elapsed_time"] == 1
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8")) == manifest
    excluded = pq.read_table(out / f"{DAY}.excluded.parquet").to_pandas()
    assert list(excluded.columns) == list(EXCLUDED_COLUMNS) and excluded["exclusion_reasons"].iloc[0] == "missing_crs_elapsed_time"
    assert manifest["raw_files"][0]["rows_in_file"] == 15 and len(manifest["raw_files"][0]["sha256"]) == 64


def test_the_parquet_file_has_the_fixture_columns_and_utc_timestamps(tmp_path: Path) -> None:
    ingest([RAW_FIXTURE], [DAY], tmp_path)
    table = pq.read_table(tmp_path / f"{DAY}.parquet")
    assert table.column_names == list(NORMALIZED_COLUMNS)
    for column in ("sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc"):
        assert str(table.schema.field(column).type) == "timestamp[ms, tz=UTC]"
    expected = pd.read_csv(NORMALIZED_FIXTURE, dtype=str, keep_default_na=False)
    back = table.to_pandas()
    produced = pd.DataFrame({c: [text(v) for v in back[c]] for c in NORMALIZED_COLUMNS})
    pd.testing.assert_frame_equal(produced, expected)  # the same cells after a round trip through Parquet


def test_ingest_is_byte_identical_when_repeated(tmp_path: Path) -> None:
    ingest([RAW_FIXTURE], [DAY], tmp_path / "a")
    ingest([RAW_FIXTURE], [DAY], tmp_path / "b")
    names = sorted(p.name for p in (tmp_path / "a").iterdir())
    assert names == sorted(p.name for p in (tmp_path / "b").iterdir())
    for name in names:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes(), name


def test_a_requested_day_with_no_rows_stops_the_run_before_anything_is_written(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="2023-01-12"):
        ingest([RAW_FIXTURE], [DAY, "2023-01-12"], tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_the_command_line_reports_missing_inputs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert bts.main(["--raw", str(tmp_path)]) == 2
    assert "docs/data.md" in capsys.readouterr().err
    assert bts.main([str(RAW_FIXTURE), "--out", str(tmp_path / "out")]) == 1  # the nine days are not in the fixture
    assert "no rows for requested days" in capsys.readouterr().err


def test_the_ingested_days_come_from_the_replay_config() -> None:
    assert replay_days() == [
        "2023-01-03", "2023-01-04", "2023-01-05", "2023-01-06", "2023-01-09",
        "2023-01-11", "2023-01-18", "2023-01-25", "2023-02-01", "2023-02-08", "2023-02-15",
    ]  # fmt: skip


def test_flight_ids_match_the_adapters() -> None:
    from eventweft.domains.aviation.adapter import flight_id as adapter_id

    assert bts.flight_id("2023-01-11", "AA", 101, "JFK", "ORD") == adapter_id("2023-01-11", "AA", 101, "JFK", "ORD")
    assert bts.flight_id("2023-01-11", "9E", 4628, "BDL", "LGA") == "20230111-9E4628-BDLLGA"


# --- excluded rows that carry a tail number break that tail's chain -----------------------------------------------------

def adapter_params(origins: list[str], airlines: list[str]) -> AdapterParams:
    return AdapterParams(
        t0_utc=pd.Timestamp("2023-01-11T12:30:00Z").to_pydatetime(),
        departure_rate_per_hour=dict.fromkeys(origins, 20),
        min_turnaround_s=dict.fromkeys(airlines, 2700),
        rate_classification="assumed",
    )


def test_excluded_rows_with_a_tail_are_counted_in_the_report() -> None:
    rows = [
        row("101", CRSElapsedTime=None),  # excluded, tail N101AA
        row("102", CRSElapsedTime=None, Tail_Number=None),  # excluded, no tail
        row("601", CRSElapsedTime=None),  # excluded, no tail (F12 has none)
        row("103"),
    ]
    report = QualityReport()
    normalize_frame(frame(*rows), report=report)
    summary = report.to_dict()
    assert summary["excluded_rows_with_tail"]["total"] == 1
    assert summary["excluded_rows_with_tail"]["by_day"] == {DAY: 1}
    assert summary["days"][0]["excluded_with_tail"] == 1
    assert summary["totals"]["rows_excluded"] == 3


def test_read_day_returns_the_included_and_excluded_rows(tmp_path: Path) -> None:
    raw = tmp_path / "raw.csv"
    lines = RAW_FIXTURE.read_text(encoding="utf-8").splitlines()
    lines[2] = lines[2].replace(",270,0,,0,", ",,0,,0,")
    raw.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ingest([raw], [DAY], tmp_path / "out")
    included, excluded = read_day(tmp_path / "out", DAY)
    assert (len(included), len(excluded)) == (14, 1)
    assert excluded["Tail_Number"].iloc[0] == "N101AA" and not pd.isna(excluded["sched_dep_utc"].iloc[0])
    ingest([RAW_FIXTURE], [DAY], tmp_path / "clean")
    included, excluded = read_day(tmp_path / "clean", DAY)
    assert len(included) == 15 and excluded.empty and list(excluded.columns) == list(EXCLUDED_COLUMNS)


def test_an_excluded_row_breaks_its_tails_chain_from_ingestion_to_the_adapter(tmp_path: Path) -> None:
    """F2 (ORD to LAX, tail N101AA) loses its elapsed time. Without a marker F3 would be judged against F1 alone."""
    raw = tmp_path / "raw.csv"
    lines = RAW_FIXTURE.read_text(encoding="utf-8").splitlines()
    lines[2] = lines[2].replace(",270,0,,0,", ",,0,,0,")
    raw.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ingest([raw], [DAY], tmp_path / "out")
    included, excluded = read_day(tmp_path / "out", DAY)
    params = adapter_params(["JFK", "ORD", "LAX"], ["AA", "DL"])
    f3 = "20230111-AA0103-LAXJFK"
    without = next(n for n in build(included, params).flights if n.flight_id == f3)
    assert without.break_reasons == ("origin_mismatch",)  # F1 arrived at ORD, F3 leaves LAX: a break, for the wrong reason
    out = build(included, params, excluded)
    with_marker = next(n for n in out.flights if n.flight_id == f3)
    assert (with_marker.position_status.value, with_marker.break_reasons) == ("unknown", ("excluded_row",))
    assert next(b for b in out.chain_breaks if b.flight_id == f3).predecessor_id == "20230111-AA0102-ORDLAX"
    assert out.quality.chain_breaks_by_reason["excluded_row"] == 1 and out.quality.excluded_row_markers == 1


NORMALIZED_EXISTS = (REPO / "data" / "normalized" / "manifest.json").exists()


@pytest.mark.skipif(not NORMALIZED_EXISTS, reason="no normalized data written yet")
def test_flight_3410_on_n408sy_is_position_unknown_because_of_the_excluded_row() -> None:
    """2023-01-05: cancelled OO 3402 SFO to PSP (tail N408SY) has no elapsed time and is excluded.

    Without it in the chain, 3410 (PSP to SFO) linked to 3402 OAK to PSP as a valid rotation and looked located at PSP.
    """
    included, excluded = read_day(REPO / "data" / "normalized", "2023-01-05")
    assert len(excluded) == 1 and excluded["Tail_Number"].iloc[0] == "N408SY"
    params = adapter_params(sorted(included["Origin"].unique()), sorted(included["Reporting_Airline"].unique()))
    params = AdapterParams(
        pd.Timestamp("2023-01-05T12:30:00Z").to_pydatetime(), params.departure_rate_per_hour, params.min_turnaround_s, "assumed"
    )
    f3410 = "20230105-OO3410-PSPSFO"
    before = next(n for n in build(included, params).flights if n.flight_id == f3410)
    assert (before.position_status.value, before.position_airport, before.break_reasons) == ("chain_simulated", "PSP", ())
    out = build(included, params, excluded)
    after = next(n for n in out.flights if n.flight_id == f3410)
    assert (after.position_status.value, after.position_airport) == ("unknown", None)
    assert after.position_unknown and after.break_reasons == ("excluded_row",)
    brk = next(b for b in out.chain_breaks if b.flight_id == f3410)
    assert (brk.predecessor_id, brk.tail, brk.reasons) == ("20230105-OO3402-SFOPSP", "N408SY", ("excluded_row",))
    assert out.quality.chain_breaks_by_reason["excluded_row"] == 1 and out.quality.excluded_row_markers == 1
    # Nothing else changed: the marker is not an activity and no other flight's break reasons moved.
    base = build(included, params)
    assert len(out.model.activities) == len(base.model.activities)
    differing = [a.id for a, b in zip(out.model.activities, base.model.activities, strict=True) if a != b]
    assert differing == [f3410]


@pytest.mark.skipif(not NORMALIZED_EXISTS, reason="no normalized data written yet")
def test_every_committed_excluded_row_with_a_tail_is_counted_by_the_report() -> None:
    manifest = json.loads((REPO / "data" / "normalized" / "manifest.json").read_text(encoding="utf-8"))
    report = json.loads((REPO / "data" / "normalized" / "data_quality.json").read_text(encoding="utf-8"))
    total = 0
    for entry in manifest["files"]:
        if entry["kind"] == "excluded":
            frame_ = pq.read_table(REPO / "data" / "normalized" / entry["path"]).to_pandas()
            total += int(frame_["Tail_Number"].notna().sum())
    assert report["excluded_rows_with_tail"]["total"] == total == 1

# --- the committed normalized files and the downloaded raw files ------------------------------------------------------

NORMALIZED_DIR = REPO / "data" / "normalized"
RAW_DIR = REPO / "data" / "raw"


@pytest.mark.skipif(not (NORMALIZED_DIR / "manifest.json").exists(), reason="no normalized data written yet")
def test_committed_normalized_files_match_their_manifest() -> None:
    manifest = json.loads((NORMALIZED_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["days"] == replay_days()
    assert {f["day"] for f in manifest["files"]} == set(replay_days())
    for entry in manifest["files"]:
        path = NORMALIZED_DIR / entry["path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"], entry["path"]
        assert pq.ParquetFile(path).metadata.num_rows == entry["rows"], entry["path"]
        table = pq.read_table(path)
        assert table.column_names == list(EXCLUDED_COLUMNS if entry["kind"] == "excluded" else NORMALIZED_COLUMNS)
    quality = NORMALIZED_DIR / manifest["data_quality"]["path"]
    assert hashlib.sha256(quality.read_bytes()).hexdigest() == manifest["data_quality"]["sha256"]
    report = json.loads(quality.read_text(encoding="utf-8"))
    included = sum(f["rows"] for f in manifest["files"] if f["kind"] == "model_input")
    excluded = sum(f["rows"] for f in manifest["files"] if f["kind"] == "excluded")
    assert (report["totals"]["rows_included"], report["totals"]["rows_excluded"]) == (included, excluded)
    assert report["totals"]["rows_read"] == included + excluded  # every selected row is in exactly one file


@pytest.mark.skipif(not (NORMALIZED_DIR / "manifest.json").exists(), reason="no normalized data written yet")
def test_the_committed_quality_report_records_the_override_and_no_unknown_airports() -> None:
    report = json.loads((NORMALIZED_DIR / "data_quality.json").read_text(encoding="utf-8"))
    pbi = report["zone_override_applied"]["PBI"]
    assert pbi["zone"] == "America/New_York" and pbi["rows"] > 0
    assert max(pbi["rows_as_origin"], pbi["rows_as_dest"]) <= pbi["rows"] <= pbi["rows_as_origin"] + pbi["rows_as_dest"]
    assert report["airports_missing_from_airportsdata"] == {}
    assert report["excluded_by_reason"]["unknown_origin_airport"] == 0
    docs = (REPO / "docs" / "data.md").read_text(encoding="utf-8")
    limits = (REPO / "docs" / "limitations.md").read_text(encoding="utf-8")
    for text_ in (docs, limits):
        assert "PBI" in text_ and "America/New_York" in text_ and "zone override applied" in text_
    assert f"{report['totals']['rows_read']:,}" in docs and f"{report['totals']['rows_included']:,}" in docs
    assert f"{pbi['rows']:,}" in docs and f"{pbi['rows']:,}" in limits


@pytest.mark.skipif(not (NORMALIZED_DIR / "manifest.json").exists(), reason="no normalized data written yet")
def test_the_manifest_and_docs_data_md_record_the_same_raw_file_hashes() -> None:
    manifest = json.loads((NORMALIZED_DIR / "manifest.json").read_text(encoding="utf-8"))
    docs = (REPO / "docs" / "data.md").read_text(encoding="utf-8")
    for entry in manifest["raw_files"]:
        assert entry["sha256"] in docs, entry["name"]
        assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])


@pytest.mark.skipif(
    not (NORMALIZED_DIR / "manifest.json").exists() or len(list(RAW_DIR.glob(bts.RAW_FILE_GLOB))) < 2,
    reason="needs the raw BTS files in data/raw and the committed normalized data",
)
def test_reingesting_the_raw_files_reproduces_the_committed_outputs_byte_for_byte(tmp_path: Path) -> None:
    ingest(sorted(RAW_DIR.glob(bts.RAW_FILE_GLOB)), replay_days(), tmp_path)
    committed = {p.name for p in NORMALIZED_DIR.iterdir() if p.name != ".gitkeep"}
    assert committed == {p.name for p in tmp_path.iterdir()}
    for name in sorted(committed):
        assert (tmp_path / name).read_bytes() == (NORMALIZED_DIR / name).read_bytes(), name
