"""Delay decomposition (design 5.2c, requirement 6.7, task 3.6).

Hand-computed cases come first. A seeded random sweep then checks the identities
and rebuilds the four intervals independently of the engine. Property tests with
Hypothesis belong to task 5. Times are integer seconds.
"""
from __future__ import annotations

import random

import pytest

from eventweft.engine import (
    Activity,
    ActivityResult,
    FixedKind,
    FixedOutcome,
    Model,
    RateResource,
    RunResult,
    Shock,
    UnitResource,
    simulate,
)

pytestmark = pytest.mark.engine

R_FAST = RateResource("R", 3600)  # grant spacing 1 s
R_SLOW = RateResource("R", 6)  # grant spacing 600 s


def run(model: Model, shocks: list[Shock] | None = None) -> RunResult:
    return simulate(model, shocks or [], engine_version="test")


def one(result: RunResult, activity_id: str) -> ActivityResult:
    return next(a for a in result.activities if a.activity_id == activity_id)


def parts(a: ActivityResult) -> tuple[int, int, int, int]:
    return (a.pre_t0_backlog, a.rotation_wait, a.outage_hold, a.capacity_queue)


# --- the four intervals, rebuilt without using the engine's arithmetic ------

def rebuild_intervals(a: ActivityResult, t0: int, windows: list[tuple[int, int]]) -> dict[str, set[int]]:
    s = a.scheduled_start
    w = max(s, t0)
    base = max(a.ready, w)
    in_shock = lambda x: any(lo <= x < hi for lo, hi in windows)  # noqa: E731
    wait = set(range(base, a.sim_start))
    hold = {x for x in wait if in_shock(x)}
    return {
        "pre_t0_backlog": set(range(s, w)),
        "rotation_wait": set(range(w, a.ready)),
        "outage_hold": hold,
        "capacity_queue": wait - hold,
    }


def check_activity(a: ActivityResult, t0: int, windows: list[tuple[int, int]]) -> None:
    w = max(a.scheduled_start, t0)
    base = max(a.ready, w)
    values = parts(a)
    assert all(isinstance(v, int) and v >= 0 for v in values)
    assert a.outage_hold <= a.sim_start - base
    # Identity 1: the four parts sum to the total delay.
    assert sum(values) == a.sim_start - a.scheduled_start
    # Identity 2: the three disruption components sum to the post-T0 delay.
    assert a.rotation_wait + a.outage_hold + a.capacity_queue == a.sim_start - w
    sets = rebuild_intervals(a, t0, windows)
    assert {k: len(v) for k, v in sets.items()} == {
        "pre_t0_backlog": a.pre_t0_backlog,
        "rotation_wait": a.rotation_wait,
        "outage_hold": a.outage_hold,
        "capacity_queue": a.capacity_queue,
    }
    names = list(sets)
    for i, x in enumerate(names):
        for y in names[i + 1 :]:
            assert sets[x].isdisjoint(sets[y]), (x, y)
    assert set().union(*sets.values()) == set(range(a.scheduled_start, a.sim_start))


# --- hand-computed boundary cases --------------------------------------------

def single_model(sched: int, t0: int = 0) -> Model:
    return Model(t0=t0, activities=(Activity("a", sched, 10, "R"),), rate_resources=(R_FAST,))


def test_shock_ends_exactly_at_ready() -> None:
    a = one(run(single_model(600), [Shock("g", "R", 0, 600)]), "a")
    # Ready 600, blocked until 600 exclusive, so the grant is at 600: no hold, no queue.
    assert (a.ready, a.sim_start, parts(a)) == (600, 600, (0, 0, 0, 0))


def test_shock_covering_the_grant_instant_starts_exactly_at_it() -> None:
    m = Model(
        t0=0,
        activities=(Activity("a0", 0, 10, "R"), Activity("a1", 0, 10, "R")),
        rate_resources=(R_SLOW,),
    )
    r = run(m, [Shock("g", "R", 600, 900)])
    a1 = one(r, "a1")
    # a0 granted at 0, so a1 could start at 600. The shock starts at 600 and blocks it until 900.
    # Queue wait [0, 600) = 600 s, outage hold [600, 900) = 300 s.
    assert (a1.sim_start, parts(a1)) == (900, (0, 0, 300, 600))


def test_shock_ends_exactly_at_sim_start() -> None:
    a = one(run(single_model(100), [Shock("g", "R", 100, 400)]), "a")
    # Ready 100 is inside [100, 400): the whole wait [100, 400) is outage hold.
    assert (a.sim_start, parts(a)) == (400, (0, 0, 300, 0))


def test_ready_inside_a_shock() -> None:
    a = one(run(single_model(600), [Shock("g", "R", 0, 1800)]), "a")
    assert parts(a) == (0, 0, 1200, 0)


def test_unit_ready_before_scheduled_start_gives_zero_rotation_wait() -> None:
    m = Model(
        t0=0,
        activities=(Activity("p", 0, 100, "R", "U"), Activity("a", 500, 10, "R", "U")),
        unit_resources=(UnitResource("U", 0),),
        rate_resources=(R_FAST,),
        fixed_outcomes=(FixedOutcome("p", FixedKind.DEPARTED, 0),),
    )
    a = one(run(m), "a")
    # The unit is free at 100, before the schedule at 500, so ready = 500.
    assert (a.unit_ready, a.ready, a.sim_start, parts(a)) == (100, 500, 500, (0, 0, 0, 0))


