"""Run a scenario, store the run record, and re-run from the stored record alone (requirements 7.5, 7.8)."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from eventweft.engine import ENGINE_VERSION, Model, RunResult, simulate
from eventweft.runs.records import RunRecord, Scenario, new_id
from eventweft.runs.scenarios import ScenarioError, effective_shocks
from eventweft.runs.serialization import (
    canonical_json,
    initial_conditions,
    model_from_documents,
    parameter_snapshot,
)
from eventweft.runs.store import ArtifactStore


class ReplayError(RuntimeError):
    """A stored run cannot be re-run, or re-running it did not reproduce the stored result."""


def execute_run(
    session: Session,
    store: ArtifactStore,
    *,
    scenario_id: str,
    model: Model,
    engine_version: str = ENGINE_VERSION,
    config_sha256: str | None = None,
    dataset_sha256s: Mapping[str, str] | None = None,
    git_commit: str | None = None,
    limitations: Sequence[str] = (),
    model_parameter_ids: Sequence[str] = (),
    started_at: datetime | None = None,
    run_id: str | None = None,
) -> RunRecord:
    """Simulate the model under the scenario's effective shocks and store the run. Reads the scenario only."""
    if session.get(Scenario, scenario_id) is None:
        raise ScenarioError(f"unknown scenario {scenario_id!r}")
    if started_at is not None and started_at.tzinfo is None:
        raise ScenarioError("started_at must be timezone-aware")
    shocks = effective_shocks(session, scenario_id)
    result = simulate(model, shocks, engine_version=engine_version)  # validates the shocks before anything is written
    rid = run_id or new_id()
    conditions_path = store.write_initial_conditions(canonical_json(initial_conditions(model)))
    results_path = store.write_result(rid, result.to_json().encode("utf-8"))
    record = RunRecord(
        id=rid,
        scenario_id=scenario_id,
        config_sha256=config_sha256,
        dataset_sha256s=dict(sorted((dataset_sha256s or {}).items())),
        engine_version=engine_version,
        git_commit=git_commit,
        seed=None,  # deterministic: no randomness in v0.1
        started_at=started_at or datetime.now(UTC),
        initial_conditions_path=conditions_path,
        parameters=parameter_snapshot(model, shocks, model_parameter_ids),
        results_path=results_path,
        limitations=list(limitations),
    )
    session.add(record)
    session.flush()
    return record


def rerun(store: ArtifactStore, record: RunRecord) -> RunResult:
    """Re-run from the record and its stored initial conditions only. No scenario or config is read."""
    if record.engine_version != ENGINE_VERSION:
        raise ReplayError(
            f"run {record.id} was made by engine {record.engine_version}; this is engine {ENGINE_VERSION}"
        )
    conditions = json.loads(store.read(record.initial_conditions_path))
    model, shocks = model_from_documents(conditions, record.parameters)
    return simulate(model, shocks, engine_version=record.engine_version)


def verify_reproducible(store: ArtifactStore, record: RunRecord) -> RunResult:
    """Re-run and require byte-identical output to the stored result. Returns the re-run result."""
    result = rerun(store, record)
    if result.to_json().encode("utf-8") != store.read(record.results_path):
        raise ReplayError(f"re-running {record.id} did not reproduce its stored result")
    return result


def stored_result(store: ArtifactStore, record: RunRecord) -> dict[str, object]:
    loaded: dict[str, object] = json.loads(store.read(record.results_path))
    return loaded
