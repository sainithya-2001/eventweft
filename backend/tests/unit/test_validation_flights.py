"""Normalized rows to flights, modelled delays from stored results, the two panels, and the results document."""
from __future__ import annotations

from datetime import UTC, date, datetime
from fractions import Fraction as Fr
from pathlib import Path

import pandas as pd
import pytest

from eventweft.domains.aviation.buckets import airport_hour_buckets
from eventweft.validation import causes
from eventweft.validation.cohorts import Cohort
from eventweft.validation.flights import (
    attach_modelled,
    delay_seconds,
    flights_from_frame,
    local_midnight_utc,
    modelled_delay,
    unknown_in_result,
)
from eventweft.validation.metrics import Cell, Flight, MetricsError, Modelled, Validation, tabulate
from eventweft.validation.report import metrics_json, reporting_airports, variant_block

pytestmark = pytest.mark.validation

INCIDENT = date(2023, 1, 11)
NY, LA = "America/New_York", "America/Los_Angeles"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "aviation" / "bts_day_fixture_normalized.csv"


def row(n: int, day: str, origin: str, tz: str, sched_utc: str, *, cancelled: str = "0.00", diverted: str = "0.00",
        delay: str = "0.00") -> dict[str, object]:  # fmt: skip
    return {
        "FlightDate": day, "Reporting_Airline": "AA", "Flight_Number_Reporting_Airline": str(n), "Origin": origin,
        "Dest": "ZZZ", "Cancelled": cancelled, "Diverted": diverted, "DepDelayMinutes": delay, "origin_tz": tz,
        "sched_dep_utc": pd.Timestamp(sched_utc, tz="UTC"),
    }  # fmt: skip


def test_a_control_day_row_lines_up_by_local_clock_hour() -> None:
    df = pd.DataFrame([
        row(1, "2023-02-08", "JFK", NY, "2023-02-08T12:30:00"),  # 07:30 local -> k = 7
        row(2, "2023-02-08", "LAX", LA, "2023-02-08T20:10:00"),  # 12:10 local -> k = 12
        row(3, "2023-02-08", "JFK", NY, "2023-02-09T05:00:00"),  # 00:00 on the next day: k = 24
    ])  # fmt: skip
    a, b, c = flights_from_frame(df, INCIDENT)
    assert (a.airport, a.k, a.hour) == ("JFK", 7, datetime(2023, 1, 11, 12, tzinfo=UTC))  # Jan 11 midnight EST is 05:00Z
    assert (b.airport, b.k, b.hour) == ("LAX", 12, datetime(2023, 1, 11, 20, tzinfo=UTC))  # Jan 11 midnight PST is 08:00Z
    assert (c.k, c.hour) == (24, datetime(2023, 1, 12, 5, tzinfo=UTC))


def test_delay_cancelled_diverted_and_missing_rows() -> None:
    df = pd.DataFrame([
        row(1, "2023-01-11", "JFK", NY, "2023-01-11T12:00:00", delay="12.50"),
        row(2, "2023-01-11", "JFK", NY, "2023-01-11T12:00:00", delay="-5.00"),
        row(3, "2023-01-11", "JFK", NY, "2023-01-11T12:00:00", delay=""),
        row(4, "2023-01-11", "JFK", NY, "2023-01-11T12:00:00", cancelled="1.00", delay="30.00"),
        row(5, "2023-01-11", "JFK", NY, "2023-01-11T12:00:00", diverted="1.00", delay="45.00"),
    ])  # fmt: skip
    flights = flights_from_frame(df, INCIDENT, position_unknown={"x"})
    assert [f.delay_s for f in flights] == [750, 0, None, None, None]  # a cancelled or diverted flight carries no delay
    assert [f.cohort for f in flights] == [
        Cohort(1, 0, 1, 0, 0, 1), Cohort(1, 0, 1, 0, 0, 1), Cohort(1, 0, 1, 0, 1, 0),
        Cohort(1, 1, 0, 0, 0, 0), Cohort(1, 0, 1, 1, 0, 0),
    ]  # fmt: skip


