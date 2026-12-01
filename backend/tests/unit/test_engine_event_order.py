"""Event ids, canonical sort key, and event_trace serialization (design 5.2a, task 3.7)."""
from __future__ import annotations

import json
import random
from typing import Any

import pytest

from eventweft.engine import (
    Activity,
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


def run(model: Model, shocks: list[Shock] | None = None) -> RunResult:
    return simulate(model, shocks or [], engine_version="test")


def events(result: RunResult) -> list[list[Any]]:
    return [json.loads(e) for e in result.event_trace]


def kinds(result: RunResult, kind: str) -> list[list[Any]]:
    return [e for e in events(result) if e[3] == kind]


def test_trace_is_serialized_as_compact_json_arrays_in_field_order() -> None:
    m = Model(t0=0, activities=(Activity("a", 0, 5, "R"),), rate_resources=(RateResource("R", 3600),))
    result = run(m, [Shock("g", "R", 0, 2)])
    # Hand-derived: the shock starts at 0 and blocks the request; it ends at 2 and the grant follows;
    # the resource is free again at 3 (spacing 1 s); the activity ends at 2 + 5 = 7.
    assert result.event_trace == (
        '[0,1,["R","g"],"shock_start","g",0]',
        '[0,3,[0,0,"a"],"request","a",0]',
        '[2,0,["R","g"],"shock_end","g",0]',
        '[2,4,["R",0,0,"a"],"grant","R",0]',
        '[3,2,[1,"R"],"resource_release","R",0]',
        '[7,2,[0,"a"],"activity_end","a",0]',
    )


def test_fields_have_the_documented_types() -> None:
    m = Model(t0=0, activities=(Activity("a", 0, 5, "R"),), rate_resources=(RateResource("R", 3600),))
    for time, phase, key, kind, entity, ordinal in events(run(m, [Shock("g", "R", 0, 2)])):
        assert type(time) is int and type(phase) is int and type(ordinal) is int
        assert isinstance(key, list) and isinstance(kind, str) and isinstance(entity, str)


def test_all_five_phases_run_in_order_within_one_instant() -> None:
    m = Model(
        t0=0,
        activities=(
            Activity("a", 0, 10, "R"),
            Activity("c", 0, 10, "R"),
            Activity("b", 10, 10, "R"),
        ),
        rate_resources=(RateResource("R", 360), RateResource("S", 60)),  # R spacing 10 s
    )
    r = run(m, [Shock("s1", "R", 5, 10), Shock("s2", "S", 10, 20)])
    at_10 = [e for e in events(r) if e[0] == 10]
    # R: a granted at 0, free at 10; s1 [5, 10) ends at 10; s2 on S starts at 10; b requested at 10.
    # The grant at 10 goes to c, key (0, 0, "c"), because it has waited since 0.
    assert [(e[1], e[3], e[4]) for e in at_10] == [
        (0, "shock_end", "s1"),
        (1, "shock_start", "s2"),
        (2, "activity_end", "a"),
        (2, "resource_release", "R"),
        (3, "request", "b"),
        (4, "grant", "R"),
    ]
    assert at_10[-1][2] == ["R", 0, 0, "c"]


def test_event_ids_are_unique_and_repeated_events_count_ordinals_from_zero() -> None:
    m = Model(
        t0=0,
        activities=tuple(Activity(f"a{i}", 0, 5, "R") for i in range(3)),
        rate_resources=(RateResource("R", 3600),),
    )
    r = run(m)
    ids = [(e[3], e[4], e[5]) for e in events(r)]
    assert len(set(ids)) == len(ids)
    assert [e[5] for e in kinds(r, "grant")] == [0, 1, 2]
    assert [e[5] for e in kinds(r, "resource_release")] == [0, 1, 2]
    assert {e[5] for e in kinds(r, "request")} == {0}


def test_trace_equals_its_canonical_sort() -> None:
    model, shocks = rich_model()
    r = run(model, shocks)
    ev = events(r)
    assert ev == sorted(ev, key=lambda e: (e[0], e[1], e[2], e[3], e[4], e[5]))


def test_requests_with_equal_ready_and_scheduled_start_are_ordered_by_id() -> None:
    m = Model(
        t0=0,
        activities=(Activity("b", 0, 5, "R"), Activity("a", 0, 5, "R")),
        rate_resources=(RateResource("R", 3600),),
    )
    r = run(m)
    assert [e[4] for e in kinds(r, "request")] == ["a", "b"]
    assert [e[2][3] for e in kinds(r, "grant")] == ["a", "b"]


def test_a_request_is_ordered_by_ready_then_scheduled_start_before_id() -> None:
    m = Model(
        t0=10,
        activities=(
            Activity("a", 5, 5, "R"),  # ready 5 (before T0), key (5, 5, a)
            Activity("b", 2, 5, "R"),  # ready 2, key (2, 2, b): lower
            Activity("c", 10, 5, "R"),  # ready 10, key (10, 10, c)
        ),
        rate_resources=(RateResource("R", 3600),),
    )
    r = run(m)
    # All three enter the queue at T0 = 10 and are ordered by their true keys.
    assert [e[4] for e in kinds(r, "request")] == ["b", "a", "c"]
    assert [e[2] for e in kinds(r, "request")] == [[2, 2, "b"], [5, 5, "a"], [10, 10, "c"]]


def test_shocks_with_the_same_boundary_are_ordered_by_resource_then_shock_id() -> None:
    m = Model(
        t0=0,
        activities=(),
        rate_resources=(RateResource("R1", 60), RateResource("R2", 60)),
    )
    shocks = [
        Shock("s1", "R2", 10, 20),
        Shock("s2", "R1", 10, 20),
        Shock("s0", "R1", 10, 20),
    ]
    r = run(m, shocks)
    assert [(e[2][0], e[2][1]) for e in kinds(r, "shock_start")] == [("R1", "s0"), ("R1", "s2"), ("R2", "s1")]
    assert [(e[2][0], e[2][1]) for e in kinds(r, "shock_end")] == [("R1", "s0"), ("R1", "s2"), ("R2", "s1")]


def test_resources_granting_in_the_same_instant_appear_in_resource_id_order() -> None:
    m = Model(
        t0=0,
        activities=(Activity("x", 0, 5, "R2"), Activity("y", 0, 5, "R10"), Activity("z", 0, 5, "R1")),
        rate_resources=(RateResource("R2", 6), RateResource("R10", 6), RateResource("R1", 6)),
    )
    # Code point order: "R1" < "R10" < "R2".
    assert [e[4] for e in kinds(run(m), "grant")] == ["R1", "R10", "R2"]


def test_ids_differing_in_case_or_digit_width_order_by_code_point() -> None:
    m = Model(
        t0=0,
        activities=tuple(Activity(i, 0, 5, "R") for i in ("a2", "a10", "A2", "a9", "B")),
        rate_resources=(RateResource("R", 3600),),
    )
    r = run(m)
    expected = ["A2", "B", "a10", "a2", "a9"]  # "A" 65 < "B" 66 < "a" 97; "a10" < "a2" < "a9"
    assert [e[4] for e in kinds(r, "request")] == expected
    starts = {a.activity_id: a.sim_start for a in r.activities}
    assert [starts[i] for i in expected] == [0, 1, 2, 3, 4]


def test_completion_precedes_release_inside_phase_two() -> None:
    m = Model(
        t0=0,
        activities=(Activity("a", 0, 1, "R"),),
        rate_resources=(RateResource("R", 3600),),
    )
    # Granted at 0, so the activity ends at 1 and the resource is free at 1: the same instant.
    at_1 = [e for e in events(run(m)) if e[0] == 1]
    assert [(e[1], e[2], e[3]) for e in at_1] == [(2, [0, "a"], "activity_end"), (2, [1, "R"], "resource_release")]


def rich_model() -> tuple[Model, list[Shock]]:
    m = Model(
        t0=5,
        activities=(
            Activity("f1", 0, 30, "R1", "U1"),
            Activity("f2", 20, 30, "R1", "U1"),
            Activity("f3", 20, 30, "R2", "U2"),
            Activity("f4", 20, 30, "R2", "U2", ("overlap",)),
            Activity("f5", 25, 30, "R1"),
            Activity("f6", 25, 30, "R2", "U1"),
            Activity("f7", 3, 30, "R1", "U2"),
        ),
        unit_resources=(UnitResource("U1", 4), UnitResource("U2", 0)),
        rate_resources=(RateResource("R1", 720), RateResource("R2", 900)),
        fixed_outcomes=(FixedOutcome("f1", FixedKind.DEPARTED, 1), FixedOutcome("f7", FixedKind.REMOVED)),
    )
    return m, [Shock("g1", "R1", 10, 40), Shock("g2", "R2", 10, 40), Shock("g3", "R2", 40, 50)]


@pytest.mark.parametrize("seed", range(20))
def test_trace_is_identical_for_every_input_shuffle(seed: int) -> None:
    model, shocks = rich_model()
    rng = random.Random(seed)

    def mix(items: tuple[Any, ...]) -> tuple[Any, ...]:
        out = list(items)
        rng.shuffle(out)
        return tuple(out)

    shuffled = Model(
        t0=model.t0,
        activities=mix(model.activities),
        unit_resources=mix(model.unit_resources),
        rate_resources=mix(model.rate_resources),
        fixed_outcomes=mix(model.fixed_outcomes),
    )
    other_shocks = list(shocks)
    rng.shuffle(other_shocks)
    base = run(model, shocks)
    again = run(shuffled, other_shocks)
    assert again.event_trace == base.event_trace
    assert again.to_json() == base.to_json()
    assert len(base.event_trace) > 20
