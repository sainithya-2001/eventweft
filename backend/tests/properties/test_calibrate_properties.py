"""Calibration property tests (task 10): the arithmetic and the two counting steps, checked against brute force."""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest
from hypothesis import event, given, note
from hypothesis import strategies as st

from eventweft.domains.aviation.calibrate import (
    Diagnostics,
    departure_rate,
    hourly_departures,
    peak_rate,
    percentile,
    round_half_up,
    turnaround_gaps,
    turnaround_minutes,
)

pytestmark = pytest.mark.adapter

observations = st.lists(st.integers(0, 200), min_size=1, max_size=120)
percentiles = st.sampled_from([0, 1, 5, 10, 25, 50, 75, 90, 95, 99, 100])


@given(observations, percentiles)
def test_a_percentile_matches_numpy_linear_and_stays_within_the_data(values: list[int], p: int) -> None:
    exact = percentile(values, p)
    assert min(values) <= exact <= max(values)
    assert float(exact) == pytest.approx(float(np.percentile(values, p, method="linear")), abs=1e-9)


@given(observations, percentiles, percentiles)
def test_percentiles_never_decrease_and_ignore_the_order_of_the_data(values: list[int], p: int, q: int) -> None:
    low, high = sorted((p, q))
    assert percentile(values, low) <= percentile(values, high)
    assert percentile(values, p) == percentile(list(reversed(values)), p) == percentile(sorted(values), p)
    assert percentile(values, 0) == min(values) and percentile(values, 100) == max(values)


@given(observations, percentiles, st.integers(1, 5))
def test_a_departure_rate_is_the_rounded_percentile_floored_and_never_above_the_peak_variant(values: list[int], p: int, floor: int) -> None:
    rate = departure_rate(values, p, floor)
    assert isinstance(rate, int)
    assert rate == max(floor, round_half_up(percentile(values, p)))  # no peak floor
    assert rate <= peak_rate(values, floor) == max(floor, max(values))
    assert rate <= departure_rate(values, min(100, p + 5), floor)  # a higher percentile never gives a lower rate
    if rate < peak_rate(values, floor):
        event("the_peak_variant_is_higher")

@given(st.integers(-10**9, 10**9), st.integers(1, 1000))
def test_round_half_up_is_the_nearest_integer_with_ties_going_up(numerator: int, denominator: int) -> None:
    from fractions import Fraction

    value = Fraction(numerator, denominator)
    rounded = round_half_up(value)
    assert abs(rounded - value) <= Fraction(1, 2)
    if abs(rounded - value) == Fraction(1, 2):
        assert rounded > value  # a tie goes up


@given(st.lists(st.integers(0, 40_000), min_size=1, max_size=50), st.integers(0, 40), st.integers(41, 120))
def test_turnaround_is_clamped_and_the_bound_is_reported_honestly(gaps: list[int], floor: int, ceiling: int) -> None:
    minutes, bound = turnaround_minutes(gaps, 10, floor, ceiling)
    raw = round_half_up(percentile(gaps, 10) / 60)
    assert floor <= minutes <= ceiling
    assert (bound == "floor") == (raw < floor) and (bound == "ceiling") == (raw > ceiling)
    assert minutes == (raw if bound is None else (floor if bound == "floor" else ceiling))
    if bound is None:
        event("not_clamped")
    else:
        event(f"clamped_to_{bound}")


# --- hourly departures against brute force ------------------------------------------------------------------------------

AIRPORTS = {"AAA": "America/New_York", "BBB": "America/Chicago", "CCC": "America/Los_Angeles", "DDD": "Pacific/Honolulu"}
DAYS = ["2023-01-03", "2023-01-05", "2023-01-06"]
COLUMNS = ["Origin", "Dest", "origin_tz", "dest_tz", "actual_dep_utc", "actual_arr_utc", "Tail_Number", "Reporting_Airline", "Flight_Number_Reporting_Airline"]


@st.composite
def departures(draw: st.DrawFn) -> dict[str, pd.DataFrame]:
    """Departures spread over a few hours around each airport's local midnight, so hours can be shared between days."""
    frames: dict[str, list[dict[str, Any]]] = {d: [] for d in DAYS}
    for day in DAYS:
        for airport, zone in AIRPORTS.items():
            start = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo(zone)).astimezone(UTC)
            offsets = draw(st.lists(st.integers(-120, 26 * 60), max_size=14))
            for i, minutes in enumerate(offsets):
                frames[day].append(
                    {"Origin": airport, "Dest": "ZZZ", "origin_tz": zone, "dest_tz": "America/New_York",
                     "actual_dep_utc": pd.Timestamp(start + timedelta(minutes=minutes)), "actual_arr_utc": pd.NaT,
                     "Tail_Number": None, "Reporting_Airline": "XX", "Flight_Number_Reporting_Airline": str(i)}  # fmt: skip
                )
            if draw(st.booleans()):  # a cancelled flight: no actual departure
                frames[day].append({"Origin": airport, "Dest": "ZZZ", "origin_tz": zone, "dest_tz": "America/New_York",
                                    "actual_dep_utc": pd.NaT, "actual_arr_utc": pd.NaT, "Tail_Number": None,
                                    "Reporting_Airline": "XX", "Flight_Number_Reporting_Airline": "c"})  # fmt: skip
    return {d: pd.DataFrame(rows, columns=COLUMNS) for d, rows in frames.items()}


