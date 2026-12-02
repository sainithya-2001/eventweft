"""Run and scenario property tests (task 7.3; requirements 6.1, 7.5 to 7.8, 13.1, 13.2).

Generated models run under generated scenario trees (a root, a child, and a grandchild with
overrides). The database is in-memory SQLite and the artifact store is a temporary directory,
both created per example.
"""
from __future__ import annotations

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from hypothesis import event, given, note
from hypothesis import strategies as st
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eventweft.engine import (
    ENGINE_VERSION,
    Activity,
    FixedKind,
    FixedOutcome,
    Model,
    RateResource,
    UnitResource,
    simulate,
)
from eventweft.runs.execute import execute_run, rerun, verify_reproducible
from eventweft.runs.records import Base, RunRecord, Scenario, record_bytes
from eventweft.runs.scenarios import create_scenario, effective_shocks
from eventweft.runs.serialization import model_from_documents
from eventweft.runs.store import ArtifactStore
from eventweft.validation.modelled_effect import effect_by_bucket, effect_per_activity

pytestmark = pytest.mark.runs

NOW = datetime(2023, 1, 11, 12, 0, tzinfo=UTC)
SHOCK_IDS = ["s0", "s1", "s2", "s3", "s4"]


@dataclass(frozen=True)
class RunCase:
    model: Model
    root_set: tuple[dict[str, Any], ...]
    child_set: tuple[dict[str, Any], ...]
    child_remove: tuple[str, ...]
    grand_set: tuple[dict[str, Any], ...]


@st.composite
def run_cases(draw: st.DrawFn) -> RunCase:
    t0 = draw(st.integers(0, 60)) * 60
    pool = draw(st.lists(st.integers(-30, 200).map(lambda m: m * 60), min_size=2, max_size=5))
    any_time = st.one_of(st.sampled_from(pool), st.sampled_from(pool), st.integers(-1800, 12000))
    rate_ids = [f"R{i}" for i in range(draw(st.integers(1, 3)))]
    unit_ids = [f"U{i}" for i in range(draw(st.integers(0, 3)))]
    activities, fixed = [], []
    for i in range(draw(st.integers(1, 10))):
        aid = f"A{i:02d}"
        unit = draw(st.sampled_from([None, *unit_ids, *unit_ids])) if unit_ids else None
        activities.append(
            Activity(aid, draw(any_time), draw(st.integers(1, 90)) * 60, draw(st.sampled_from(rate_ids)), unit,
                     draw(st.sampled_from([(), (), ("overlap",)])) if unit else ())
        )  # fmt: skip
        fate = draw(st.sampled_from(["sim", "sim", "sim", "removed", "departed"]))
        if fate == "removed":
            fixed.append(FixedOutcome(aid, FixedKind.REMOVED))
        elif fate == "departed":
            fixed.append(FixedOutcome(aid, FixedKind.DEPARTED, draw(st.integers(-90, -1)) * 60))
    model = Model(
        t0=t0,
        activities=tuple(activities),
        unit_resources=tuple(UnitResource(u, draw(st.sampled_from([0, 0, 60, 600]))) for u in unit_ids),
        rate_resources=tuple(RateResource(r, draw(st.sampled_from([3, 6, 12, 30, 60]))) for r in rate_ids),
        fixed_outcomes=tuple(fixed),
    )

    def shocks(ids: list[str]) -> tuple[dict[str, Any], ...]:
        out = []
        for sid in ids:
            start = draw(st.one_of(st.sampled_from(pool), st.integers(t0 - 600, t0 + 7200)))
            end = start + draw(st.integers(1, 90)) * 60
            out.append({"id": sid, "resource_id": draw(st.sampled_from(rate_ids)), "start": start, "end": end})
        return tuple(out)

    root_ids = draw(st.lists(st.sampled_from(SHOCK_IDS), unique=True, max_size=3))
    remove = tuple(sorted(draw(st.lists(st.sampled_from(root_ids), unique=True, max_size=len(root_ids))))) if root_ids else ()
    child_ids = draw(st.lists(st.sampled_from([i for i in SHOCK_IDS if i not in remove]), unique=True, max_size=3))
    grand_ids = draw(st.lists(st.sampled_from(SHOCK_IDS), unique=True, max_size=2))
    return RunCase(model, shocks(root_ids), shocks(child_ids), remove, shocks(grand_ids))


