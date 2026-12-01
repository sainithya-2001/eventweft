"""Aviation-flavoured synthetic scenario (task 4.1, requirement 13.4).

Two airports, several aircraft, simultaneous ready times, a ground stop that ends
at the instant an aircraft is released, and one removed flight. Expected values
were computed by hand and approved before they were committed here; they are not
produced by the engine. The names (AAA, BBB, N1 to N8, F01 to F12) are
placeholders. The engine only sees generic activities, units, and rate resources.

Times below are minutes after T0 = 0, converted to seconds with M = 60.

Setup
  Airports: AAA at 6 per hour (spacing 10 min), BBB at 12 per hour (spacing 5 min).
  Ground stop: a shock [0, 30) on both airports.
  Turnaround gaps: N1 20, N8 0, all other aircraft 15.

  Flight  Aircraft  Origin  Scheduled  Duration  Note
  F10     N7        AAA     -20        60        not departed, so pre-T0 backlog
  F01     N1        AAA      10        60        same ready time as F03
  F03     N2        AAA      10        80
  F08     N2        AAA      90        40        removed
  F04     N3        AAA      20        60
  F11     N8        AAA     -90       120        departed at -90, ends at 30
  F05     N4        BBB       5        40        same ready time as F06
  F06     N5        BBB       5        40
  F07     N6        BBB      15        30
  F12     N8        BBB      10        30        follows F11 (gap 0): ready at 30
  F02     N1        BBB     100        50        follows F01
  F09     N2        BBB     130        40        follows the removed F08

Working, S_outage, AAA (keys are (ready, scheduled, id)):
  F10 (-20,-20), F01 (10,10), F03 (10,10), F04 (20,20) queue during the stop. F10 is
  ready before T0, so it enters at 0 and keeps its true key. At 30 the stop ends and
  grants go one per 10 min in key order: F10 30, F01 40, F03 50, F04 60.
  F10: w = max(-20, 0) = 0, backlog 20, wait [0,30) all inside the shock: hold 30.
  F01: wait [10,40) = 30, shock overlap [10,30) = 20, queue 10.
  F03: wait [10,50) = 40, hold 20, queue 20.
  F04: wait [20,60) = 40, hold [20,30) = 10, queue 30.
Working, S_outage, BBB:
  F11 ends at 30 and its gap is 0, so F12 is ready at 30. It is requested before the
  grant phase but has the highest key (30,10,F12): F05 30, F06 35, F07 40, F12 45.
  F01 ends at 40 + 60 = 100; with gap 20, F02 is ready at 120 and BBB is free: 120.
  F09 follows the removed F08. Its aircraft is assumed available at the scheduled
  start 130, not at F03's end 50 + 80 = 130 plus gap 15 = 145. BBB is free: 130.
Working, S_no_outage:
  AAA: F10 0, F01 10, F03 20 (queue 10), F04 30 (queue 10, F03 has the lower key).
  BBB: F05 5, F06 10 (queue 5), F07 15, F12 30 (rotation_wait 20), F02 100
  (F01 ends at 70, unit ready 90, before 100), F09 130.
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from eventweft.engine import (
    Activity,
    ActivityResult,
    AvailabilityBasis,
    ChainStatus,
    FixedKind,
    FixedOutcome,
    Model,
    RateResource,
    RunResult,
    Shock,
    UnitResource,
    simulate,
)

pytestmark = pytest.mark.synthetic

M = 60

# (sim_start, rotation_wait, outage_hold, capacity_queue, pre_t0_backlog) in minutes.
EXPECTED_OUTAGE: dict[str, tuple[int, int, int, int, int]] = {
    "F10": (30, 0, 30, 0, 20),
    "F01": (40, 0, 20, 10, 0),
    "F03": (50, 0, 20, 20, 0),
    "F04": (60, 0, 10, 30, 0),
    "F05": (30, 0, 25, 0, 0),
    "F06": (35, 0, 25, 5, 0),
    "F07": (40, 0, 15, 10, 0),
    "F12": (45, 20, 0, 15, 0),
    "F02": (120, 20, 0, 0, 0),
    "F09": (130, 0, 0, 0, 0),
}
EXPECTED_NO_OUTAGE: dict[str, tuple[int, int, int, int, int]] = {
    "F10": (0, 0, 0, 0, 20),
    "F01": (10, 0, 0, 0, 0),
    "F03": (20, 0, 0, 10, 0),
    "F04": (30, 0, 0, 10, 0),
    "F05": (5, 0, 0, 0, 0),
    "F06": (10, 0, 0, 5, 0),
    "F07": (15, 0, 0, 0, 0),
    "F12": (30, 20, 0, 0, 0),
    "F02": (100, 0, 0, 0, 0),
    "F09": (130, 0, 0, 0, 0),
}
EXPECTED_M = {
    "F10": 30, "F01": 30, "F03": 30, "F04": 30,
    "F05": 25, "F06": 25, "F07": 25, "F12": 15, "F02": 20, "F09": 0,
}  # fmt: skip


def flight(fid: str, unit: str, origin: str, sched: int, dur: int) -> Activity:
    return Activity(fid, sched * M, dur * M, origin, unit)


def scenario() -> tuple[Model, list[Shock]]:
    activities = (
        flight("F10", "N7", "AAA", -20, 60),
        flight("F01", "N1", "AAA", 10, 60),
        flight("F03", "N2", "AAA", 10, 80),
        flight("F08", "N2", "AAA", 90, 40),
        flight("F04", "N3", "AAA", 20, 60),
        flight("F11", "N8", "AAA", -90, 120),
        flight("F05", "N4", "BBB", 5, 40),
        flight("F06", "N5", "BBB", 5, 40),
        flight("F07", "N6", "BBB", 15, 30),
        flight("F12", "N8", "BBB", 10, 30),
        flight("F02", "N1", "BBB", 100, 50),
        flight("F09", "N2", "BBB", 130, 40),
    )
    gaps = {"N1": 20, "N2": 15, "N3": 15, "N4": 15, "N5": 15, "N6": 15, "N7": 15, "N8": 0}
    model = Model(
        t0=0,
        activities=activities,
        unit_resources=tuple(UnitResource(u, g * M) for u, g in gaps.items()),
        rate_resources=(RateResource("AAA", 6), RateResource("BBB", 12)),
        fixed_outcomes=(
            FixedOutcome("F08", FixedKind.REMOVED),
            FixedOutcome("F11", FixedKind.DEPARTED, -90 * M),
        ),
    )
    shocks = [Shock("gAAA", "AAA", 0, 30 * M), Shock("gBBB", "BBB", 0, 30 * M)]
    return model, shocks


def run(model: Model, shocks: list[Shock]) -> RunResult:
    return simulate(model, shocks, engine_version="test")


def by_id(result: RunResult) -> dict[str, ActivityResult]:
    return {a.activity_id: a for a in result.activities}


def as_minutes(a: ActivityResult) -> tuple[int, int, int, int, int]:
    values = (a.sim_start, a.rotation_wait, a.outage_hold, a.capacity_queue, a.pre_t0_backlog)
    assert all(v % M == 0 for v in values)
    return tuple(v // M for v in values)  # type: ignore[return-value]


def simulated(result: RunResult) -> dict[str, ActivityResult]:
    return {k: v for k, v in by_id(result).items() if not v.fixed}


def test_s_outage_matches_hand_computed_values() -> None:
    model, shocks = scenario()
    got = {k: as_minutes(v) for k, v in simulated(run(model, shocks)).items()}
    assert got == EXPECTED_OUTAGE


def test_s_no_outage_matches_hand_computed_values() -> None:
    model, _ = scenario()
    got = {k: as_minutes(v) for k, v in simulated(run(model, [])).items()}
    assert got == EXPECTED_NO_OUTAGE


def test_modelled_effect_m_per_flight_and_in_total() -> None:
    model, shocks = scenario()
    outage = simulated(run(model, shocks))
    baseline = simulated(run(model, []))
    m = {k: (outage[k].sim_start - baseline[k].sim_start) // M for k in outage}
    assert m == EXPECTED_M
    assert sum(m.values()) == 230


def test_pre_t0_backlog_is_identical_in_both_runs() -> None:
    model, shocks = scenario()
    a = {k: v.pre_t0_backlog for k, v in by_id(run(model, shocks)).items()}
    b = {k: v.pre_t0_backlog for k, v in by_id(run(model, [])).items()}
    assert a == b
    assert a["F10"] == 20 * M and sum(a.values()) == 20 * M


@pytest.mark.parametrize("with_shocks", [True, False])
def test_both_delay_identities_hold_for_every_flight(with_shocks: bool) -> None:
    model, shocks = scenario()
    for a in simulated(run(model, shocks if with_shocks else [])).values():
        w = max(a.scheduled_start, 0)
        assert a.pre_t0_backlog + a.rotation_wait + a.outage_hold + a.capacity_queue == a.sim_start - a.scheduled_start
        assert a.rotation_wait + a.outage_hold + a.capacity_queue == a.sim_start - w


def test_removed_flight_is_absent_and_f09_does_not_inherit_position_through_it() -> None:
    model, shocks = scenario()
    outage = run(model, shocks)
    baseline = run(model, [])
    for result in (outage, baseline):
        assert result.removed_activity_ids == ("F08",)
        assert "F08" not in by_id(result)
        f09 = by_id(result)["F09"]
        # Ready at the scheduled start 130, the position_unknown assumption.
        # Inheriting N2's position through F08 would give F03's end plus the gap: 145 in S_outage.
        assert (f09.ready, f09.sim_start, f09.rotation_wait) == (130 * M, 130 * M, 0)
        assert f09.chain_status is ChainStatus.AFTER_REMOVED
        assert f09.availability_basis is AvailabilityBasis.ASSUMED_AT_SCHEDULED_START
    assert by_id(outage)["F03"].sim_end + 15 * M == 145 * M  # the value F09 must not use


def test_chain_status_and_availability_basis() -> None:
    model, shocks = scenario()
    r = by_id(run(model, shocks))
    expected = {
        "F10": ChainStatus.CHAIN_START,
        "F01": ChainStatus.CHAIN_START,
        "F03": ChainStatus.CHAIN_START,
        "F04": ChainStatus.CHAIN_START,
        "F11": ChainStatus.CHAIN_START,
        "F12": ChainStatus.FROM_FIXED,
        "F02": ChainStatus.FROM_SIMULATED,
        "F09": ChainStatus.AFTER_REMOVED,
    }
    assert {k: r[k].chain_status for k in expected} == expected
    assert r["F12"].availability_basis is AvailabilityBasis.PREDECESSOR_END_PLUS_GAP
    assert r["F11"].fixed and (r["F11"].sim_start, r["F11"].sim_end) == (-90 * M, 30 * M)


def test_ground_stop_ends_at_the_instant_f11_is_released() -> None:
    model, shocks = scenario()
    trace = [json.loads(e) for e in run(model, shocks).event_trace]
    at_30 = [e for e in trace if e[0] == 30 * M]
    assert [(e[1], e[3], e[4]) for e in at_30] == [
        (0, "shock_end", "gAAA"),
        (0, "shock_end", "gBBB"),
        (2, "activity_end", "F11"),
        (3, "request", "F12"),
        (4, "grant", "AAA"),
        (4, "grant", "BBB"),
    ]
    grants = {e[4]: e[2][3] for e in at_30 if e[3] == "grant"}
    assert grants == {"AAA": "F10", "BBB": "F05"}  # F12 is queued at 30 but served last


def test_grant_order_follows_the_queue_keys() -> None:
    model, shocks = scenario()
    trace = [json.loads(e) for e in run(model, shocks).event_trace]
    for airport, order in (("AAA", ["F10", "F01", "F03", "F04"]), ("BBB", ["F05", "F06", "F07", "F12", "F02", "F09"])):
        assert [e[2][3] for e in trace if e[3] == "grant" and e[4] == airport] == order


def test_simultaneous_ready_times_are_ordered_by_id() -> None:
    model, shocks = scenario()
    r = by_id(run(model, shocks))
    assert r["F01"].ready == r["F03"].ready and r["F01"].sim_start < r["F03"].sim_start
    assert r["F05"].ready == r["F06"].ready and r["F05"].sim_start < r["F06"].sim_start


# --- one case per same-instant rule (design 5.2a) -----------------------------

R6 = RateResource("R", 6)  # spacing 10 min


def go(activities: tuple[Activity, ...], shocks: list[Shock] | None = None, **kw: Any) -> dict[str, ActivityResult]:
    model = Model(t0=0, activities=activities, rate_resources=(R6,), **kw)
    return by_id(run(model, shocks or []))


def test_rule_shock_end_and_request_in_the_same_instant() -> None:
    x = go((Activity("X", 10 * M, 5 * M, "R"),), [Shock("g", "R", 0, 10 * M)])["X"]
    assert (x.sim_start, x.outage_hold, x.capacity_queue, x.rotation_wait) == (10 * M, 0, 0, 0)


def test_rule_shock_start_and_request_in_the_same_instant() -> None:
    x = go((Activity("X", 10 * M, 5 * M, "R"),), [Shock("g", "R", 10 * M, 20 * M)])["X"]
    assert (x.sim_start, x.outage_hold, x.capacity_queue) == (20 * M, 10 * M, 0)


def test_rule_release_with_zero_gap_competes_in_the_same_instant() -> None:
    r = go(
        (
            Activity("P", 0, 10 * M, "R", "U"),
            Activity("S", 0, 10 * M, "R", "U"),
            Activity("Q", 10 * M, 10 * M, "R", "V"),
        ),
        unit_resources=(UnitResource("U", 0), UnitResource("V", 0)),
    )
    assert r["P"].sim_start == 0
    assert (r["S"].sim_start, r["S"].rotation_wait, r["S"].capacity_queue) == (10 * M, 10 * M, 0)
    assert (r["Q"].sim_start, r["Q"].capacity_queue) == (20 * M, 10 * M)


def test_rule_equal_keys_are_broken_by_id() -> None:
    r = go((Activity("F2", 0, 5 * M, "R"), Activity("F1", 0, 5 * M, "R")))
    assert (r["F1"].sim_start, r["F2"].sim_start, r["F2"].capacity_queue) == (0, 10 * M, 10 * M)


def test_rule_two_rate_resources_grant_in_the_same_instant() -> None:
    model = Model(
        t0=0,
        activities=(Activity("X2", 0, 5 * M, "R2"), Activity("Y1", 0, 5 * M, "R1")),
        rate_resources=(RateResource("R2", 6), RateResource("R1", 6)),
    )
    result = run(model, [])
    assert {a.activity_id: a.sim_start for a in result.activities} == {"X2": 0, "Y1": 0}
    assert [json.loads(e)[4] for e in result.event_trace if '"grant"' in e] == ["R1", "R2"]


def test_worked_vector_from_design_5_2a() -> None:
    acts = tuple(Activity(f"a{i}", s * M, 60 * M, "R") for i, s in enumerate((10, 10, 20, 30), start=1))
    shock = [Shock("g", "R", 0, 30 * M)]
    outage = go(acts, shock)
    base = go(acts)
    ids = ("a1", "a2", "a3", "a4")
    assert [outage[i].sim_start // M for i in ids] == [30, 40, 50, 60]
    assert [outage[i].outage_hold // M for i in ids] == [20, 20, 10, 0]
    assert [outage[i].capacity_queue // M for i in ids] == [0, 10, 20, 30]
    assert [base[i].sim_start // M for i in ids] == [10, 20, 30, 40]
    assert [base[i].capacity_queue // M for i in ids] == [0, 10, 10, 10]
    assert all(base[i].outage_hold == 0 for i in ids)