@given(departures())
def test_hourly_departures_match_a_brute_force_count_by_utc_hour(frames: dict[str, pd.DataFrame]) -> None:
    diag = Diagnostics()
    got = hourly_departures({d: f.assign(actual_dep_utc=pd.to_datetime(f["actual_dep_utc"], utc=True)) for d, f in frames.items()}, diag)
    expected: dict[str, Counter[datetime]] = {}
    total = 0
    for f in frames.values():
        for airport, moment in zip(f["Origin"], f["actual_dep_utc"], strict=True):
            if pd.isna(moment):
                continue
            hour = pd.Timestamp(moment).to_pydatetime().replace(minute=0, second=0, microsecond=0)
            expected.setdefault(airport, Counter())[hour] += 1  # rows from different days share an hour
            total += 1
    assert got == {a: sorted(c.values()) for a, c in sorted(expected.items())}
    assert diag.departures_counted == total == sum(sum(v) for v in got.values())
    assert all(v > 0 for counts in got.values() for v in counts)  # only active hours are observations
    note(repr(got))
    if any(any(v > 1 for v in c) for c in got.values()):
        event("an_hour_with_several_departures")
    if total:
        event("some_departures")

# --- turnaround pairs against brute force ----------------------------------------------------------------------------

@st.composite
def tail_days(draw: st.DrawFn) -> dict[str, pd.DataFrame]:
    rows: list[dict[str, Any]] = []
    base = datetime(2023, 1, 3, 10, tzinfo=UTC)
    for t in range(draw(st.integers(1, 4))):
        tail = f"T{t}"
        carrier = draw(st.sampled_from(["XX", "YY"]))
        clock = base
        for i in range(draw(st.integers(1, 6))):
            origin = draw(st.sampled_from(["AAA", "BBB", "CCC"]))
            dest = draw(st.sampled_from(["AAA", "BBB", "CCC"]))
            dep = clock + timedelta(minutes=draw(st.integers(-20, 240)))
            flight = timedelta(minutes=draw(st.integers(30, 180)))
            diverted = draw(st.sampled_from([False, False, False, True]))
            rows.append(
                {"Origin": origin, "Dest": dest, "origin_tz": AIRPORTS[origin], "dest_tz": AIRPORTS[dest],
                 "actual_dep_utc": pd.Timestamp(dep), "actual_arr_utc": pd.NaT if diverted else pd.Timestamp(dep + flight),
                 "Tail_Number": tail, "Reporting_Airline": carrier if draw(st.integers(0, 9)) else "ZZ",
                 "Flight_Number_Reporting_Airline": f"{t}{i}"}  # fmt: skip
            )
            clock = dep + flight
    return {"2023-01-03": pd.DataFrame(rows, columns=COLUMNS)}


@given(tail_days())
def test_turnaround_gaps_match_a_brute_force_pairing(frames: dict[str, pd.DataFrame]) -> None:
    diag = Diagnostics()
    got = turnaround_gaps(frames, diag)
    df = frames["2023-01-03"]
    expected: dict[str, list[int]] = {}
    skipped = Counter()
    for _, group in df.groupby("Tail_Number"):
        flown = sorted(group.to_dict("records"), key=lambda r: (r["actual_dep_utc"], r["Flight_Number_Reporting_Airline"], r["Origin"], r["Dest"]))
        for prev, nxt in zip(flown, flown[1:], strict=False):
            if pd.isna(prev["actual_arr_utc"]):
                skipped["no_actual_arrival"] += 1
            elif prev["Dest"] != nxt["Origin"]:
                skipped["airports_differ"] += 1
            elif prev["Reporting_Airline"] != nxt["Reporting_Airline"]:
                skipped["carrier_changed"] += 1
            else:
                gap = int((nxt["actual_dep_utc"] - prev["actual_arr_utc"]).total_seconds())
                if gap < 0:
                    skipped["negative_gap"] += 1
                else:
                    expected.setdefault(nxt["Reporting_Airline"], []).append(gap)
    assert {c: sorted(v) for c, v in got.items()} == {c: sorted(v) for c, v in expected.items()}
    assert dict(diag.pairs_skipped) == dict(skipped) and diag.pairs_used == sum(map(len, expected.values()))
    if expected:
        event("some_pairs_used")
    if skipped:
        event("some_pairs_skipped")