@contextmanager
def environment() -> Iterator[tuple[Session, ArtifactStore]]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with tempfile.TemporaryDirectory() as tmp, Session(engine) as session:
        yield session, ArtifactStore(Path(tmp) / "results")
    engine.dispose()


def expected_shocks(layers: list[tuple[tuple[dict[str, Any], ...], tuple[str, ...]]]) -> dict[str, dict[str, Any]]:
    """The override rules restated: remove first, then set, root to leaf."""
    current: dict[str, dict[str, Any]] = {}
    for sets, removes in layers:
        for gone in removes:
            del current[gone]
        for s in sets:
            current[s["id"]] = s
    return current


def build_tree(session: Session, store: ArtifactStore, case: RunCase, *, run_root: bool = True) -> list[Any]:
    """Create root, child, and grandchild scenarios and run each. Returns the three scenarios."""
    root = create_scenario(session, name="root", shock_overrides={"set": list(case.root_set)}, created_at=NOW)
    if run_root:
        execute_run(session, store, scenario_id=root.id, model=case.model, started_at=NOW)
    session.commit()
    return [root]


def extend_tree(session: Session, store: ArtifactStore, case: RunCase, root: Scenario) -> tuple[Scenario, Scenario]:
    child = create_scenario(
        session, name="child", parent_id=root.id, created_at=NOW,
        shock_overrides={"set": list(case.child_set), "remove": list(case.child_remove)},
    )  # fmt: skip
    execute_run(session, store, scenario_id=child.id, model=case.model, started_at=NOW)
    grand = create_scenario(
        session, name="grand", parent_id=child.id, created_at=NOW, shock_overrides={"set": list(case.grand_set)}
    )
    execute_run(session, store, scenario_id=grand.id, model=case.model, started_at=NOW)
    session.commit()
    return child, grand


def snapshot(session: Session, store: ArtifactStore) -> tuple[dict[str, bytes], dict[str, bytes], dict[str, bytes]]:
    session.expire_all()
    scenarios = {r.id: record_bytes(r) for r in session.scalars(select(Scenario))}
    runs = {r.id: record_bytes(r) for r in session.scalars(select(RunRecord))}
    return scenarios, runs, store.all_files()


def observe(case: RunCase) -> None:
    note(repr(case))
    if case.root_set:
        event("root_has_shocks")
    if case.child_remove:
        event("child_removes_shocks")
    if case.child_set:
        event("child_sets_shocks")
    if any(f.kind is FixedKind.REMOVED for f in case.model.fixed_outcomes):
        event("model_has_removed_activity")


@given(run_cases())
def test_a_child_scenario_leaves_parent_records_byte_identical(case: RunCase) -> None:
    observe(case)
    with environment() as (session, store):
        (root,) = build_tree(session, store, case)
        before = snapshot(session, store)
        child, grand = extend_tree(session, store, case, root)
        after = snapshot(session, store)
        for old, new in zip(before, after, strict=True):
            assert {k: new[k] for k in old} == old  # every earlier row and file is byte-identical
        assert len(after[0]) == 3 and len(after[1]) == 3
        # The children's effective shocks follow the override rules, and the root's are untouched.
        layers: list[tuple[tuple[dict[str, Any], ...], tuple[str, ...]]] = [(case.root_set, ())]
        assert {s.id for s in effective_shocks(session, root.id)} == set(expected_shocks(layers))
        layers.append((case.child_set, case.child_remove))
        assert {s.id for s in effective_shocks(session, child.id)} == set(expected_shocks(layers))
        layers.append((case.grand_set, ()))
        got = {s.id: (s.resource_id, s.start, s.end) for s in effective_shocks(session, grand.id)}
        assert got == {k: (v["resource_id"], v["start"], v["end"]) for k, v in expected_shocks(layers).items()}