def test_delay_seconds() -> None:
    assert delay_seconds("12.50") == 750 and delay_seconds(-3.0) == 0 and delay_seconds("0.00") == 0
    assert delay_seconds(None) is None and delay_seconds("") is None and delay_seconds(float("nan")) is None
    assert delay_seconds("abc") is None


def test_a_bad_flag_is_an_error() -> None:
    df = pd.DataFrame([row(1, "2023-01-11", "JFK", NY, "2023-01-11T12:00:00", cancelled="2.00")])
    with pytest.raises(MetricsError, match="Cancelled"):
        flights_from_frame(df, INCIDENT)


def test_position_unknown_flights_are_flagged_by_id() -> None:
    df = pd.DataFrame([row(1, "2023-01-11", "JFK", NY, "2023-01-11T12:00:00"), row(2, "2023-01-11", "JFK", NY, "2023-01-11T13:00:00")])
    ids = [f.flight_id for f in flights_from_frame(df, INCIDENT)]
    flagged = flights_from_frame(df, INCIDENT, position_unknown={ids[1]})
    assert [f.position_unknown for f in flagged] == [False, True]


def test_a_half_hour_zone_is_refused() -> None:
    with pytest.raises(MetricsError):
        local_midnight_utc("Asia/Kolkata", INCIDENT)


def test_buckets_agree_with_the_adapter_buckets_on_the_fixture() -> None:
    df = pd.read_csv(FIXTURE, dtype=str, keep_default_na=False)
    for c in ("sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc"):
        df[c] = pd.to_datetime(df[c].replace("", pd.NA), utc=True)
    expected = airport_hour_buckets(df)
    got = {f.flight_id: (f.airport, f.k, f.hour) for f in flights_from_frame(df, INCIDENT)}
    assert got == {fid: (b.airport, b.k, b.utc_hour) for fid, b in expected.items()}


# --- modelled delay from a stored result ---------------------------------------------------------------------

def act(fid: str, sched: int, sim: int, *, fixed: bool = False, parts: tuple[int, int, int, int] = (0, 0, 0, 0),
        status: str = "chain_start") -> dict[str, object]:  # fmt: skip
    return {"activity_id": fid, "fixed": fixed, "scheduled_start": sched, "sim_start": sim, "pre_t0_backlog": parts[0],
            "rotation_wait": parts[1], "outage_hold": parts[2], "capacity_queue": parts[3], "chain_status": status}  # fmt: skip


def flight(fid: str, delay: int | None, **kw: bool) -> Flight:
    return Flight(fid, "AAA", 1, datetime(2023, 1, 11, 12, tzinfo=UTC), kw.get("cancelled", False), False, delay)


def test_modelled_delay_is_simulated_start_minus_scheduled_and_never_negative() -> None:
    assert modelled_delay(act("a", 1000, 1600, parts=(0, 100, 200, 300)), 0) == (600, (0, 100, 200, 300))
    assert modelled_delay(act("a", 1000, 900), 0) == (0, (0, 0, 0, 0))  # clipped at zero


def test_a_flight_already_departed_at_t0_has_its_observed_delay() -> None:
    assert modelled_delay(act("a", 1000, 1300, fixed=True), 360) == (360, (0, 0, 0, 0))


def test_attach_modelled_pairs_the_two_runs() -> None:
    base = {"activities": [act("e1", 100, 160), act("e2", 100, 100, fixed=True), act("m1", 100, 100)]}
    outage = {"activities": [act("e1", 100, 400, parts=(0, 0, 200, 100)), act("e2", 100, 100, fixed=True), act("m1", 100, 130)]}
    flights = [flight("e1", 60), flight("e2", 0), flight("m1", None), flight("c1", None, cancelled=True)]
    out = attach_modelled(flights, base, outage)
    assert out[0].modelled is not None and (out[0].modelled.base_s, out[0].modelled.outage_s) == (60, 300)
    assert out[0].modelled.outage_parts == (0, 0, 200, 100)
    assert out[1].modelled is not None and (out[1].modelled.base_s, out[1].modelled.outage_s) == (0, 0)
    assert out[2].modelled is None and out[3].modelled is None  # missing and cancelled flights take no modelled delay


