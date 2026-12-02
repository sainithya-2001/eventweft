"""simulate() behaviour: the design 5.2a worked vector, same-instant rules,
chain statuses (5.2b), and resource states (tasks 3.2 to 3.4).

All expected values are hand-computed in the comments, not produced by the engine.
Times are in seconds. M = 60 seconds.
"""
from __future__ import annotations

import json
import random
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
    ResourceState,
    RunResult,
    Shock,
    UnitResource,
    simulate,
)

pytestmark = pytest.mark.engine
M = 60


def run(model: Model, shocks: list[Shock] | None = None) -> RunResult:
    return simulate(model, shocks or [], engine_version="test")


def by_id(result: RunResult) -> dict[str, ActivityResult]:
    return {a.activity_id: a for a in result.activities}


def starts(result: RunResult) -> dict[str, int]:
    return {a.activity_id: a.sim_start for a in result.activities}


def vector_model() -> Model:
    # One rate resource at 6/h (s = 10 min); four activities on four units' worth of
    # independence (no unit), duration 60 min, scheduled at 10, 10, 20, 30 min.
    return Model(
        t0=0,
        activities=(
            Activity("a1", 10 * M, 60 * M, "R"),
            Activity("a2", 10 * M, 60 * M, "R"),
            Activity("a3", 20 * M, 60 * M, "R"),
            Activity("a4", 30 * M, 60 * M, "R"),
        ),
        rate_resources=(RateResource("R", 6),),
    )


VECTOR_SHOCK = Shock("g", "R", 0, 30 * M)


def test_worked_vector_with_outage() -> None:
    r = by_id(run(vector_model(), [VECTOR_SHOCK]))
    # sim_start 30, 40, 50, 60 min; outage_hold 20, 20, 10, 0; capacity_queue 0, 10, 20, 30.
    assert [r[k].sim_start for k in ("a1", "a2", "a3", "a4")] == [30 * M, 40 * M, 50 * M, 60 * M]
    assert [r[k].outage_hold for k in ("a1", "a2", "a3", "a4")] == [20 * M, 20 * M, 10 * M, 0]
    assert [r[k].capacity_queue for k in ("a1", "a2", "a3", "a4")] == [0, 10 * M, 20 * M, 30 * M]
    assert all(a.rotation_wait == 0 and a.pre_t0_backlog == 0 for a in r.values())


def test_worked_vector_without_outage() -> None:
    r = by_id(run(vector_model()))
    # sim_start 10, 20, 30, 40 min; capacity_queue 0, 10, 10, 10; no outage hold.
    assert [r[k].sim_start for k in ("a1", "a2", "a3", "a4")] == [10 * M, 20 * M, 30 * M, 40 * M]
    assert [r[k].capacity_queue for k in ("a1", "a2", "a3", "a4")] == [0, 10 * M, 10 * M, 10 * M]
    assert all(a.outage_hold == 0 for a in r.values())


def test_a4_is_served_last_because_of_its_key_at_the_shock_end_instant() -> None:
    trace = [json.loads(e) for e in run(vector_model(), [VECTOR_SHOCK]).event_trace]
    at_30 = [e for e in trace if e[0] == 30 * M]
    # shock_end (phase 0), then a4's request (phase 3), then the grant to a1 (phase 4).
    assert [(e[1], e[3], e[4]) for e in at_30] == [
        (0, "shock_end", "g"),
        (3, "request", "a4"),
        (4, "grant", "R"),
    ]
    assert at_30[-1][2] == ["R", 10 * M, 10 * M, "a1"]


def test_spacing_is_ceil_3600_over_rate() -> None:
    # Rate 7/h: ceil(3600 / 7) = 515 s. Three activities ready at 0 start at 0, 515, 1030.
    m = Model(
        t0=0,
        activities=tuple(Activity(f"a{i}", 0, 10, "R") for i in range(3)),
        rate_resources=(RateResource("R", 7),),
    )
    assert starts(run(m)) == {"a0": 0, "a1": 515, "a2": 1030}


# --- same-instant rules ----------------------------------------------------

def single(sched: int, shock: Shock | None) -> ActivityResult:
    m = Model(t0=0, activities=(Activity("a", sched, 10, "R"),), rate_resources=(RateResource("R", 6),))
    return by_id(run(m, [shock] if shock else []))["a"]


