"""Engine property tests on generated synthetic models (task 5, design 11, requirements 6.7 to 6.12, 13.1, 13.2).

The generator builds generic models with shared units, simultaneous ready times,
shocks that end or start on grant, request, and release instants, removals in
the middle of a chain, declared chain breaks, departed activities, and pre-T0
backlog. Every test reports which of these cases each example contained through
hypothesis.event, so `--hypothesis-show-statistics` prints how often each occurs.
The last test checks the generator keeps producing every case.

All times are integer seconds. Nothing here sets per-test Hypothesis settings;
the profile in conftest.py decides the number of examples.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from typing import Any

import pytest
from hypothesis import event, given, note
from hypothesis import strategies as st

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

pytestmark = pytest.mark.engine

HOUR = 3600
RATES = [3, 4, 6, 7, 10, 12, 13, 20, 30, 60]  # spacing ceil(3600 / rate) is 1200 s down to 60 s
GAPS = [0, 0, 60, 300, 900]


@dataclass(frozen=True)
class Case:
    model: Model
    shocks: tuple[Shock, ...]


@st.composite
def engine_cases(draw: st.DrawFn) -> Case:
    t0 = draw(st.integers(0, 120)) * 60
    # A small pool of instants makes ties (equal ready times, shock edges on requests) common.
    pool = draw(st.lists(st.integers(-60, 300).map(lambda m: m * 60), min_size=2, max_size=6))
    arbitrary = st.integers(-3600, 18000)
    any_time = st.one_of(st.sampled_from(pool), st.sampled_from(pool), arbitrary)

    rate_ids = [f"R{i}" for i in range(draw(st.integers(1, 3)))]
    rate_resources = tuple(RateResource(r, draw(st.sampled_from(RATES))) for r in rate_ids)
    unit_ids = [f"U{i}" for i in range(draw(st.integers(0, 4)))]
    unit_resources = tuple(UnitResource(u, draw(st.sampled_from(GAPS))) for u in unit_ids)

    activities: list[Activity] = []
    fixed: list[FixedOutcome] = []
    for i in range(draw(st.integers(1, 14))):
        aid = f"{draw(st.sampled_from('Aa'))}{i:02d}"
        unit = draw(st.sampled_from([None, *unit_ids, *unit_ids])) if unit_ids else None
        reasons = draw(st.sampled_from([(), (), (), ("overlap",)])) if unit is not None else ()
        activities.append(
            Activity(
                id=aid,
                scheduled_start=draw(any_time),
                duration=draw(st.integers(1, 120)) * 60,
                rate_resource_id=draw(st.sampled_from(rate_ids)),
                unit_id=unit,
                chain_break_reasons=reasons,
            )
        )
        fate = draw(st.sampled_from(["sim", "sim", "sim", "sim", "removed", "removed", "departed"]))
        if fate == "removed":
            fixed.append(FixedOutcome(aid, FixedKind.REMOVED))
        elif fate == "departed":
            fixed.append(FixedOutcome(aid, FixedKind.DEPARTED, draw(st.integers(-120, -1)) * 60))

    shocks: list[Shock] = []
    for i in range(draw(st.integers(0, 4))):
        start = draw(st.one_of(st.sampled_from(pool), st.integers(t0 - 3600, t0 + 14400)))
        end = draw(
            st.one_of(
                st.integers(1, 120).map(lambda m, s=start: s + m * 60),
                st.sampled_from(pool).map(lambda p, s=start: p if p > s else s + 60),
            )
        )
        shocks.append(Shock(f"S{i}", draw(st.sampled_from(rate_ids)), start, end))

    model = Model(
        t0=t0,
        activities=tuple(activities),
        unit_resources=unit_resources,
        rate_resources=rate_resources,
        fixed_outcomes=tuple(fixed),
    )
    return Case(model, tuple(shocks))


# --- reference helpers, written independently of the engine -------------------------

def merged(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for s, e in sorted(windows):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(a, b) for a, b in out]


def measure(lo: int, hi: int, spans: list[tuple[int, int]]) -> int:
    return sum(max(0, min(hi, e) - max(lo, s)) for s, e in spans)


def spans_of(case: Case) -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = {r.id: [] for r in case.model.rate_resources}
    for s in case.shocks:
        out[s.resource_id].append((s.start, s.end))
    return {k: merged(v) for k, v in out.items()}


def spacing(rate: int) -> int:
    return math.ceil(HOUR / rate)


def unit_chains(model: Model) -> dict[str, list[Activity]]:
    chains: dict[str, list[Activity]] = {}
    for a in model.activities:
        if a.unit_id is not None:
            chains.setdefault(a.unit_id, []).append(a)
    return {u: sorted(c, key=lambda a: (a.scheduled_start, a.id)) for u, c in chains.items()}


def kinds(model: Model) -> dict[str, FixedKind]:
    return {f.activity_id: f.kind for f in model.fixed_outcomes}


def by_id(result: RunResult) -> dict[str, ActivityResult]:
    return {a.activity_id: a for a in result.activities}


def simulated(result: RunResult) -> list[ActivityResult]:
    return [a for a in result.activities if not a.fixed]


def linked_pairs(model: Model, result: RunResult) -> list[tuple[ActivityResult, ActivityResult, int]]:
    """(predecessor, successor, gap) for every intact chain link between two non-removed activities."""
    res = by_id(result)
    gaps = {u.id: u.min_gap for u in model.unit_resources}
    fate = kinds(model)
    out = []
    for unit, chain in unit_chains(model).items():
        for prev, cur in zip(chain, chain[1:], strict=False):
            if fate.get(prev.id) is FixedKind.REMOVED or fate.get(cur.id) is FixedKind.REMOVED or cur.chain_break_reasons:
                continue
            out.append((res[prev.id], res[cur.id], gaps[unit]))
    return out


# --- case classification and coverage ---------------------------------------------

COVERAGE: Counter[str] = Counter()
SAMPLES = [0]


def categories(case: Case, result: RunResult) -> list[str]:
    model = case.model
    fate = kinds(model)
    rates = {r.id: r.rate_per_hour for r in model.rate_resources}
    res = by_id(result)
    sim = simulated(result)
    found = []
    chains = unit_chains(model)
    live = {u: [a for a in c if fate.get(a.id) is not FixedKind.REMOVED] for u, c in chains.items()}
    if any(len(c) >= 2 for c in live.values()):
        found.append("shared_unit")
    ready_by_resource: dict[str, list[int]] = {}
    for a in model.activities:
        r = res.get(a.id)
        if r is not None and not r.fixed:
            ready_by_resource.setdefault(a.rate_resource_id, []).append(r.ready)
    if any(len(v) != len(set(v)) for v in ready_by_resource.values()):
        found.append("simultaneous_ready")
    if any(a.outage_hold > 0 for a in sim):
        found.append("shock_delays_grant")
    for chain in chains.values():
        flags = [fate.get(a.id) is FixedKind.REMOVED for a in chain]
        if any(f and any(not g for g in flags[:i]) and any(not g for g in flags[i + 1 :]) for i, f in enumerate(flags)):
            found.append("removal_mid_chain")
            break
    if any(a.chain_status is ChainStatus.AFTER_REMOVED for a in result.activities):
        found.append("after_removed")
    if any(a.chain_status is ChainStatus.BROKEN for a in result.activities):
        found.append("declared_break")
    if any(a.chain_status is ChainStatus.FROM_SIMULATED for a in result.activities):
        found.append("simulated_link")
    if any(a.fixed for a in result.activities):
        found.append("departed")
    if any(a.pre_t0_backlog > 0 for a in sim):
        found.append("pre_t0_backlog")
    if any(a.rotation_wait > 0 for a in sim):
        found.append("rotation_wait")
    if any(a.capacity_queue > 0 for a in sim):
        found.append("capacity_queue")
    a_by_id = {a.id: a for a in model.activities}
    instants = {a.sim_end for a in result.activities} | {a.ready for a in sim}
    instants |= {a.sim_start + spacing(rates[a_by_id[a.activity_id].rate_resource_id]) for a in sim}
    if any(s.end in instants for s in case.shocks):
        found.append("shock_end_on_event_instant")
    if any(s.start in {a.ready for a in sim} for s in case.shocks):
        found.append("shock_start_on_request")
    if not case.shocks:
        found.append("no_shocks")
    return found


def observe(case: Case, result: RunResult) -> None:
    note(f"model={case.model!r} shocks={case.shocks!r}")
    SAMPLES[0] += 1
    for name in categories(case, result):
        event(name)
        COVERAGE[name] += 1


def run_case(case: Case) -> RunResult:
    result = simulate(case.model, case.shocks, engine_version="prop")
    observe(case, result)
    return result


def shuffled(case: Case, rng: Any) -> Case:
    def mix(items: tuple[Any, ...]) -> tuple[Any, ...]:
        out = list(items)
        rng.shuffle(out)
        return tuple(out)

    m = case.model
    model = Model(
        t0=m.t0,
        activities=mix(m.activities),
        unit_resources=mix(m.unit_resources),
        rate_resources=mix(m.rate_resources),
        fixed_outcomes=mix(m.fixed_outcomes),
    )
    return Case(model, mix(case.shocks))


# --- determinism and ordering -------------------------------------------------------

@given(engine_cases())
def test_identical_inputs_give_identical_results(case: Case) -> None:
    first = run_case(case)
    second = simulate(case.model, case.shocks, engine_version="prop")
    assert first.to_json() == second.to_json()
    assert first.event_trace == second.event_trace


@given(engine_cases(), st.randoms(use_true_random=False))
def test_shuffled_input_gives_byte_identical_results_and_trace(case: Case, rng: Any) -> None:
    base = run_case(case)
    other = shuffled(case, rng)
    again = simulate(other.model, list(other.shocks), engine_version="prop")
    assert again.to_json() == base.to_json()
    assert again.event_trace == base.event_trace


@given(engine_cases())
def test_trace_is_in_canonical_order_with_unique_event_ids(case: Case) -> None:
    import json

    events = [json.loads(e) for e in run_case(case).event_trace]
    assert events == sorted(events)
    ids = [(e[3], e[4], e[5]) for e in events]
    assert len(set(ids)) == len(ids)
    for kind in {e[3] for e in events}:
        for entity in {e[4] for e in events if e[3] == kind}:
            ordinals = [e[5] for e in events if e[3] == kind and e[4] == entity]
            assert ordinals == list(range(len(ordinals)))


# --- delays and components ------------------------------------------------------------

@given(engine_cases())
def test_delay_parts_are_nonnegative_integers_that_tile_the_delay_interval(case: Case) -> None:
    result = run_case(case)
    spans = spans_of(case)
    t0 = case.model.t0
    a_by_id = {a.id: a for a in case.model.activities}
    for a in simulated(result):
        w = max(a.scheduled_start, t0)
        base = max(a.ready, w)
        parts = (a.pre_t0_backlog, a.rotation_wait, a.outage_hold, a.capacity_queue)
        assert all(type(p) is int and p >= 0 for p in parts)
        assert a.sim_start >= base
        assert a.outage_hold <= a.sim_start - base
        # Identity 1: all four parts give the total. Identity 2: the three components give the post-T0 part.
        assert sum(parts) == a.sim_start - a.scheduled_start
        assert a.rotation_wait + a.outage_hold + a.capacity_queue == a.sim_start - w
        # Four consecutive intervals: [s, w), [w, base), [base, sim_start) split into hold and queue.
        assert a.scheduled_start + a.pre_t0_backlog == w
        assert w + a.rotation_wait == base
        spans_r = spans[a_by_id[a.activity_id].rate_resource_id]
        assert a.outage_hold == measure(base, a.sim_start, spans_r)
        assert base + a.outage_hold + a.capacity_queue == a.sim_start


@given(engine_cases())
def test_pre_t0_backlog_depends_only_on_the_schedule_and_is_equal_with_and_without_shocks(case: Case) -> None:
    outage = run_case(case)
    baseline = simulate(case.model, [], engine_version="prop")
    t0 = case.model.t0
    for a in simulated(outage):
        assert a.pre_t0_backlog == max(0, t0 - a.scheduled_start)
        assert a.sim_start >= t0
    assert {a.activity_id: a.pre_t0_backlog for a in outage.activities} == {
        a.activity_id: a.pre_t0_backlog for a in baseline.activities
    }


@given(engine_cases(), st.randoms(use_true_random=False))
def test_an_empty_shock_list_gives_zero_outage_hold_and_zero_m(case: Case, rng: Any) -> None:
    empty = Case(case.model, ())
    outage_run = run_case(empty)
    baseline = simulate(shuffled(empty, rng).model, [], engine_version="prop")
    assert all(a.outage_hold == 0 for a in outage_run.activities)
    m = {a.activity_id: a.sim_start - b.sim_start for a, b in zip(outage_run.activities, baseline.activities, strict=True)}
    assert set(m.values()) <= {0}
    assert not any('"shock_' in e for e in outage_run.event_trace)


@given(engine_cases())
def test_shocks_that_end_by_t0_change_nothing(case: Case) -> None:
    """A window [t0 - L, t0) is over before the first possible grant, so M = 0 for every activity."""
    t0 = case.model.t0
    dead = tuple(Shock(s.id, s.resource_id, t0 - (s.end - s.start), t0) for s in case.shocks)
    with_dead = simulate(case.model, dead, engine_version="prop")
    baseline = run_case(Case(case.model, ()))
    assert with_dead.activities == baseline.activities


# --- removed activities and chains ----------------------------------------------------

@given(engine_cases())
def test_a_removed_activity_never_appears_in_results_or_chains(case: Case) -> None:
    result = run_case(case)
    model = case.model
    fate = kinds(model)
    removed = sorted(a for a, k in fate.items() if k is FixedKind.REMOVED)
    assert list(result.removed_activity_ids) == removed
    assert not set(removed) & {a.activity_id for a in result.activities}
    live = {a.id for a in model.activities} - set(removed)
    assert {a.activity_id for a in result.activities} == live
    import json

    for e in (json.loads(x) for x in result.event_trace):
        assert e[4] not in removed
        assert not (set(removed) & {k for k in e[2] if isinstance(k, str)})
    res = by_id(result)
    gaps = {u.id: u.min_gap for u in model.unit_resources}
    for unit, chain in unit_chains(model).items():
        prev: Activity | None = None
        for a in chain:
            if fate.get(a.id) is FixedKind.REMOVED:
                prev = a
                continue
            r = res[a.id]
            if prev is None:
                # A declared break counts even for the first activity of a unit (engine 0.1.1).
                expected_status = ChainStatus.BROKEN if a.chain_break_reasons else ChainStatus.CHAIN_START
                assert (r.chain_status, r.availability_basis) == (expected_status, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START)
            elif fate.get(prev.id) is FixedKind.REMOVED:
                # The unit is never moved across a removed activity: no wait on it and no inherited position.
                assert (r.chain_status, r.availability_basis) == (ChainStatus.AFTER_REMOVED, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START)
                if not r.fixed:
                    assert r.unit_ready == a.scheduled_start
            elif a.chain_break_reasons:
                assert r.chain_status is ChainStatus.BROKEN and r.chain_break_reasons == a.chain_break_reasons
                if not r.fixed:
                    assert r.unit_ready == a.scheduled_start
            else:
                expected = ChainStatus.FROM_FIXED if fate.get(prev.id) is FixedKind.DEPARTED else ChainStatus.FROM_SIMULATED
                assert r.chain_status is expected and r.availability_basis is AvailabilityBasis.PREDECESSOR_END_PLUS_GAP
                if not r.fixed:
                    assert r.unit_ready == res[prev.id].sim_end + gaps[unit]
            if not r.fixed:
                assert r.ready == max(a.scheduled_start, r.unit_ready)
            prev = a
    for a in model.activities:
        if a.unit_id is None and a.id in live:
            r = res[a.id]
            assert r.chain_status is ChainStatus.NO_UNIT and r.availability_basis is AvailabilityBasis.UNCONSTRAINED
            assert r.ready == a.scheduled_start or r.fixed


# --- capacity and unit gaps ------------------------------------------------------------

@given(engine_cases())
def test_no_rate_resource_exceeds_its_rate_in_any_60_minute_window(case: Case) -> None:
    result = run_case(case)
    model = case.model
    spans = spans_of(case)
    a_by_id = {a.id: a for a in model.activities}
    for rr in model.rate_resources:
        grants = sorted(a.sim_start for a in simulated(result) if a_by_id[a.activity_id].rate_resource_id == rr.id)
        for i, g in enumerate(grants):
            # Half-open window [g, g + 3600): at most `rate` grants fall inside.
            assert bisect_left(grants, g + HOUR) - i <= rr.rate_per_hour
        for earlier, later in zip(grants, grants[1:], strict=False):
            assert later - earlier >= spacing(rr.rate_per_hour)
        for g in grants:
            assert g >= model.t0
            assert not any(s <= g < e for s, e in spans[rr.id]), "granted inside a shock window"


@given(engine_cases())
def test_every_grant_respects_its_units_min_gap(case: Case) -> None:
    result = run_case(case)
    for pred, succ, gap in linked_pairs(case.model, result):
        if succ.fixed:
            continue
        assert succ.sim_start >= pred.sim_end + gap
        assert succ.sim_start >= succ.scheduled_start


@given(engine_cases())
def test_every_grant_goes_to_the_lowest_queue_key_queued_at_that_instant(case: Case) -> None:
    """Replays the trace: a request joins its resource's queue, a grant removes the granted one.

    At each grant, no request still queued at the same rate resource (including one that
    became ready at that same instant) has a lower (ready, scheduled_start, activity_id).
    """
    import json

    result = run_case(case)
    resource_of = {a.id: a.rate_resource_id for a in case.model.activities}
    queues: dict[str, set[tuple[int, int, str]]] = {r.id: set() for r in case.model.rate_resources}
    grants = 0
    for e in (json.loads(x) for x in result.event_trace):
        time, phase, key, kind, entity = e[0], e[1], e[2], e[3], e[4]
        if kind == "request":
            assert phase == 3
            queues[resource_of[entity]].add((key[0], key[1], key[2]))
        elif kind == "grant":
            assert phase == 4
            granted = (key[1], key[2], key[3])
            queue = queues[entity]
            assert granted in queue, f"grant at {time} for a request that was not queued"
            lower = [k for k in queue if k < granted]
            assert lower == [], f"grant at {time} on {entity} skipped lower keys {sorted(lower)}"
            queue.remove(granted)
            grants += 1
    assert grants == len(simulated(result))
    assert all(not q for q in queues.values()), "a request was never granted"


@given(engine_cases())
def test_each_simulated_activity_is_granted_once_after_it_is_ready(case: Case) -> None:
    result = run_case(case)
    durations = {a.id: a.duration for a in case.model.activities}
    assert len({a.activity_id for a in result.activities}) == len(result.activities)
    for a in simulated(result):
        assert a.sim_start >= max(a.ready, case.model.t0)
        assert a.sim_end == a.sim_start + durations[a.activity_id]
    observed = {f.activity_id: f.observed_start for f in case.model.fixed_outcomes if f.kind is FixedKind.DEPARTED}
    for a in result.activities:
        if a.fixed:
            assert a.sim_start == observed[a.activity_id]
            assert (a.pre_t0_backlog, a.rotation_wait, a.outage_hold, a.capacity_queue) == (0, 0, 0, 0)


# --- generator coverage (runs last in this module) ---------------------------------------

REQUIRED = [
    "shared_unit",
    "simultaneous_ready",
    "shock_delays_grant",
    "removal_mid_chain",
    "after_removed",
    "declared_break",
    "simulated_link",
    "departed",
    "pre_t0_backlog",
    "rotation_wait",
    "capacity_queue",
    "shock_end_on_event_instant",
    "shock_start_on_request",
    "no_shocks",
]
MIN_FRACTION = 0.02


def test_zz_generator_keeps_producing_every_case() -> None:
    """Needs the examples drawn by the tests above; skipped when this test runs on its own."""
    total = SAMPLES[0]
    if total < 100:
        pytest.skip(f"only {total} examples observed; run the whole module")
    print("generator coverage (examples with the case / examples):", {k: f"{COVERAGE[k]}/{total}" for k in REQUIRED})
    shortfalls = {
        name: f"{COVERAGE[name]}/{total}" for name in REQUIRED if COVERAGE[name] < max(1, MIN_FRACTION * total)
    }
    assert shortfalls == {}, f"cases too rare in the generator (examples with the case / total): {shortfalls}"