def test_attach_modelled_refuses_runs_that_differ() -> None:
    a = {"activities": [act("e1", 100, 160)]}
    with pytest.raises(MetricsError, match="differ in activities"):
        attach_modelled([flight("e1", 60)], a, {"activities": [act("e1", 100, 160), act("e9", 100, 100)]})
    with pytest.raises(MetricsError, match="not in the runs"):
        attach_modelled([flight("zz", 60)], a, a)


def test_unknown_positions_in_a_stored_result() -> None:
    result = {"activities": [act("a", 1, 1, status="after_removed"), act("b", 1, 1, status="broken"), act("c", 1, 1, status="from_fixed"),
                             act("d", 1, 1, status="no_unit")]}  # fmt: skip
    assert unknown_in_result(result) == {"a", "b"}


# --- the observed panel and the modelled panel --------------------------------------------------------------

def arrival_row(day: str, dest: str, tz: str, arr_utc: str | None, *, cancelled: str = "0.00", **cause: object) -> dict[str, object]:
    base: dict[str, object] = {
        "FlightDate": day, "Dest": dest, "dest_tz": tz, "Cancelled": cancelled,
        "actual_arr_utc": pd.NaT if arr_utc is None else pd.Timestamp(arr_utc, tz="UTC"),
        "CarrierDelay": None, "WeatherDelay": None, "NASDelay": None, "SecurityDelay": None, "LateAircraftDelay": None,
    }  # fmt: skip
    return {**base, **cause}


def test_the_observed_panel_by_hand() -> None:
    inc = pd.DataFrame([
        arrival_row("2023-01-11", "JFK", NY, "2023-01-11T13:10:00", NASDelay="20.00", LateAircraftDelay="10.00"),  # 08:10 local, k = 8
        arrival_row("2023-01-11", "JFK", NY, "2023-01-11T13:50:00", NASDelay="30.00"),  # k = 8, no late-aircraft value
        arrival_row("2023-01-11", "JFK", NY, "2023-01-11T13:55:00", cancelled="1.00", NASDelay="99.00"),  # cancelled: skipped
        arrival_row("2023-01-11", "JFK", NY, None, NASDelay="99.00"),  # no actual arrival: skipped
    ])  # fmt: skip
    c1 = pd.DataFrame([arrival_row("2023-01-18", "JFK", NY, "2023-01-18T13:20:00", NASDelay="10.00")])
    c2 = pd.DataFrame([arrival_row("2023-01-25", "ORD", "America/Chicago", "2023-01-25T13:30:00", WeatherDelay="7.00")])
    cells = {name: causes.arrival_cells(df, INCIDENT) for name, df in {"inc": inc, "C1": c1, "C2": c2}.items()}
    assert cells["inc"][0][("JFK", 8)]["NASDelay"] == (50, 2)  # minutes, flights with a value
    assert cells["inc"][0][("JFK", 8)]["LateAircraftDelay"] == (10, 1)
    hours = {**cells["inc"][1], **cells["C1"][1], **cells["C2"][1]}
    panel = causes.observed_panel(cells["inc"][0], {"C1": cells["C1"][0], "C2": cells["C2"][0]}, hours)
    assert panel["label"] == "observed" and "not causal proof" in panel["title"]
    assert panel["not_attributed"] == ["WeatherDelay", "CarrierDelay", "SecurityDelay"]
    rows = {(r["airport"], r["k"]): r for r in panel["rows"]}
    nas = rows[("JFK", 8)]["causes"]["NASDelay"]
    assert nas == {"incident": 50, "control_mean": 5.0, "control_min": 0, "control_max": 10, "difference": 45.0}  # (10 + 0) / 2
    assert rows[("JFK", 8)]["causes"]["LateAircraftDelay"]["difference"] == 10.0
    assert rows[("JFK", 8)]["hour_utc"] == "2023-01-11T13:00:00Z"
    assert rows[("ORD", 7)]["causes"]["WeatherDelay"] == {"incident": 0, "control_mean": 3.5, "control_min": 0, "control_max": 7, "difference": -3.5}
    assert len(panel["notes"]) == 4 and any("NAS" in n for n in panel["notes"])