def test_shock_ending_at_ready_allows_the_grant_at_that_instant() -> None:
    a = single(10 * M, Shock("g", "R", 0, 10 * M))
    assert a.sim_start == 10 * M and a.outage_hold == 0 and a.capacity_queue == 0


def test_shock_starting_at_ready_blocks_the_grant_at_that_instant() -> None:
    a = single(10 * M, Shock("g", "R", 10 * M, 20 * M))
    # Blocked at 10 min, grant at 20 min: hold 10 min.
    assert a.sim_start == 20 * M and a.outage_hold == 10 * M and a.capacity_queue == 0


def test_overlapping_and_touching_shocks_act_as_their_union() -> None:
    shocks = [Shock("s1", "R", 0, 10 * M), Shock("s2", "R", 10 * M, 20 * M), Shock("s3", "R", 15 * M, 25 * M)]
    a = single(0, None)
    assert a.sim_start == 0
    m = Model(t0=0, activities=(Activity("a", 0, 10, "R"),), rate_resources=(RateResource("R", 6),))
    r = by_id(run(m, shocks))["a"]
    assert r.sim_start == 25 * M and r.outage_hold == 25 * M


def test_release_with_zero_gap_makes_the_successor_compete_in_the_same_instant() -> None:
    m = Model(
        t0=0,
        activities=(
            Activity("a1", 0, 10 * M, "R", "U"),
            Activity("a2", 0, 10 * M, "R", "U"),
            Activity("c", 10 * M, 10 * M, "R", "V"),
        ),
        unit_resources=(UnitResource("U", 0), UnitResource("V", 0)),
        rate_resources=(RateResource("R", 6),),
    )
    r = by_id(run(m))
    # a1 granted at 0, ends at 10 min, a2 ready at 10 min with key (10, 0, a2) beats c (10, 10, c).
    assert (r["a1"].sim_start, r["a2"].sim_start, r["c"].sim_start) == (0, 10 * M, 20 * M)
    assert r["a2"].rotation_wait == 10 * M and r["c"].capacity_queue == 10 * M
    assert r["a2"].chain_status is ChainStatus.FROM_SIMULATED
    assert r["a2"].availability_basis is AvailabilityBasis.PREDECESSOR_END_PLUS_GAP


def test_equal_keys_are_broken_by_id_in_code_point_order() -> None:
    m = Model(
        t0=0,
        activities=(Activity("b", 0, 10, "R"), Activity("B", 0, 10, "R"), Activity("a", 0, 10, "R")),
        rate_resources=(RateResource("R", 6),),
    )
    # Code points: "B" (66) < "a" (97) < "b" (98).
    assert starts(run(m)) == {"B": 0, "a": 600, "b": 1200}


def test_two_resources_granting_at_the_same_instant_appear_in_resource_id_order() -> None:
    m = Model(
        t0=0,
        activities=(Activity("x", 0, 10, "R2"), Activity("y", 0, 10, "R1")),
        rate_resources=(RateResource("R2", 6), RateResource("R1", 6)),
    )
    grants = [json.loads(e) for e in run(m).event_trace if '"grant"' in e]
    assert [g[4] for g in grants] == ["R1", "R2"]
    assert starts(run(m)) == {"x": 0, "y": 0}


def test_at_most_one_grant_per_resource_per_instant() -> None:
    m = Model(
        t0=0,
        activities=tuple(Activity(f"a{i}", 0, 10, "R") for i in range(5)),
        rate_resources=(RateResource("R", 3600),),
    )
    assert sorted(starts(run(m)).values()) == [0, 1, 2, 3, 4]


def test_no_burst_credit_after_a_shock() -> None:
    m = Model(
        t0=0,
        activities=tuple(Activity(f"a{i}", 0, 10, "R") for i in range(3)),
        rate_resources=(RateResource("R", 6),),
    )
    # Shock [0, 25 min): the queue drains at one grant per 10 min from 25 min.
    assert starts(run(m, [Shock("g", "R", 0, 25 * M)])) == {"a0": 25 * M, "a1": 35 * M, "a2": 45 * M}


