"""Immutable scenario, run record, and model parameter storage (task 7.1; requirements 7.5 to 7.8, 6.1).

Uses an in-memory SQLite database (allowed in tests only) and a temporary artifact store.
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.orm import Session

from eventweft.engine import (
    ENGINE_VERSION,
    Activity,
    FixedKind,
    FixedOutcome,
    Model,
    RateResource,
    Shock,
    UnitResource,
    simulate,
)
from eventweft.runs.execute import ReplayError, execute_run, rerun, verify_reproducible
from eventweft.runs.records import (
    Base,
    ImmutableRecordError,
    ModelParameter,
    RunRecord,
    Scenario,
    add_model_parameter,
    record_bytes,
)
from eventweft.runs.scenarios import (
    ScenarioError,
    create_outage_pair,
    create_scenario,
    effective_shocks,
    ground_stop_overrides,
)
from eventweft.runs.serialization import SerializationError, canonical_json, model_from_documents
from eventweft.runs.store import ArtifactStore, StoreError

pytestmark = pytest.mark.runs

NOW = datetime(2023, 1, 11, 12, 0, tzinfo=UTC)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


@pytest.fixture
def store(tmp_path: Path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "results")


def small_model() -> Model:
    return Model(
        t0=1000,
        activities=(
            Activity("a1", 1000, 600, "R1", "U1"),
            Activity("a2", 1100, 600, "R1", "U1"),
            Activity("a3", 900, 300, "R2"),
            Activity("a4", 500, 300, "R2", "U2"),
        ),
        unit_resources=(UnitResource("U1", 120), UnitResource("U2", 0)),
        rate_resources=(RateResource("R1", 12), RateResource("R2", 6)),
        fixed_outcomes=(FixedOutcome("a4", FixedKind.DEPARTED, 400),),
    )


# --- scenarios -------------------------------------------------------------------------

def test_scenario_stores_parent_id_and_canonical_overrides(session: Session) -> None:
    root = create_scenario(session, name="root", created_at=NOW)
    child = create_scenario(
        session, name="child", parent_id=root.id, created_at=NOW,
        shock_overrides={"set": [{"id": "z", "resource_id": "R1", "start": 5, "end": 9}], "remove": []},
    )  # fmt: skip
    session.commit()
    assert root.parent_id is None and child.parent_id == root.id
    assert child.shock_overrides == {"set": [{"id": "z", "resource_id": "R1", "start": 5, "end": 9}], "remove": []}
    assert child.created_at == NOW and child.created_at.tzinfo is not None


def test_unknown_parent_and_invalid_overrides_are_rejected(session: Session) -> None:
    with pytest.raises(ScenarioError, match="unknown parent"):
        create_scenario(session, name="x", parent_id="nope")
    bad = [
        {"set": [{"id": "s", "resource_id": "R", "start": 9, "end": 9}]},
        {"set": [{"id": "s", "resource_id": "R", "start": 1, "end": 2}, {"id": "s", "resource_id": "R", "start": 3, "end": 4}]},
        {"set": [{"id": "s", "resource_id": "R", "start": 1, "end": 2}], "remove": ["s"]},
        {"remove": ["s", "s"]},
        {"other": 1},
        {"set": [{"id": "s", "resource_id": "R", "start": "1", "end": 2}]},
    ]
    for overrides in bad:
        with pytest.raises(ScenarioError):
            create_scenario(session, name="x", shock_overrides=overrides)


def test_naive_timestamps_are_rejected(session: Session) -> None:
    with pytest.raises(ScenarioError, match="timezone-aware"):
        create_scenario(session, name="x", created_at=datetime(2023, 1, 1))


def test_effective_shocks_apply_overrides_from_root_to_leaf(session: Session) -> None:
    s = lambda i, a, b: {"id": i, "resource_id": "R1", "start": a, "end": b}  # noqa: E731
    root = create_scenario(session, name="root", shock_overrides={"set": [s("a", 0, 10), s("b", 20, 30)]})
    child = create_scenario(session, name="c", parent_id=root.id, shock_overrides={"set": [s("a", 0, 15)], "remove": ["b"]})
    grand = create_scenario(session, name="g", parent_id=child.id, shock_overrides={"set": [s("c", 40, 50)]})
    shocks = lambda sid: [(x.id, x.start, x.end) for x in effective_shocks(session, sid)]  # noqa: E731
    assert shocks(root.id) == [("a", 0, 10), ("b", 20, 30)]
    assert shocks(child.id) == [("a", 0, 15)]
    assert shocks(grand.id) == [("a", 0, 15), ("c", 40, 50)]


def test_removing_a_shock_the_parent_does_not_have_is_an_error(session: Session) -> None:
    root = create_scenario(session, name="root")
    child = create_scenario(session, name="c", parent_id=root.id, shock_overrides={"remove": ["ghost"]})
    with pytest.raises(ScenarioError, match="ghost"):
        effective_shocks(session, child.id)


def test_outage_pair_differs_only_in_the_ground_stop(session: Session) -> None:
    baseline, outage = create_outage_pair(session, resource_ids=["R2", "R1"], start=1000, end=2000, created_at=NOW)
    assert outage.parent_id == baseline.id
    assert effective_shocks(session, baseline.id) == ()
    assert [(s.resource_id, s.start, s.end) for s in effective_shocks(session, outage.id)] == [
        ("R1", 1000, 2000), ("R2", 1000, 2000),
    ]  # fmt: skip
    assert ground_stop_overrides(["R1"], 1, 2)["set"][0]["id"] == "ground_stop:R1"


# --- immutability --------------------------------------------------------------------------

def test_scenario_rows_cannot_be_updated_or_deleted(session: Session) -> None:
    scenario = create_scenario(session, name="s", created_at=NOW)
    session.commit()
    scenario.name = "renamed"
    with pytest.raises(ImmutableRecordError):
        session.flush()
    session.rollback()
    session.delete(session.get(Scenario, scenario.id))
    with pytest.raises(ImmutableRecordError):
        session.flush()
    session.rollback()
    with pytest.raises(ImmutableRecordError):
        session.execute(update(Scenario).values(name="x"))
    with pytest.raises(ImmutableRecordError):
        session.execute(delete(Scenario))
    assert session.get(Scenario, scenario.id).name == "s"  # type: ignore[union-attr]


def test_run_records_and_parameters_cannot_be_changed(session: Session, store: ArtifactStore) -> None:
    scenario = create_scenario(session, name="s", created_at=NOW)
    record = execute_run(session, store, scenario_id=scenario.id, model=small_model(), started_at=NOW)
    param = add_model_parameter(
        session, name="r", value=12, unit="per hour", classification="assumed", method_or_rationale="fixture"
    )
    session.commit()
    record.engine_version = "9.9"
    with pytest.raises(ImmutableRecordError):
        session.flush()
    session.rollback()
    param.value = 13
    with pytest.raises(ImmutableRecordError):
        session.flush()
    session.rollback()
    for table in (RunRecord, ModelParameter):
        with pytest.raises(ImmutableRecordError):
            session.execute(delete(table))
        with pytest.raises(ImmutableRecordError):
            session.execute(update(table).values(id="x"))


def test_model_parameter_rules(session: Session) -> None:
    row = add_model_parameter(
        session, name="departure_rate_per_hour.JFK", value=12, unit="departures per hour",
        classification="inferred", method_or_rationale="p95 of observed hourly departures", config_sha256="ab" * 32,
    )  # fmt: skip
    assert session.get(ModelParameter, row.id).classification == "inferred"  # type: ignore[union-attr]
    with pytest.raises(ValueError, match="inferred"):
        add_model_parameter(session, name="x", value=1, unit=None, classification="confirmed", method_or_rationale="r")
    with pytest.raises(ValueError, match="rationale"):
        add_model_parameter(session, name="x", value=1, unit=None, classification="assumed", method_or_rationale=" ")


# --- run records --------------------------------------------------------------------------

def test_a_run_record_holds_every_design_field(session: Session, store: ArtifactStore) -> None:
    baseline, outage = create_outage_pair(session, resource_ids=["R1", "R2"], start=1000, end=1900, created_at=NOW)
    param = add_model_parameter(
        session, name="min_turnaround_s.AA", value=120, unit="s", classification="assumed", method_or_rationale="test"
    )
    record = execute_run(
        session, store, scenario_id=outage.id, model=small_model(), config_sha256="cd" * 32,
        dataset_sha256s={"day.parquet": "ef" * 32}, git_commit="abc123", limitations=["throughput proxy"],
        model_parameter_ids=[param.id], started_at=NOW,
    )  # fmt: skip
    session.commit()
    row = session.get(RunRecord, record.id)
    assert row is not None
    assert (row.scenario_id, row.engine_version, row.seed, row.git_commit) == (outage.id, ENGINE_VERSION, None, "abc123")
    assert row.config_sha256 == "cd" * 32 and row.dataset_sha256s == {"day.parquet": "ef" * 32}
    assert row.started_at == NOW and row.limitations == ["throughput proxy"]
    assert row.parameters["model_parameter_ids"] == [param.id]
    assert row.parameters["state_step"] == 900
    assert row.parameters["rate_resources"] == [{"id": "R1", "rate_per_hour": 12}, {"id": "R2", "rate_per_hour": 6}]
    assert row.parameters["unit_resources"] == [{"id": "U1", "min_gap": 120}, {"id": "U2", "min_gap": 0}]
    assert [s["id"] for s in row.parameters["shocks"]] == ["ground_stop:R1", "ground_stop:R2"]
    assert row.initial_conditions_path.startswith("initial_conditions/") and row.results_path == f"runs/{row.id}/result.json"
    assert json.loads(store.read(row.results_path))["engine_version"] == ENGINE_VERSION


def test_two_runs_of_the_pair_share_initial_conditions_and_differ_only_in_shocks(session: Session, store: ArtifactStore) -> None:
    baseline, outage = create_outage_pair(session, resource_ids=["R1", "R2"], start=1000, end=1900, created_at=NOW)
    a = execute_run(session, store, scenario_id=baseline.id, model=small_model(), started_at=NOW)
    b = execute_run(session, store, scenario_id=outage.id, model=small_model(), started_at=NOW)
    assert a.initial_conditions_path == b.initial_conditions_path
    pa, pb = dict(a.parameters), dict(b.parameters)
    assert pa.pop("shocks") == [] and pb.pop("shocks") != []
    assert pa == pb


def test_running_an_unknown_scenario_or_invalid_shock_stores_nothing(session: Session, store: ArtifactStore) -> None:
    with pytest.raises(ScenarioError):
        execute_run(session, store, scenario_id="nope", model=small_model())
    bad = create_scenario(
        session, name="bad", shock_overrides={"set": [{"id": "s", "resource_id": "ghost", "start": 1, "end": 2}]}
    )
    with pytest.raises(Exception, match="ghost"):
        execute_run(session, store, scenario_id=bad.id, model=small_model())
    assert store.all_files() == {} and session.scalars(select(RunRecord)).all() == []


def test_rerun_from_the_record_alone_reproduces_the_stored_result(session: Session, store: ArtifactStore) -> None:
    _, outage = create_outage_pair(session, resource_ids=["R1", "R2"], start=1000, end=1900, created_at=NOW)
    record = execute_run(session, store, scenario_id=outage.id, model=small_model(), started_at=NOW)
    session.commit()
    fresh_store = ArtifactStore(store.root)  # nothing shared but the files and the row
    with Session(session.get_bind()) as other:
        loaded = other.get(RunRecord, record.id)
        assert loaded is not None
        result = verify_reproducible(fresh_store, loaded)
    assert result.to_json().encode() == store.read(record.results_path)
    direct = simulate(small_model(), effective_shocks(session, outage.id), engine_version=ENGINE_VERSION)
    assert direct.to_json() == result.to_json()


def test_a_tampered_result_or_other_engine_version_is_detected(session: Session, store: ArtifactStore) -> None:
    scenario = create_scenario(session, name="s", created_at=NOW)
    record = execute_run(session, store, scenario_id=scenario.id, model=small_model(), started_at=NOW)
    path = store.root / record.results_path
    path.write_bytes(path.read_bytes().replace(b"1000", b"1001", 1))
    with pytest.raises(ReplayError, match="did not reproduce"):
        verify_reproducible(store, record)
    other = execute_run(session, store, scenario_id=scenario.id, model=small_model(), engine_version="0.0.1", started_at=NOW)
    with pytest.raises(ReplayError, match="engine 0.0.1"):
        rerun(store, other)


def test_incomplete_documents_are_rejected(session: Session, store: ArtifactStore) -> None:
    scenario = create_scenario(session, name="s", created_at=NOW)
    record = execute_run(session, store, scenario_id=scenario.id, model=small_model(), started_at=NOW)
    conditions = json.loads(store.read(record.initial_conditions_path))
    params = dict(record.parameters)
    del params["rate_resources"]
    with pytest.raises(SerializationError):
        model_from_documents(conditions, params)
    del conditions["activities"]
    with pytest.raises(SerializationError):
        model_from_documents(conditions, record.parameters)


def test_the_stored_documents_rebuild_the_same_model_and_shocks(session: Session, store: ArtifactStore) -> None:
    _, outage = create_outage_pair(session, resource_ids=["R1"], start=1000, end=1900)
    record = execute_run(session, store, scenario_id=outage.id, model=small_model(), started_at=NOW)
    model, shocks = model_from_documents(json.loads(store.read(record.initial_conditions_path)), record.parameters)
    assert model == small_model()
    assert shocks == (Shock("ground_stop:R1", "R1", 1000, 1900),)


def test_record_bytes_are_canonical_and_stable(session: Session) -> None:
    scenario = create_scenario(session, name="s", created_at=NOW)
    first = record_bytes(scenario)
    session.commit()
    assert record_bytes(session.get(Scenario, scenario.id)) == first  # type: ignore[arg-type]
    assert b'"created_at":"2023-01-11T12:00:00+00:00"' in first


# --- the file store -----------------------------------------------------------------------------

def test_store_is_write_once(store: ArtifactStore) -> None:
    store.write_once("a/b.json", b"one")
    store.write_once("a/b.json", b"one")  # the same bytes again is fine
    with pytest.raises(StoreError, match="different content"):
        store.write_once("a/b.json", b"two")
    assert store.read("a/b.json") == b"one"
    with pytest.raises(StoreError, match="missing"):
        store.read("nope.json")


def test_store_rejects_paths_outside_the_root(store: ArtifactStore) -> None:
    for bad in ("../x.json", "a/../../x.json"):
        with pytest.raises(StoreError, match="escapes"):
            store.write_once(bad, b"x")


def test_initial_conditions_are_content_addressed(store: ArtifactStore) -> None:
    a = store.write_initial_conditions(canonical_json({"x": 1}))
    b = store.write_initial_conditions(canonical_json({"x": 1}))
    c = store.write_initial_conditions(canonical_json({"x": 2}))
    assert a == b != c
    assert len(store.all_files()) == 2


def test_run_started_in_the_past_keeps_its_own_timestamp(session: Session, store: ArtifactStore) -> None:
    scenario = create_scenario(session, name="s", created_at=NOW)
    earlier = NOW - timedelta(days=1)
    record = execute_run(session, store, scenario_id=scenario.id, model=small_model(), started_at=earlier)
    assert record.started_at == earlier