def test_shock_overlapping_the_rotation_wait_interval() -> None:
    m = Model(
        t0=0,
        activities=(Activity("p", 0, 3000, "R", "U"), Activity("a", 600, 10, "R", "U")),
        unit_resources=(UnitResource("U", 0),),
        rate_resources=(R_FAST,),
        fixed_outcomes=(FixedOutcome("p", FixedKind.DEPARTED, 0),),
    )
    r = run(m, [Shock("g", "R", 1000, 3500)])
    a = one(r, "a")
    # Rotation wait [600, 3000) = 2400 s, even though the shock covers [1000, 3000) of it.
    # Outage hold only starts at ready: [3000, 3500) = 500 s. Total 2900 = 3500 - 600.
    assert (a.ready, a.sim_start, parts(a)) == (3000, 3500, (0, 2400, 500, 0))
    check_activity(a, 0, [(1000, 3500)])


# --- pre-T0 cases ------------------------------------------------------------

def test_scheduled_and_ready_before_t0() -> None:
    a = one(run(single_model(400, t0=1000)), "a")
    assert (a.sim_start, parts(a)) == (1000, (600, 0, 0, 0))


def test_scheduled_before_t0_and_ready_after_t0() -> None:
    m = Model(
        t0=1000,
        activities=(Activity("p", 0, 900, "R", "U"), Activity("a", 400, 10, "R", "U")),
        unit_resources=(UnitResource("U", 300),),
        rate_resources=(R_FAST,),
        fixed_outcomes=(FixedOutcome("p", FixedKind.DEPARTED, 0),),
    )
    a = one(run(m), "a")
    # Unit ready 900 + 300 = 1200. Backlog [400, 1000) = 600, rotation_wait [1000, 1200) = 200.
    assert (a.ready, a.sim_start, parts(a)) == (1200, 1200, (600, 200, 0, 0))


def test_scheduled_at_or_after_t0_has_no_backlog() -> None:
    for sched in (1000, 1500):
        assert one(run(single_model(sched, t0=1000)), "a").pre_t0_backlog == 0


def test_backlog_is_equal_in_both_runs_and_stays_out_of_capacity_queue() -> None:
    m = single_model(400, t0=1000)
    outage = one(run(m, [Shock("g", "R", 1000, 2000)]), "a")
    baseline = one(run(m), "a")
    assert outage.pre_t0_backlog == baseline.pre_t0_backlog == 600
    # The shock holds the activity for [1000, 2000); the backlog never enters the queue.
    assert parts(outage) == (600, 0, 1000, 0)
    assert parts(baseline) == (600, 0, 0, 0)
    assert outage.sim_start - baseline.sim_start == outage.outage_hold


def test_empty_shock_list_gives_zero_outage_hold() -> None:
    m = Model(
        t0=0,
        activities=tuple(Activity(f"a{i}", i * 10, 10, "R") for i in range(6)),
        rate_resources=(R_SLOW,),
    )
    assert all(a.outage_hold == 0 for a in run(m).activities)


# --- seeded random sweep -------------------------------------------------------

def random_case(rng: random.Random) -> tuple[Model, list[Shock]]:
    t0 = rng.randint(0, 40)
    rate = rng.choice([3600, 1800, 900, 720])  # spacing 1, 2, 4, 5 s
    units = [UnitResource(f"u{i}", rng.randint(0, 6)) for i in range(rng.randint(1, 3))]
    activities: list[Activity] = []
    fixed: list[FixedOutcome] = []
    for i in range(rng.randint(1, 9)):
        aid = f"a{i:02d}"
        unit = rng.choice([None, *[u.id for u in units]])
        activities.append(Activity(aid, rng.randint(-20, 70), rng.randint(1, 12), "R", unit))
        roll = rng.random()
        if roll < 0.15:
            fixed.append(FixedOutcome(aid, FixedKind.DEPARTED, rng.randint(-30, t0 - 1)))
        elif roll < 0.25:
            fixed.append(FixedOutcome(aid, FixedKind.REMOVED))
    shocks = []
    for i in range(rng.randint(0, 3)):
        start = rng.randint(-10, 60)
        shocks.append(Shock(f"s{i}", "R", start, start + rng.randint(1, 40)))
    model = Model(
        t0=t0,
        activities=tuple(activities),
        unit_resources=tuple(units),
        rate_resources=(RateResource("R", rate),),
        fixed_outcomes=tuple(fixed),
    )
    return model, shocks


@pytest.mark.parametrize("seed", range(150))
def test_random_models_satisfy_identities_and_intervals(seed: int) -> None:
    model, shocks = random_case(random.Random(seed))
    windows = [(s.start, s.end) for s in shocks]
    outage = run(model, shocks)
    baseline = run(model)
    for a in outage.activities:
        if not a.fixed:
            check_activity(a, model.t0, windows)
            assert a.sim_start >= model.t0
    for a in baseline.activities:
        if not a.fixed:
            check_activity(a, model.t0, [])
            assert a.outage_hold == 0
    backlog = lambda r: {a.activity_id: a.pre_t0_backlog for a in r.activities}  # noqa: E731
    assert backlog(outage) == backlog(baseline)