def test_next_free_inside_a_later_shock_waits_for_the_span_end() -> None:
    m = Model(
        t0=0,
        activities=(Activity("a0", 0, 10, "R"), Activity("a1", 0, 10, "R")),
        rate_resources=(RateResource("R", 6),),
    )
    # a0 at 0, next_free 10 min lies inside [5, 30) min, so a1 starts at 30 min.
    r = by_id(run(m, [Shock("g", "R", 5 * M, 30 * M)]))
    assert (r["a0"].sim_start, r["a1"].sim_start) == (0, 30 * M)
    assert r["a1"].outage_hold == 25 * M - 0 and r["a1"].capacity_queue == 5 * M


# --- pre-T0 and fixed outcomes ---------------------------------------------

def test_pre_t0_backlog_is_separate_from_capacity_queue() -> None:
    m = Model(t0=1000, activities=(Activity("a", 400, 10, "R"),), rate_resources=(RateResource("R", 3600),))
    a = by_id(run(m))["a"]
    assert (a.sim_start, a.pre_t0_backlog, a.rotation_wait, a.outage_hold, a.capacity_queue) == (1000, 600, 0, 0, 0)


def test_span_between_t0_and_ready_is_rotation_wait() -> None:
    m = Model(
        t0=1000,
        activities=(Activity("p", 0, 900, "R", "U"), Activity("a", 400, 10, "R", "U")),
        unit_resources=(UnitResource("U", 300),),
        rate_resources=(RateResource("R", 3600),),
        fixed_outcomes=(FixedOutcome("p", FixedKind.DEPARTED, 0),),
    )
    a = by_id(run(m))["a"]
    # p ends at 900, unit ready at 1200, ready 1200. w = 1000: backlog 600, rotation_wait 200.
    assert (a.ready, a.sim_start) == (1200, 1200)
    assert (a.pre_t0_backlog, a.rotation_wait, a.outage_hold, a.capacity_queue) == (600, 200, 0, 0)
    assert a.chain_status is ChainStatus.FROM_FIXED


def test_departed_activity_keeps_observed_start_and_never_queues() -> None:
    m = Model(
        t0=1000,
        activities=(Activity("d", 0, 500, "R"),),
        rate_resources=(RateResource("R", 6),),
        fixed_outcomes=(FixedOutcome("d", FixedKind.DEPARTED, 70),),
    )
    r = run(m)
    d = by_id(r)["d"]
    assert (d.fixed, d.sim_start, d.sim_end, d.capacity_queue, d.pre_t0_backlog) == (True, 70, 570, 0, 0)
    assert not any('"request"' in e for e in r.event_trace)


def test_a_departed_activity_does_not_use_a_slot() -> None:
    m = Model(
        t0=1000,
        activities=(Activity("d", 0, 500, "R"), Activity("a", 1000, 10, "R")),
        rate_resources=(RateResource("R", 6),),
        fixed_outcomes=(FixedOutcome("d", FixedKind.DEPARTED, 70),),
    )
    assert by_id(run(m))["a"].sim_start == 1000


# --- chain status and removed activities (5.2b) ------------------------------

def chain_model() -> Model:
    return Model(
        t0=0,
        activities=(
            # Unit U: x1 removed, x2 follows it.
            Activity("x1", 0, 1000, "R", "U"),
            Activity("x2", 100, 10, "R", "U"),
            # Unit V: y1 departed, y2, y3.
            Activity("y1", 0, 100, "R", "V"),
            Activity("y2", 0, 100, "R", "V"),
            Activity("y3", 0, 100, "R", "V"),
            # Unit W: z1 starts the chain, z2 declared broken by the adapter.
            Activity("z1", 0, 100, "R", "W"),
            Activity("z2", 1, 100, "R", "W", ("origin_mismatch",)),
            # No unit.
            Activity("n", 5, 10, "R"),
        ),
        unit_resources=(UnitResource("U", 0), UnitResource("V", 50), UnitResource("W", 0)),
        rate_resources=(RateResource("R", 3600),),
        fixed_outcomes=(FixedOutcome("x1", FixedKind.REMOVED), FixedOutcome("y1", FixedKind.DEPARTED, 0)),
    )


