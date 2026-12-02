"""Calibration of the departure-rate proxy and the minimum turnaround (task 10; requirements 7.2, 7.7, 7.9).

The arithmetic and the synthetic scenarios below were worked out by hand. Times are UTC. Eastern is UTC-5, Central
UTC-6 and Pacific UTC-8 in January.
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
from datetime import UTC
from fractions import Fraction
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import yaml

from eventweft.config import CONFIG_PATH, ReplayConfig, load_config, load_raw
from eventweft.domains.aviation import calibrate as cal
from eventweft.domains.aviation.calibrate import (
    CalibrationError,
    calibrate,
    coverage_gaps,
    departure_rate,
    in_sample_check,
    peak_rate,
    percentile,
    percentile_rate,
    round_half_up,
    schedule_vs_rate,
    summarize,
    turnaround_minutes,
    write_calibrated_block,
)
from eventweft.ingest.bts import BTS_COLUMNS, ingest

pytestmark = pytest.mark.adapter

NY, CHI, LA = "America/New_York", "America/Chicago", "America/Los_Angeles"
ZONES = {"AAA": NY, "BBB": CHI, "CCC": LA, "DDD": NY, "EEE": NY, "FFF": NY, "ZZZ": NY, "YYY": NY, "NEW": NY}
COLUMNS = ["Origin", "Dest", "origin_tz", "dest_tz", "actual_dep_utc", "actual_arr_utc", "sched_dep_utc", "Tail_Number",
           "Reporting_Airline", "Flight_Number_Reporting_Airline"]  # fmt: skip


def z(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz=UTC)


# --- the arithmetic ----------------------------------------------------------------------------------------

def test_percentile_is_linear_interpolation_between_closest_ranks() -> None:
    assert percentile([1, 2, 3, 4], 50) == Fraction(5, 2)
    assert percentile([1, 2, 3, 4], 0) == 1 and percentile([1, 2, 3, 4], 100) == 4
    assert percentile([4, 1, 3, 2], 25) == Fraction(7, 4)  # position 0.75: 1 + 0.75 * (2 - 1)
    assert percentile([7], 95) == 7
    assert percentile(list(range(1, 101)), 95) == Fraction(9505, 100)  # position 94.05 between 95 and 96
    assert percentile([10, 20], 97.5) == Fraction(79, 4)  # position 0.975: 10 + 0.975 * 10


def test_percentile_rejects_bad_input() -> None:
    with pytest.raises(CalibrationError):
        percentile([], 50)
    with pytest.raises(CalibrationError):
        percentile([1, 2], 101)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(Fraction(5, 2), 3), (Fraction(12, 5), 2), (Fraction(13, 5), 3), (Fraction(0), 0), (Fraction(1, 2), 1), (Fraction(499, 1000), 0)],
)
def test_rounding_is_half_up(value: Fraction, expected: int) -> None:
    assert round_half_up(value) == expected


def test_departure_rate_is_the_rounded_percentile_floored_with_no_peak_floor() -> None:
    active = [1] * 10 + [10]  # ten quiet hours and one hour of 10 departures
    # p95: position 9.5 between 1 and 10 is 5.5, which rounds half up to 6. The peak hour (10) does not lift it.
    assert percentile_rate(active, 95) == 6 and departure_rate(active, 95, 1) == 6
    # p90: position 9 is 1. p99: position 9.9 is 1 + 0.9 * 9 = 9.1, which rounds to 9.
    assert departure_rate(active, 90, 1) == 1 and departure_rate(active, 99, 1) == 9
    assert peak_rate(active, 1) == 10  # the peak variant is the largest hourly count


def test_the_floor_applies_only_below_it() -> None:
    assert departure_rate([1], 95, 3) == 3 and peak_rate([1], 3) == 3  # the floor is above the data
    assert departure_rate([4], 95, 3) == 4 and peak_rate([4], 3) == 4


def test_the_peak_variant_is_never_below_a_percentile_rate() -> None:
    for counts in ([3], [1, 1, 2, 3], [5] * 12, [1, 2, 3, 4, 5, 6, 7, 8, 9, 100], [1] * 10 + [10]):
        for p in (50, 90, 95, 99, 100):
            assert departure_rate(counts, p, 1) <= peak_rate(counts, 1) == max(counts)

def test_turnaround_minutes_clamps_and_says_which_bound() -> None:
    # p10 of 5 values: position 0.4 between 600 s and 1200 s is 840 s = 14 min, below the floor of 15.
    assert turnaround_minutes([600, 1200, 1800, 2400, 3000], 10, 15, 90) == (15, "floor")
    assert turnaround_minutes([3000, 3600, 4200], 10, 15, 90) == (52, None)  # position 0.2: 3000 + 0.2 * 600 = 3120 s = 52 min
    assert turnaround_minutes([9000, 9600], 10, 15, 90) == (90, "ceiling")  # 150 min
    assert turnaround_minutes([870], 10, 15, 90) == (15, None)  # 14.5 min rounds half up to 15, which is not below the floor


# --- a hand-computed rate scenario ---------------------------------------------------------------------------

def row(origin: str, dest: str, dep: str | None, arr: str | None = None, tail: str | None = None,
        airline: str = "XX", number: int = 1, sched: str | None = None) -> dict[str, Any]:  # fmt: skip
    return {
        "Origin": origin, "Dest": dest, "origin_tz": ZONES[origin], "dest_tz": ZONES[dest],
        "actual_dep_utc": z(dep) if dep else pd.NaT, "actual_arr_utc": z(arr) if arr else pd.NaT,
        "sched_dep_utc": z(sched) if sched else pd.NaT,
        "Tail_Number": tail, "Reporting_Airline": airline, "Flight_Number_Reporting_Airline": str(number),
    }  # fmt: skip


def write_day(directory: Path, day: str, rows: list[dict[str, Any]]) -> None:
    df = pd.DataFrame(rows, columns=COLUMNS)
    for column in ("actual_dep_utc", "actual_arr_utc", "sched_dep_utc"):
        df[column] = pd.to_datetime(df[column], utc=True)
    df.to_parquet(directory / f"{day}.parquet")


def config_for(days: list[str]) -> ReplayConfig:
    raw = copy.deepcopy(load_raw(CONFIG_PATH))
    raw["days"]["calibration"] = days
    return ReplayConfig.model_validate(raw)


DAY1, DAY2 = "2023-01-03", "2023-01-05"


def rate_scenario(directory: Path) -> None:
    """Counts per UTC hour with at least one departure, by airport:

    AAA  12:00Z Jan 3: 3, 13:00Z: 1, 05:00Z Jan 4: 1 (a flight delayed past midnight), 12:00Z Jan 5: 2, 14:00Z Jan 5: 1.
    BBB  twelve hours of 5 (14:00Z to 19:00Z on both days).
    CCC  07:00Z Jan 3: 1, 08:00Z Jan 3: 1.
    FFF  ten hours of 1 (05:00Z to 14:00Z on Jan 3) and 15:00Z Jan 3: 10.
    EEE has only a cancelled flight. DDD is only a destination.
    """
    day1 = [
        row("AAA", "DDD", "2023-01-03T12:05:00"), row("AAA", "DDD", "2023-01-03T12:20:00", number=2),
        row("AAA", "DDD", "2023-01-03T12:50:00", number=3), row("AAA", "DDD", "2023-01-03T13:10:00", number=4),
        row("AAA", "DDD", "2023-01-04T05:30:00", number=5),
        row("AAA", "DDD", None, number=6), row("EEE", "DDD", None, number=99),  # cancelled: no actual departure
        row("CCC", "DDD", "2023-01-03T07:30:00", number=7), row("CCC", "DDD", "2023-01-03T08:30:00", number=8),
    ]  # fmt: skip
    day1 += [row("FFF", "DDD", f"2023-01-03T15:{m:02d}:00", number=200 + m) for m in range(10)]
    day1 += [row("FFF", "DDD", f"2023-01-03T{h:02d}:30:00", number=300 + h) for h in range(5, 15)]
    day2 = [
        row("AAA", "DDD", "2023-01-05T12:10:00", number=9), row("AAA", "DDD", "2023-01-05T12:40:00", number=10),
        row("AAA", "DDD", "2023-01-05T14:30:00", number=11),
    ]  # fmt: skip
    for day, rows in ((DAY1, day1), (DAY2, day2)):
        for k in range(8, 14):  # BBB: five departures in each of six hours, both days
            for minute in (10, 20, 30, 40, 50):
                rows.append(row("BBB", "DDD", f"{day}T{6 + k:02d}:{minute:02d}:00", number=1000 * k + minute))
        write_day(directory, day, rows)


def test_rates_match_the_hand_computation(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    assert result.days == (DAY1, DAY2) and result.percentiles == (95, 90, 99)
    # AAA active counts sorted [1,1,1,2,3]: p90 position 3.6 (2.6), p95 3.8 (2.8), p99 3.96 (2.96) all round to 3.
    # BBB: twelve hours of 5, so 5. CCC: [1,1], so 1.
    # FFF: ten hours of 1 and one of 10. p90 position 9 is 1. p95 position 9.5 is 5.5, which rounds to 6. p99 position 9.9 is 9.1, so 9.
    assert result.rates["p90"] == {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 1}
    assert result.rates["p95"] == {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 6}
    assert result.rates["p99"] == {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 9}
    peak = {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 10}
    assert result.rates["peak"] == peak == result.peak_hourly_departures  # the fourth variant: the largest hourly count
    assert result.active_hours == {"AAA": 5, "BBB": 12, "CCC": 2, "FFF": 11}
    assert "DDD" not in result.rates["p95"] and "EEE" not in result.rates["p95"]  # no departures, no calibrated rate
    d = result.diagnostics
    assert d.departures_counted == 8 + 60 + 2 + 20 and d.airports_without_departures == ["EEE"]

def test_a_delayed_departure_past_local_midnight_still_counts_in_its_own_utc_hour(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    assert result.active_hours["AAA"] == 5  # includes 05:00Z on Jan 4, from the flight delayed past local midnight


def test_departures_from_different_days_in_the_same_utc_hour_are_added(tmp_path: Path) -> None:
    write_day(tmp_path, DAY1, [row("AAA", "DDD", "2023-01-04T05:10:00", number=1), row("AAA", "DDD", "2023-01-03T12:00:00", number=9)])
    write_day(tmp_path, DAY2, [row("AAA", "DDD", "2023-01-04T05:40:00", number=2), row("AAA", "DDD", "2023-01-04T05:50:00", number=3)])
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    assert result.peak_hourly_departures["AAA"] == 3  # 05:00Z on Jan 4 holds one row from Jan 3 and two from Jan 5


def test_a_cancelled_flight_is_not_a_departure_but_a_diverted_one_is(tmp_path: Path) -> None:
    write_day(tmp_path, DAY1, [
        row("AAA", "DDD", "2023-01-03T12:05:00"),
        row("AAA", "DDD", None, number=2),  # cancelled
        row("AAA", "DDD", "2023-01-03T12:20:00", None, number=3),  # diverted: it departed, it never arrived
    ])  # fmt: skip
    write_day(tmp_path, DAY2, [row("AAA", "DDD", "2023-01-05T09:00:00")])
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    assert result.peak_hourly_departures["AAA"] == 2


def test_airports_with_no_calibration_departures_get_the_floor_rate_as_assumed(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path, incident_origins=["AAA", "ZZZ", "EEE", "ZZZ"])
    assert result.assumed_rate_airports == ("EEE", "ZZZ")  # the cancelled-only airport and the unseen one
    for key in ("p90", "p95", "p99", "peak"):
        assert result.rates[key]["EEE"] == result.rates[key]["ZZZ"] == 1
        assert result.rates[key]["AAA"] == 3  # a calibrated airport is not touched
    block = result.to_calibrated_block()
    assert block["assumed_departure_rate_airports"] == ["EEE", "ZZZ"] and block["classification"] == "inferred"
    assert block["departure_rate_per_hour"]["ZZZ"] == 1
    assert calibrate(config_for([DAY1, DAY2]), tmp_path).assumed_rate_airports == ()  # no incident airports, none assumed
    assert summarize(result)["airports_assumed"] == ["EEE", "ZZZ"] and summarize(result)["airports_calibrated"] == 4


def test_the_selected_percentile_goes_into_the_block_and_the_others_into_the_sensitivity(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    block = calibrate(config_for([DAY1, DAY2]), tmp_path).to_calibrated_block()
    assert block["classification"] == "inferred"
    assert block["departure_rate_per_hour"] == {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 6}
    assert block["departure_rate_per_hour_sensitivity"] == {
        "p90": {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 1},
        "p99": {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 9},
        "peak": {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 10},
    }  # fmt: skip
    assert "peak variant" in block["method"] and set(block["input_sha256"]) == {f"{DAY1}.parquet", f"{DAY2}.parquet"}


def test_the_peak_variant_is_left_out_when_the_config_does_not_declare_it(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    raw = copy.deepcopy(load_raw(CONFIG_PATH))
    raw["days"]["calibration"] = [DAY1, DAY2]
    raw["sensitivity_variants"]["departure_rate_peak"] = False
    raw["calibrated"] = {"classification": "inferred"}  # the committed block has a peak table, which would no longer be declared
    result = calibrate(ReplayConfig.model_validate(raw), tmp_path)
    assert set(result.rates) == {"p90", "p95", "p99"}


def test_the_summary_describes_the_distribution_and_the_peak(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    s = summarize(calibrate(config_for([DAY1, DAY2]), tmp_path))
    assert s["rate_variants"] == ["p90", "p95", "p99", "peak"]
    assert s["rate_distribution"] == {"min": 1, "median": 4, "max": 6} and s["airports_at_the_floor"] == 1
    assert s["rate_bands"] == {"1": 1, "2-5": 2, "6-20": 1, "21+": 0}
    assert s["airports_where_the_peak_exceeds_the_selected_rate"] == 1  # only FFF: 10 against 6
    assert [t["airport"] for t in s["top_airports"]] == ["FFF", "BBB", "AAA", "CCC"]  # by the selected rate, then code
    assert s["top_airports"][0] == {"airport": "FFF", "p90": 1, "p95": 6, "p99": 9, "peak": 10}

# --- a hand-computed turnaround scenario ---------------------------------------------------------------------------

def turnaround_scenario(directory: Path) -> None:
    day1 = [
        # T1, carrier XX: 14:00Z to 16:00Z, then 16:40Z (a 40 min gap, 2400 s), then 18:20Z after an 18:00Z arrival (20 min, 1200 s).
        row("AAA", "BBB", "2023-01-03T14:00:00", "2023-01-03T16:00:00", "T1", "XX", 1),
        row("BBB", "CCC", "2023-01-03T16:40:00", "2023-01-03T18:00:00", "T1", "XX", 2),
        row("CCC", "AAA", "2023-01-03T18:20:00", "2023-01-03T20:00:00", "T1", "XX", 3),
        row("DDD", "AAA", "2023-01-03T21:00:00", "2023-01-03T22:00:00", "T1", "XX", 4),  # leaves DDD, but T1 arrived at AAA: skipped
        # T3, carrier YY: a 5 minute gap, below the floor.
        row("AAA", "BBB", "2023-01-03T10:00:00", "2023-01-03T11:00:00", "T3", "YY", 5),
        row("BBB", "AAA", "2023-01-03T11:05:00", "2023-01-03T12:00:00", "T3", "YY", 6),
        # T4, carrier ZZ: a 180 minute gap, above the ceiling.
        row("AAA", "BBB", "2023-01-03T10:00:00", "2023-01-03T11:00:00", "T4", "ZZ", 7),
        row("BBB", "AAA", "2023-01-03T14:00:00", "2023-01-03T15:00:00", "T4", "ZZ", 8),
        # T5, carrier WW: a diverted flight never arrived, so the next departure has no turnaround.
        row("AAA", "BBB", "2023-01-03T09:00:00", None, "T5", "WW", 9),
        row("BBB", "AAA", "2023-01-03T13:00:00", "2023-01-03T14:00:00", "T5", "WW", 10),
        # T6, carrier XX: overlapping flights give a negative gap, skipped.
        row("AAA", "BBB", "2023-01-03T10:00:00", "2023-01-03T12:00:00", "T6", "XX", 11),
        row("BBB", "CCC", "2023-01-03T11:00:00", "2023-01-03T13:00:00", "T6", "XX", 12),
        # T7: the tail changes carrier, skipped.
        row("AAA", "BBB", "2023-01-03T10:00:00", "2023-01-03T11:00:00", "T7", "XX", 13),
        row("BBB", "AAA", "2023-01-03T12:00:00", "2023-01-03T13:00:00", "T7", "YY", 14),
        # No tail: never a turnaround.
        row("AAA", "BBB", "2023-01-03T10:00:00", "2023-01-03T11:00:00", None, "XX", 15),
    ]  # fmt: skip
    day2 = [
        # T2, carrier XX: a 30 minute gap (1800 s) on the second day.
        row("AAA", "BBB", "2023-01-05T14:00:00", "2023-01-05T15:00:00", "T2", "XX", 16),
        row("BBB", "AAA", "2023-01-05T15:30:00", "2023-01-05T16:30:00", "T2", "XX", 17),
    ]  # fmt: skip
    write_day(directory, DAY1, day1)
    write_day(directory, DAY2, day2)


def test_turnaround_matches_the_hand_computation(tmp_path: Path) -> None:
    turnaround_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    # XX: gaps 2400, 1200, 1800 s (the T6 and T7 pairs are skipped). Sorted 1200, 1800, 2400. p10: position 0.2,
    # 1200 + 0.2 * 600 = 1320 s = 22 min.
    assert result.turnaround_min["XX"] == 22 and result.turnaround_bound["XX"] is None
    # YY: one 300 s gap is 5 min, clamped up to the floor of 15. ZZ: 10800 s is 180 min, clamped down to the ceiling of 90.
    assert (result.turnaround_min["YY"], result.turnaround_bound["YY"], result.turnaround_raw_min["YY"]) == (15, "floor", 5)
    assert (result.turnaround_min["ZZ"], result.turnaround_bound["ZZ"], result.turnaround_raw_min["ZZ"]) == (90, "ceiling", 180)
    assert "WW" not in result.turnaround_min  # its only pair followed a diverted flight
    assert result.turnaround_pairs == {"XX": 3, "YY": 1, "ZZ": 1}
    d = result.diagnostics
    assert d.pairs_used == 5
    assert dict(d.pairs_skipped) == {"airports_differ": 1, "no_actual_arrival": 1, "negative_gap": 1, "carrier_changed": 1}


def test_the_summary_counts_the_clamped_carriers(tmp_path: Path) -> None:
    turnaround_scenario(tmp_path)
    s = summarize(calibrate(config_for([DAY1, DAY2]), tmp_path))
    assert s["turnaround_hit_floor"] == ["YY"] and s["turnaround_hit_ceiling"] == ["ZZ"]
    assert s["turnaround_bound_counts"] == {"floor": 1, "ceiling": 1}


# --- calibration days only ---------------------------------------------------------------------------------------------

def test_only_the_calibration_days_are_read(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    for other in ("2023-01-04", "2023-01-10", "2023-01-11", "2023-01-12", "2023-01-18", "2023-02-01"):
        (tmp_path / f"{other}.parquet").write_bytes(b"not a parquet file")  # opening one of these would raise
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    assert result.rates["p95"] == {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 6}
    assert set(result.input_sha256) == {f"{DAY1}.parquet", f"{DAY2}.parquet"}


def test_the_result_does_not_change_when_other_days_change(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    before = calibrate(config_for([DAY1, DAY2]), tmp_path)
    extreme = [row("AAA", "DDD", f"2023-01-11T{h:02d}:{m:02d}:00", number=h * 100 + m) for h in range(12, 20) for m in range(0, 60, 2)]
    write_day(tmp_path, "2023-01-11", extreme)
    write_day(tmp_path, "2023-01-04", extreme)
    assert calibrate(config_for([DAY1, DAY2]), tmp_path) == before


def test_every_file_read_to_set_a_value_is_a_calibration_day(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    seen: list[str] = []
    real = cal.read_day

    def spy(directory: Path, day: str) -> Any:
        seen.append(day)
        return real(directory, day)

    monkeypatch.setattr(cal, "read_day", spy)
    calibrate(config_for([DAY1, DAY2]), tmp_path)
    assert seen == [DAY1, DAY2]


def test_the_incident_origins_only_add_assumed_airports_they_never_change_a_calibrated_value(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    plain = calibrate(config_for([DAY1, DAY2]), tmp_path)
    with_incident = calibrate(config_for([DAY1, DAY2]), tmp_path, incident_origins=["AAA", "BBB", "CCC", "FFF", "NEW"])
    assert {a: r for a, r in with_incident.rates["p95"].items() if a != "NEW"} == plain.rates["p95"]
    assert with_incident.turnaround_min == plain.turnaround_min and with_incident.assumed_rate_airports == ("NEW",)


def test_a_config_that_names_a_forbidden_day_is_refused() -> None:
    raw = copy.deepcopy(load_raw(CONFIG_PATH))
    raw["days"]["calibration"] = ["2023-01-03", "2023-01-10"]
    with pytest.raises(Exception, match="calibration days"):
        ReplayConfig.model_validate(raw)  # the schema already refuses it; calibrate repeats the check


def test_calibrate_repeats_the_forbidden_day_check(tmp_path: Path) -> None:
    config = load_config(CONFIG_PATH)
    object.__setattr__(config.days, "calibration", [config.days.incident])  # bypass the schema to test the second guard
    with pytest.raises(CalibrationError, match="calibration days"):
        calibrate(config, tmp_path)


# --- coverage and the schedule comparison (no value is set from either) ------------------------------------------------------

def test_coverage_gaps_list_incident_day_airports_and_carriers_without_a_calibrated_value(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path, incident_origins={"AAA", "BBB", "ZZZ"})
    incident = pd.DataFrame(
        [
            {"Origin": "AAA", "Tail_Number": "N1", "Reporting_Airline": "XX"},
            {"Origin": "ZZZ", "Tail_Number": "N2", "Reporting_Airline": "XX"},
            {"Origin": "ZZZ", "Tail_Number": None, "Reporting_Airline": "QQ"},  # no tail: no carrier needed
            {"Origin": "BBB", "Tail_Number": "N3", "Reporting_Airline": "QQ"},
        ]
    )
    gaps = coverage_gaps(result, incident)
    assert gaps["airports_with_an_assumed_rate"] == {"ZZZ": 2} and gaps["flights_at_airports_with_an_assumed_rate"] == 2
    assert gaps["carriers_without_a_turnaround"] == {"QQ": 1, "XX": 2}  # the rate scenario has no tails, so no turnaround


def test_schedule_vs_rate_counts_airport_hours_scheduled_above_the_rate(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path, incident_origins={"AAA", "BBB", "ZZZ"})
    sched = (
        [row("AAA", "DDD", None, sched=f"2023-01-11T12:{m:02d}:00", number=m) for m in (0, 15, 30, 45)]  # 4 > rate 3
        + [row("BBB", "DDD", None, sched=f"2023-01-11T14:{m:02d}:00", number=m) for m in (0, 10, 20, 30, 40)]  # 5 = rate 5
        + [row("ZZZ", "DDD", None, sched=f"2023-01-11T15:{m:02d}:00", number=m) for m in (0, 30)]  # 2 > assumed rate 1
        + [row("ZZZ", "DDD", None, sched="2023-01-11T16:00:00", number=99)]  # 1 = rate 1
    )  # fmt: skip
    out = schedule_vs_rate(result, pd.DataFrame(sched))
    assert out["airport_hours"] == 4 and out["airport_hours_above_rate"] == 2
    assert out["flights"] == 12 and out["flights_in_airport_hours_above_rate"] == 6
    assert out["airports_with_an_hour_above_rate"] == 2
    assert out["worst_airports"] == [{"airport": "AAA", "flights_in_hours_above_rate": 4}, {"airport": "ZZZ", "flights_in_hours_above_rate": 2}]


# --- the in-sample check ----------------------------------------------------------------------------------------------------

def raw_csv(path: Path, flights: list[dict[str, str]]) -> Path:
    base = {c: "" for c in BTS_COLUMNS} | {"FlightDate": "2023-01-09", "Reporting_Airline": "AA", "Cancelled": "0", "Diverted": "0"}
    lines = [",".join(BTS_COLUMNS)] + [",".join({**base, **f}[c] for c in BTS_COLUMNS) for f in flights]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def in_sample_day(tmp_path: Path) -> Path:
    """Three flights scheduled together at ORD (09:00 CST) that leave at 09:00, 09:05 and 09:10, and one JFK flight at 08:00.

    ORD's peak hour is 3, so its rate is 3 and the grants are 1200 s apart. No tails, so no turnaround.
    """
    def f(number: str, origin: str, dest: str, crs: str, dep: str, delay: str) -> dict[str, str]:
        return {"Flight_Number_Reporting_Airline": number, "Origin": origin, "Dest": dest, "CRSDepTime": crs, "DepTime": dep,
                "DepDelayMinutes": delay, "CRSArrTime": "1200", "ArrTime": "1200", "ArrDelayMinutes": "0", "CRSElapsedTime": "120"}  # fmt: skip

    raw = raw_csv(tmp_path / "raw.csv", [
        f("1", "ORD", "JFK", "0900", "0900", "0"), f("2", "ORD", "JFK", "0900", "0905", "5"),
        f("3", "ORD", "JFK", "0900", "0910", "10"), f("4", "JFK", "ORD", "0800", "0800", "0"),
    ])  # fmt: skip
    out = tmp_path / "normalized"
    ingest([raw], ["2023-01-09"], out)
    return out


def test_the_in_sample_check_matches_a_hand_computation(tmp_path: Path) -> None:
    normalized = in_sample_day(tmp_path)
    config = config_for(["2023-01-09"])
    result = calibrate(config, normalized)
    assert result.rates["p95"] == {"JFK": 1, "ORD": 3}  # ORD: three departures in the 15:00Z hour
    check = in_sample_check(config, result, normalized, "2023-01-09")
    # T0 is the earliest scheduled departure, 08:00 EST = 13:00Z. ORD flights are ready at 15:00Z with spacing
    # ceil(3600 / 3) = 1200 s: they start at 15:00, 15:20, and 15:40, so they wait 0, 20, and 40 minutes.
    assert check["t0_utc"] == "2023-01-09T13:00:00+00:00" and check["flights_compared"] == 4
    assert check["observed_total_departure_delay_min"] == 15.0  # 0 + 5 + 10 + 0
    assert check["simulated_total_departure_delay_min"] == 60.0  # 0 + 20 + 40 + 0
    assert check["simulated_over_observed"] == 4.0
    assert check["mean_delay_min_per_flight"] == {"observed": 3.75, "simulated": 15.0}
    assert check["flights_with_capacity_queue"] == 2 and check["share_with_capacity_queue_over_0"] == 0.5
    assert check["capacity_queue_total_min"] == 60.0 and check["rotation_wait_total_min"] == 0.0
    assert check["share_of_flights_delayed_over_0"] == {"observed": 0.5, "simulated": 0.5}
    assert check["most_queued_airports"] == [{"airport": "ORD", "flights": 2}] and check["airports"] == 2


def test_the_in_sample_check_refuses_a_day_that_is_not_a_calibration_day(tmp_path: Path) -> None:
    normalized = in_sample_day(tmp_path)
    config = config_for(["2023-01-09"])
    result = calibrate(config, normalized)
    for day in ("2023-01-11", "2023-01-04", "2023-01-10"):
        with pytest.raises(CalibrationError, match="not a calibration day"):
            in_sample_check(config, result, normalized, day)


# --- writing the block into the config ------------------------------------------------------------------------------------

def test_writing_replaces_only_the_calibrated_block(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path, incident_origins={"AAA", "ZZZ"})
    config = tmp_path / "config.yaml"
    original = CONFIG_PATH.read_text(encoding="utf-8")
    config.write_text(original, encoding="utf-8")
    write_calibrated_block(result, config, frozen_record=tmp_path / "no_record.json")
    updated = config.read_text(encoding="utf-8")
    before = original.partition("calibrated:")[0]
    assert updated.partition("calibrated:")[0] == before  # everything above the block is byte-identical, comments included
    assert updated.endswith(original[original.index("model_rules:"):])  # and so is everything from model_rules on
    loaded = load_config(config)
    assert loaded.calibrated.classification == "inferred"
    assert loaded.calibrated.departure_rate_per_hour == {"AAA": 3, "BBB": 5, "CCC": 1, "FFF": 6, "ZZZ": 1}
    assert loaded.calibrated.assumed_departure_rate_airports == ["ZZZ"]
    assert set(loaded.calibrated.departure_rate_per_hour_sensitivity) == {"p90", "p99", "peak"}
    assert "written by calibrate.py" in updated
    write_calibrated_block(result, config, frozen_record=tmp_path / "no_record.json")  # writing twice gives the same file
    assert config.read_text(encoding="utf-8") == updated


def test_writing_keeps_the_line_endings(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    config = tmp_path / "config.yaml"
    config.write_bytes(CONFIG_PATH.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))
    write_calibrated_block(result, config, frozen_record=tmp_path / "no_record.json")
    data = config.read_bytes()
    assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")


def test_writing_is_refused_once_the_config_is_frozen(tmp_path: Path) -> None:
    rate_scenario(tmp_path)
    result = calibrate(config_for([DAY1, DAY2]), tmp_path)
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    record = tmp_path / "baseline_2023.json"
    record.write_text("{}", encoding="utf-8")
    with pytest.raises(CalibrationError, match="frozen"):
        write_calibrated_block(result, config, frozen_record=record)
    assert config.read_text(encoding="utf-8") == CONFIG_PATH.read_text(encoding="utf-8")


def test_the_command_line_prints_a_summary_and_writes_only_with_write(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rate_scenario(tmp_path)
    write_day(tmp_path, "2023-01-11", [row("AAA", "DDD", "2023-01-11T13:00:00", tail="N1", sched="2023-01-11T13:00:00"),
                                       row("YYY", "DDD", "2023-01-11T14:00:00", sched="2023-01-11T14:00:00")])  # fmt: skip
    config = tmp_path / "config.yaml"
    raw = copy.deepcopy(load_raw(CONFIG_PATH))
    raw["days"]["calibration"] = [DAY1, DAY2]
    config.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    text = config.read_text(encoding="utf-8")
    args = ["--config", str(config), "--normalized", str(tmp_path), "--check-day", "", "--frozen-record", str(tmp_path / "none.json")]
    assert cal.main(args) == 0
    out = capsys.readouterr().out
    assert "Calibration days: 2023-01-03, 2023-01-05" in out and "coverage_gaps" in out and "schedule_vs_rate" in out
    assert config.read_text(encoding="utf-8") == text  # a summary only
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        cal.main([*args, "--json"])
    summary = json.loads(buffer.getvalue())
    assert summary["airports"] == 5 and summary["airports_assumed"] == ["YYY"]
    assert cal.main([*args, "--write"]) == 0
    assert load_config(config).calibrated.assumed_departure_rate_airports == ["YYY"]


# --- the committed real data -------------------------------------------------------------------------------------------------

REAL = CONFIG_PATH.parents[2] / "data" / "normalized"


@pytest.mark.skipif(not (REAL / "manifest.json").exists(), reason="no normalized data written yet")
def test_real_calibration_reads_only_the_calibration_days_to_set_values(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config(CONFIG_PATH)
    seen: list[str] = []
    real = cal.read_day
    monkeypatch.setattr(cal, "read_day", lambda directory, day: (seen.append(day), real(directory, day))[1])
    result = calibrate(config, REAL)  # no incident airports passed: nothing but the calibration days is opened
    assert seen == ["2023-01-03", "2023-01-05", "2023-01-06", "2023-01-09"]
    rules = config.calibration_rules
    assert result.percentiles == (95, 90, 99) and result.selected == "p95" and result.assumed_rate_airports == ()
    assert result.rates["p95"] and set(result.rates["p90"]) == set(result.rates["p95"]) == set(result.rates["p99"])
    for airport, rate in result.rates["p95"].items():
        low, high, peak = result.rates["p90"][airport], result.rates["p99"][airport], result.rates["peak"][airport]
        assert rules.departure_rate_floor_per_hour <= low <= rate <= high <= peak  # rising percentiles, peak the largest
        assert peak == max(rules.departure_rate_floor_per_hour, result.peak_hourly_departures[airport])
        assert result.active_hours[airport] >= 1
    for carrier, minutes in result.turnaround_min.items():
        assert rules.turnaround_floor_min <= minutes <= rules.turnaround_ceiling_min and result.turnaround_pairs[carrier] > 0
    assert json.dumps(result.to_calibrated_block())  # serializable