@given(run_cases())
def test_rerunning_from_a_stored_run_record_reproduces_identical_results(case: RunCase) -> None:
    observe(case)
    with environment() as (session, store):
        (root,) = build_tree(session, store, case)
        extend_tree(session, store, case, root)
        bind = session.get_bind()
        for record_id in [r.id for r in session.scalars(select(RunRecord))]:
            with Session(bind) as fresh:  # a new session and a new store object: only the stored data is shared
                record = fresh.get(RunRecord, record_id)
                assert record is not None
                other_store = ArtifactStore(store.root)
                first = verify_reproducible(other_store, record)
                second = rerun(other_store, record)
                assert first.to_json() == second.to_json() == other_store.read(record.results_path).decode()


@given(run_cases(), st.sampled_from(["0.1.0", "0.1.1", ENGINE_VERSION]))
def test_every_run_record_holds_the_engine_version_and_the_full_parameter_set(case: RunCase, version: str) -> None:
    observe(case)
    with environment() as (session, store):
        root = create_scenario(session, name="root", shock_overrides={"set": list(case.root_set)}, created_at=NOW)
        record = execute_run(
            session, store, scenario_id=root.id, model=case.model, engine_version=version, started_at=NOW
        )
        session.commit()
        row = session.get(RunRecord, record.id)
        assert row is not None
        assert row.engine_version == version and row.seed is None and row.started_at == NOW
        params = row.parameters
        assert set(params) == {"state_step", "rate_resources", "unit_resources", "shocks", "model_parameter_ids"}
        assert [r["id"] for r in params["rate_resources"]] == [r.id for r in case.model.rate_resources]
        assert [u["id"] for u in params["unit_resources"]] == [u.id for u in case.model.unit_resources]
        assert len(params["shocks"]) == len(case.root_set)
        # The stored documents rebuild exactly the model and shocks that were run.
        import json

        model, shocks = model_from_documents(json.loads(store.read(row.initial_conditions_path)), params)
        assert model == case.model
        assert shocks == effective_shocks(session, root.id)
        stored = json.loads(store.read(row.results_path))
        assert stored["engine_version"] == version
        assert simulate(model, shocks, engine_version=version).to_json() == store.read(row.results_path).decode()


@given(run_cases())
def test_m_is_zero_when_both_scenarios_have_the_same_shock_configuration(case: RunCase) -> None:
    """Requirement 13.2: the same shocks in both runs give M = 0 for every activity and every bucket."""
    observe(case)
    with environment() as (session, store):
        a = create_scenario(session, name="a", shock_overrides={"set": list(case.root_set)}, created_at=NOW)
        # b reaches the same effective shocks through a different path: root without shocks, then a child that sets them.
        empty = create_scenario(session, name="empty", created_at=NOW)
        b = create_scenario(
            session, name="b", parent_id=empty.id, shock_overrides={"set": list(case.root_set)}, created_at=NOW
        )
        ra = execute_run(session, store, scenario_id=a.id, model=case.model, started_at=NOW)
        rb = execute_run(session, store, scenario_id=b.id, model=case.model, started_at=NOW)
        out, base = rerun(store, ra), rerun(store, rb)
        effect = effect_per_activity(out, base)
        assert set(effect.values()) <= {0}
        rate_of = {x.id: x.rate_resource_id for x in case.model.activities}
        buckets = effect_by_bucket(effect, {i: rate_of[i] for i in effect})
        assert set(buckets.values()) <= {0}


@given(run_cases(), st.randoms(use_true_random=False))
def test_bucket_sums_add_up_to_the_total_effect(case: RunCase, rng: Any) -> None:
    observe(case)
    shocks = [s for s in effective_shocks_from(case.root_set)]
    outage = simulate(case.model, shocks, engine_version="prop")
    baseline = simulate(case.model, [], engine_version="prop")
    effect = effect_per_activity(outage, baseline)
    bucket_of = {i: rng.randint(0, 3) for i in effect}
    totals = effect_by_bucket(effect, bucket_of)
    assert sum(totals.values()) == sum(effect.values())
    assert set(totals) == set(bucket_of.values())
    for bucket, total in totals.items():
        assert total == sum(effect[i] for i in effect if bucket_of[i] == bucket)


def effective_shocks_from(raw: tuple[dict[str, Any], ...]) -> list[Any]:
    from eventweft.runs.serialization import shock_from_json

    return [shock_from_json(s) for s in raw]