def test_chain_status_and_availability_basis() -> None:
    result = run(chain_model())
    r = by_id(result)
    expected = {
        "x2": (ChainStatus.AFTER_REMOVED, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START),
        "y1": (ChainStatus.CHAIN_START, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START),
        "y2": (ChainStatus.FROM_FIXED, AvailabilityBasis.PREDECESSOR_END_PLUS_GAP),
        "y3": (ChainStatus.FROM_SIMULATED, AvailabilityBasis.PREDECESSOR_END_PLUS_GAP),
        "z1": (ChainStatus.CHAIN_START, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START),
        "z2": (ChainStatus.BROKEN, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START),
        "n": (ChainStatus.NO_UNIT, AvailabilityBasis.UNCONSTRAINED),
    }
    assert {k: (r[k].chain_status, r[k].availability_basis) for k in expected} == expected
    assert r["z2"].chain_break_reasons == ("origin_mismatch",)
    assert r["x2"].chain_break_reasons == ()


def test_a_declared_break_gives_broken_even_for_the_first_activity_of_a_unit() -> None:
    def first(reasons: tuple[str, ...]) -> RunResult:
        m = Model(
            t0=0,
            activities=(Activity("a", 100, 50, "R", "U", reasons), Activity("b", 400, 50, "R", "U")),
            unit_resources=(UnitResource("U", 10),),
            rate_resources=(RateResource("R", 3600),),
        )
        return run(m)

    plain, declared = by_id(first(())), by_id(first(("excluded_row",)))
    assert plain["a"].chain_status is ChainStatus.CHAIN_START
    assert declared["a"].chain_status is ChainStatus.BROKEN and declared["a"].chain_break_reasons == ("excluded_row",)
    assert declared["a"].availability_basis is AvailabilityBasis.ASSUMED_AT_SCHEDULED_START
    # Only the label changes: start times and delay components are the same.
    for key in ("a", "b"):
        assert (plain[key].sim_start, plain[key].rotation_wait, plain[key].capacity_queue) == (
            declared[key].sim_start, declared[key].rotation_wait, declared[key].capacity_queue,
        )  # fmt: skip
    assert declared["b"].chain_status is ChainStatus.FROM_SIMULATED


def test_removed_activity_is_absent_and_never_moves_the_unit() -> None:
    result = run(chain_model())
    assert result.removed_activity_ids == ("x1",)
    assert "x1" not in by_id(result)
    assert not any('"x1"' in e for e in result.event_trace)
    # x2 is not delayed by the removed x1 (duration 1000): it starts at its schedule.
    assert by_id(result)["x2"].sim_start == 100
    assert by_id(result)["x2"].rotation_wait == 0


def test_unit_ready_follows_predecessor_end_plus_gap_and_unconstrained_has_no_wait() -> None:
    r = by_id(run(chain_model()))
    # y1 departs at 0 and ends at 100; gap 50 gives y2 ready 150. y2 ends 250; y3 ready 300.
    assert (r["y2"].unit_ready, r["y2"].sim_start, r["y2"].rotation_wait) == (150, 150, 150)
    assert (r["y3"].unit_ready, r["y3"].sim_start, r["y3"].rotation_wait) == (300, 300, 300)
    # z2 is assumed available at its scheduled start although z1 runs until 100.
    assert (r["z2"].sim_start, r["z2"].rotation_wait) == (1, 0)
    assert (r["n"].sim_start, r["n"].rotation_wait) == (5, 0)


# --- resource states (5.2b) --------------------------------------------------

def test_resource_states_queue_lengths_and_recovery_time() -> None:
    result = run(vector_model(), [VECTOR_SHOCK])
    (report,) = result.resources
    at = {s.time: s for s in report.samples}
    # Step 15 min. Shock [0, 30 min). Grants at 30, 40, 50, 60 min. Queue after phase 4:
    # 0 -> 0, 15 min -> 2 (a1, a2 requested at 10), 30 min -> 3 (a4 joins, a1 granted),
    # 45 min -> 2 (a2 granted at 40), 60 min -> 0 (a4 granted).
    assert [(at[t * M].state, at[t * M].queue_length) for t in (0, 15, 30, 45, 60)] == [
        (ResourceState.DISRUPTED, 0),
        (ResourceState.DISRUPTED, 2),
        (ResourceState.RECOVERING, 3),
        (ResourceState.RECOVERING, 2),
        (ResourceState.RESTORED, 0),
    ]
    assert report.recovery_times == (60 * M,)
    assert report.samples[0].time == 0
    assert all(b.time - a.time == 15 * M for a, b in zip(report.samples, report.samples[1:], strict=False))