def test_an_arrival_after_local_midnight_has_an_index_above_23() -> None:
    df = pd.DataFrame([arrival_row("2023-01-11", "JFK", NY, "2023-01-12T05:30:00", NASDelay="5.00")])
    cells, hours = causes.arrival_cells(df, INCIDENT)
    assert list(cells) == [("JFK", 24)] and hours[("JFK", 24)] == datetime(2023, 1, 12, 5, tzinfo=UTC)


def test_the_modelled_panel_has_its_own_label_and_no_observed_values() -> None:
    cell = Cell(Cohort(1, 0, 1, 0, 0, 1), 600, 100, 400, (0, 10, 0, 90), (0, 10, 200, 190))
    hour = datetime(2023, 1, 11, 12, tzinfo=UTC)
    panel = causes.modelled_panel({("AAA", 7): cell, ("BBB", 6): Cell()}, {("AAA", 7): hour, ("BBB", 6): hour})
    assert panel["label"] == "modelled" and panel["unit"] == "seconds"
    (r,) = panel["rows"]  # a bucket with no modelled component is left out
    assert r["m"] == {"pre_t0_backlog": 0, "rotation_wait": 0, "outage_hold": 200, "capacity_queue": 100}
    assert set(r) == {"airport", "k", "hour_utc", "baseline", "outage", "m"}  # nothing from the observed side


# --- the results document ------------------------------------------------------------------------------------

H12, H13 = datetime(2023, 1, 11, 12, tzinfo=UTC), datetime(2023, 1, 11, 13, tzinfo=UTC)


def small_validation() -> Validation:
    inc = [Flight("a", "AAA", 7, H12, False, False, 600, False, Modelled(0, 300)), Flight("b", "BBB", 8, H13, True, False, None)]
    ctrl = [Flight("c", "AAA", 7, H12, False, False, 120), Flight("d", "BBB", 8, H13, False, False, 60)]
    hour_of = {f.key: f.hour for f in [*inc, *ctrl]}
    return Validation(tabulate(inc, incident=True), {"C1": tabulate(ctrl)}, hour_of, Fr(1), Fr(1))


def test_metrics_json_has_the_six_counts_and_nulls() -> None:
    v = small_validation()
    j = metrics_json(v.airport_hour(("BBB", 8)))
    assert j["counts"]["names"] == ["scheduled", "cancelled", "operated", "diverted", "missing", "eligible"]
    assert j["counts"]["incident"] == [1, 1, 0, 0, 0, 0] and j["counts"]["controls"] == {"C1": [1, 0, 1, 0, 0, 1]}
    per_departure = j["excess_departure_delay_minutes_per_scheduled_departure"]
    assert per_departure["observed"] == 0.0 and per_departure["D"] == -1.0 and per_departure["percentage_error"] is None
    assert metrics_json(v.metrics([]))["excess_departure_delay_minutes_per_scheduled_departure"]["D"] is None  # no flights: undefined


def test_the_hourly_series_includes_the_hours_before_the_window() -> None:
    v = small_validation()
    block = variant_block(v, start=H13, end=datetime(2023, 1, 11, 14, tzinfo=UTC), t0=H13, theta_raw=Fr(1), theta_norm=Fr(1),
                          reporting_rule="top_1_by_incident_day_scheduled_departures")  # fmt: skip
    hours = block["network"]["hours"]
    assert [(h["hour_utc"], h["in_window"]) for h in hours] == [("2023-01-11T12:00:00Z", False), ("2023-01-11T13:00:00Z", True)]
    assert block["network"]["summary"]["totals"]["counts"]["incident"] == [1, 1, 0, 0, 0, 0]  # the window holds only H13
    assert len(block["airport_hours"]) == 2 and [a["airport"] for a in block["airports_over_window"]] == ["BBB"]


def test_reporting_airports_are_the_busiest_on_the_incident_day() -> None:
    v = small_validation()
    assert reporting_airports(v, "top_1_by_incident_day_scheduled_departures") == ["AAA"]  # a tie goes to the earlier code
    assert reporting_airports(v, "top_30_by_incident_day_scheduled_departures") == ["AAA", "BBB"]
    with pytest.raises(ValueError):
        reporting_airports(v, "everything")