def test_operational_allows_a_non_empty_queue_before_any_shock_has_ended() -> None:
    # Without a shock: grants at 10, 20, 30, 40 min. Queue after phase 4: 15 min -> 1, 30 min -> 1, 45 min -> 0.
    (report,) = run(vector_model()).resources
    at = {s.time: s for s in report.samples}
    assert {s.state for s in report.samples} == {ResourceState.OPERATIONAL}
    assert [at[t * M].queue_length for t in (0, 15, 30, 45)] == [0, 1, 1, 0]
    assert report.recovery_times == ()


def test_state_is_operational_before_a_later_shock_even_with_a_queue() -> None:
    # Rate 6/h, three activities ready at 0: grants at 0, 10, 20 min. A shock [60, 70) min comes later.
    m = Model(
        t0=0,
        activities=tuple(Activity(f"a{i}", 0, 10, "R") for i in range(3)),
        rate_resources=(RateResource("R", 6),),
    )
    (report,) = run(m, [Shock("g", "R", 60 * M, 70 * M)]).resources
    at = {s.time: s for s in report.samples}
    # At 0 the queue holds 2 after the first grant: operational with a queue, no shock has ended.
    assert (at[0].state, at[0].queue_length) == (ResourceState.OPERATIONAL, 2)
    assert at[60 * M].state == ResourceState.DISRUPTED
    assert at[75 * M].state == ResourceState.RESTORED
    assert report.recovery_times == (75 * M,)

# --- determinism and trace (design 5.2a) -------------------------------------

def shuffled(model: Model, shocks: list[Shock], rng: random.Random) -> tuple[Model, list[Shock]]:
    def mix(items: tuple[Any, ...]) -> tuple[Any, ...]:
        items_l = list(items)
        rng.shuffle(items_l)
        return tuple(items_l)

    m = Model(
        t0=model.t0,
        activities=mix(model.activities),
        unit_resources=mix(model.unit_resources),
        rate_resources=mix(model.rate_resources),
        fixed_outcomes=mix(model.fixed_outcomes),
    )
    s = list(shocks)
    rng.shuffle(s)
    return m, s


@pytest.mark.parametrize("seed", range(5))
def test_input_shuffle_gives_identical_result_and_trace(seed: int) -> None:
    shocks = [Shock("g", "R", 0, 30 * M), Shock("h", "R", 100 * M, 110 * M)]
    base = run(chain_model(), [])
    other_model, other_shocks = shuffled(chain_model(), [], random.Random(seed))
    assert simulate(other_model, other_shocks, engine_version="test").to_json() == base.to_json()
    vm, vs = shuffled(vector_model(), shocks, random.Random(seed))
    assert simulate(vm, vs, engine_version="test").to_json() == run(vector_model(), shocks).to_json()


def test_repeated_runs_are_identical() -> None:
    assert run(vector_model(), [VECTOR_SHOCK]).to_json() == run(vector_model(), [VECTOR_SHOCK]).to_json()


def test_trace_is_canonical_sorted_and_ids_are_unique() -> None:
    result = run(chain_model(), [Shock("g", "R", 0, 3)])
    events = [json.loads(e) for e in result.event_trace]
    assert all(len(e) == 6 for e in events)
    assert events == sorted(events, key=lambda e: (e[0], e[1], e[2], e[3], e[4], e[5]))
    ids = [(e[3], e[4], e[5]) for e in events]
    assert len(set(ids)) == len(ids)
    grants = [e[5] for e in events if e[3] == "grant"]
    assert grants == list(range(len(grants)))  # ordinals count from 0 per (kind, entity)


def test_activity_results_are_sorted_by_id() -> None:
    ids = [a.activity_id for a in run(chain_model()).activities]
    assert ids == sorted(ids)


def test_integer_parts_and_identities() -> None:
    result = run(vector_model(), [VECTOR_SHOCK])
    for a in result.activities:
        parts = (a.pre_t0_backlog, a.rotation_wait, a.outage_hold, a.capacity_queue)
        assert all(isinstance(p, int) and p >= 0 for p in parts)
        assert sum(parts) == a.sim_start - a.scheduled_start
        assert a.sim_end - a.sim_start == 60 * M


def test_empty_model_runs() -> None:
    r = run(Model(t0=0, activities=(), rate_resources=(RateResource("R", 6),)))
    assert r.activities == () and r.event_trace == ()
