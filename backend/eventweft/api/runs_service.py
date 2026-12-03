"""Scenarios and runs for the API: frozen ones from the committed record, live ones from the runtime database."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from eventweft.api.context import (
    LIVE_NO_OUTAGE_ID,
    LIVE_OUTAGE_ID,
    REGENERATE_RUNS,
    ApiContext,
    ArtifactsMissing,
)
from eventweft.api.labels import num
from eventweft.runs.execute import execute_run
from eventweft.runs.records import ModelParameter, RunRecord, Scenario
from eventweft.runs.scenarios import ScenarioError


class ConflictError(RuntimeError):
    """The request is valid but cannot be done on this scenario or these runs."""


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def stop_windows(overrides: dict[str, Any]) -> list[dict[str, Any]]:
    """Ground-stop windows of a scenario's shocks, grouped: each window with the number of airports it covers."""
    groups: dict[tuple[int, int], int] = {}
    for shock in overrides.get("set", []):
        key = (int(shock["start"]), int(shock["end"]))
        groups[key] = groups.get(key, 0) + 1
    return [
        {"start_utc": _iso(s), "end_utc": _iso(e), "airports": num(n, "modelled", "airports")}
        for (s, e), n in sorted(groups.items())
    ]


def _frozen_names(record: dict[str, Any], entry: dict[str, Any]) -> tuple[str, str]:
    """The scenario names the freeze gave: S_outage and S_no_outage, with a variant or rate-table suffix."""
    baseline_rate = next(e["rate_table"] for e in record["runs"] if e["variant"] == "baseline")
    outage = "S_outage" if entry["variant"] == "baseline" else f"S_outage [{entry['variant']}]"
    base = "S_no_outage" if entry["rate_table"] == baseline_rate else f"S_no_outage [{entry['rate_table']}]"
    return outage, base


def frozen_scenarios(ctx: ApiContext) -> list[dict[str, Any]]:
    record = ctx.frozen_record()
    if record is None:
        return []
    out: dict[str, dict[str, Any]] = {}
    for entry in record["runs"]:
        outage_name, base_name = _frozen_names(record, entry)
        base_id = entry["no_outage"]["scenario_id"]
        out.setdefault(
            base_id,
            {
                "id": base_id, "name": base_name, "parent_id": None, "source": "frozen", "variant": None,
                "rate_table": entry["rate_table"], "ground_stop": {"windows": []}, "run_ids": [entry["no_outage"]["run_id"]],
            },
        )  # fmt: skip
        out[entry["outage"]["scenario_id"]] = {
            "id": entry["outage"]["scenario_id"], "name": outage_name, "parent_id": base_id, "source": "frozen",
            "variant": entry["variant"], "rate_table": entry["rate_table"],
            "ground_stop": {
                "windows": [
                    {"start_utc": w["start_utc"], "end_utc": w["end_utc"], "airports": num(w["airports"], "modelled", "airports")}
                    for w in entry["ground_stop"]["windows"]
                ]
            },
            "run_ids": [entry["outage"]["run_id"]],
        }  # fmt: skip
    return list(out.values())


def live_scenarios(ctx: ApiContext) -> list[dict[str, Any]]:
    ctx.ensure_live_scenarios()
    with ctx.session() as session:
        runs: dict[str, list[tuple[datetime, str]]] = {}
        for r in session.scalars(select(RunRecord)):
            runs.setdefault(r.scenario_id, []).append((r.started_at, r.id))
        return [
            {
                "id": s.id, "name": s.name, "parent_id": s.parent_id, "source": "live", "variant": None,
                "rate_table": "selected", "ground_stop": {"windows": stop_windows(s.shock_overrides)},
                "run_ids": [rid for _, rid in sorted(runs.get(s.id, []))],
            }
            for s in session.scalars(select(Scenario).order_by(Scenario.created_at, Scenario.id))
        ]  # fmt: skip


def all_scenarios(ctx: ApiContext) -> list[dict[str, Any]]:
    return [*frozen_scenarios(ctx), *live_scenarios(ctx)]


def _run_json(
    *, run_id: str, scenario_id: str, scenario_name: str | None, source: str, variant: str | None, role: str | None,
    engine_version: str, config_sha256: str | None, dataset_sha256s: dict[str, str], git_commit: str | None,
    seed: int | None, started_at: str, results_path: str, result_sha256: str | None, artifacts_present: bool,
    limitations: list[str], parameters: dict[str, Any] | None, model_parameters: list[dict[str, Any]],
) -> dict[str, Any]:  # fmt: skip
    out: dict[str, Any] = {
        "id": run_id,
        "scenario": {"id": scenario_id, "name": scenario_name},
        "source": source,
        "variant": variant,
        "role": role,
        "engine_version": engine_version,
        "config_sha256": config_sha256,
        "dataset_files": num(len(dataset_sha256s), "observed", "files"),
        "dataset_sha256s": dataset_sha256s,
        "git_commit": git_commit,
        "seed": seed,
        "started_at": started_at,
        "results": {"path": results_path, "sha256": result_sha256, "present": artifacts_present},
        "limitations": limitations,
        "parameters": parameters,
        "model_parameters": model_parameters,
    }
    if not artifacts_present:
        out["artifacts_note"] = REGENERATE_RUNS
    return out


def _parameter_summary(parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "state_step_s": num(parameters["state_step"], "modelled", "seconds"),
        "rate_resources": num(len(parameters["rate_resources"]), "modelled", "airports"),
        "unit_resources": num(len(parameters["unit_resources"]), "modelled", "aircraft"),
        "shock_windows": stop_windows({"set": parameters["shocks"]}),
        "model_parameter_ids": parameters["model_parameter_ids"],
    }


def _model_parameters(ctx: ApiContext, ids: list[str]) -> list[dict[str, Any]]:
    with ctx.session() as session:
        rows = [session.get(ModelParameter, i) for i in ids]
    out: list[dict[str, Any]] = []
    for r in rows:
        if r is None:
            continue
        value = r.value
        summary = {"count": num(len(value), "modelled")} if isinstance(value, dict) else num(value, "modelled", r.unit)
        out.append({"id": r.id, "name": r.name, "value": summary, "classification": r.classification,
                    "method_or_rationale": r.method_or_rationale})  # fmt: skip
    return out


def run_json(ctx: ApiContext, run_id: str) -> dict[str, Any] | None:
    """The run record of a live run, or of a frozen run (from the frozen record, with the stored record's parameters when
    `data/frozen/runs/` is present). None when the id is unknown."""
    with ctx.session() as session:
        live = session.get(RunRecord, run_id)
        scenario = session.get(Scenario, live.scenario_id) if live is not None else None
    if live is not None:
        return _run_json(
            run_id=live.id, scenario_id=live.scenario_id, scenario_name=scenario.name if scenario else None, source="live",
            variant=None, role=None, engine_version=live.engine_version, config_sha256=live.config_sha256,
            dataset_sha256s=live.dataset_sha256s, git_commit=live.git_commit, seed=live.seed,
            started_at=live.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"), results_path=live.results_path, result_sha256=None,
            artifacts_present=True, limitations=live.limitations, parameters=_parameter_summary(live.parameters),
            model_parameters=_model_parameters(ctx, live.parameters["model_parameter_ids"]),
        )  # fmt: skip
    record = ctx.frozen_record()
    if record is None:
        return None
    for entry in record["runs"]:
        for role in ("outage", "no_outage"):
            run = entry[role]
            if run["run_id"] != run_id:
                continue
            outage_name, base_name = _frozen_names(record, entry)
            store = ctx.frozen_store()
            present = False
            if store is not None:
                try:
                    store.read(run["results_path"])
                    present = True
                except Exception:
                    present = False
            return _run_json(
                run_id=run_id, scenario_id=run["scenario_id"], scenario_name=outage_name if role == "outage" else base_name,
                source="frozen", variant=entry["variant"], role=role, engine_version=record["engine_version"],
                config_sha256=record["config_hash"], dataset_sha256s=record["dataset_sha256s"], git_commit=record["git_commit"],
                seed=record["seed"], started_at=record["frozen_at"], results_path=run["results_path"],
                result_sha256=run["result_sha256"], artifacts_present=present,
                limitations=[], parameters=None, model_parameters=[],
            )  # fmt: skip
    return None


def execute_live(ctx: ApiContext, scenario_id: str) -> dict[str, Any]:
    """Run a live scenario and store the run record. Frozen scenarios are not re-run."""
    from eventweft.runs.baseline import limitations as run_limitations

    ctx.ensure_live_scenarios()
    with ctx.session() as session:
        scenario = session.get(Scenario, scenario_id)
    if scenario is None:
        if any(s["id"] == scenario_id for s in frozen_scenarios(ctx)):
            live = {LIVE_NO_OUTAGE_ID: "the no-ground-stop baseline", LIVE_OUTAGE_ID: "the ground-stop scenario"}
            raise ConflictError(
                f"scenario {scenario_id} is frozen and has a frozen run; to run again, use {LIVE_OUTAGE_ID} ({live[LIVE_OUTAGE_ID]}) "
                f"or {LIVE_NO_OUTAGE_ID} ({live[LIVE_NO_OUTAGE_ID]})"
            )
        raise LookupError(f"unknown scenario {scenario_id!r}")
    data = ctx.incident
    with ctx._lock, ctx.session() as session:  # one live run at a time: the simulation is CPU-bound
        cached = ctx._cache.get("live_parameter_ids")
        ids: list[str] = cached if cached is not None else (data.parameter_ids(session) if data.parameter_ids else [])
        try:
            record = execute_run(
                session, ctx.runtime_store, scenario_id=scenario_id, model=ctx.network.model,
                config_sha256=data.config_sha256, dataset_sha256s=data.dataset_sha256s,
                limitations=run_limitations(ctx.config), model_parameter_ids=ids,
            )  # fmt: skip
        except ScenarioError as error:
            raise ConflictError(str(error)) from error
        session.commit()
        ctx._cache["live_parameter_ids"] = ids
        run_id = record.id
    result = run_json(ctx, run_id)
    assert result is not None
    return result


def default_pair(ctx: ApiContext) -> tuple[str, str]:
    """(outage run id, no-outage run id) to use when a request names none: the frozen baseline if its results are
    present, otherwise the newest live pair."""
    record = ctx.frozen_record()
    if record is not None:
        entry = next(e for e in record["runs"] if e["variant"] == "baseline")
        try:
            ctx.run_result(entry["outage"]["run_id"])
            ctx.run_result(entry["no_outage"]["run_id"])
            return entry["outage"]["run_id"], entry["no_outage"]["run_id"]
        except ArtifactsMissing:
            pass
    with ctx.session() as session:
        by_scenario = {
            sid: max((r for r in session.scalars(select(RunRecord).where(RunRecord.scenario_id == sid))), key=lambda r: r.started_at, default=None)
            for sid in (LIVE_OUTAGE_ID, LIVE_NO_OUTAGE_ID)
        }  # fmt: skip
    outage, base = by_scenario[LIVE_OUTAGE_ID], by_scenario[LIVE_NO_OUTAGE_ID]
    if outage is not None and base is not None:
        return outage.id, base.id
    raise ArtifactsMissing(REGENERATE_RUNS)


def verify_run(ctx: ApiContext, run_id: str) -> dict[str, Any]:
    """Re-run a stored run from its record and its stored initial conditions alone, and compare the bytes of the new
    result with the stored result (requirement 7.8). Frozen runs are read from data/frozen/runs/, live runs from the
    runtime store. Nothing is written."""
    import hashlib

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from eventweft.runs.execute import ReplayError, rerun
    from eventweft.runs.store import StoreError

    with ctx.session() as session:
        live = session.get(RunRecord, run_id)
        if live is not None:
            session.expunge(live)
    recorded_sha: str | None = None
    if live is not None:
        record, store, source = live, ctx.runtime_store, "live"
    else:
        frozen = ctx.frozen_record()
        entry = None
        for e in (frozen or {}).get("runs", []):
            for side in ("outage", "no_outage"):
                if e[side]["run_id"] == run_id:
                    entry = e[side]
        if entry is None:
            raise LookupError(f"unknown run {run_id!r}")
        recorded_sha = entry["result_sha256"]
        database = ctx.paths.frozen_dir / "runs" / "runs.sqlite"
        frozen_store = ctx.frozen_store()
        if not database.is_file() or frozen_store is None:
            raise ArtifactsMissing(REGENERATE_RUNS)
        engine = create_engine(f"sqlite:///{database.as_posix()}")
        try:
            with Session(engine) as session:
                found = session.get(RunRecord, run_id)
                if found is None:
                    raise ArtifactsMissing(REGENERATE_RUNS)
                session.expunge(found)
        finally:
            engine.dispose()
        record, store, source = found, frozen_store, "frozen"
    try:
        stored = store.read(record.results_path)
    except StoreError as error:
        raise ArtifactsMissing(REGENERATE_RUNS) from error
    with ctx._lock:  # one re-run at a time: the simulation is CPU-bound
        try:
            again = rerun(store, record).to_json().encode("utf-8")
            problem = None
        except (ReplayError, StoreError) as error:
            again, problem = None, str(error)
    stored_sha = hashlib.sha256(stored).hexdigest()
    return {
        "run_id": run_id,
        "source": source,
        "engine_version": record.engine_version,
        "byte_identical": again is not None and again == stored,
        "stored_result_sha256": stored_sha,
        "rerun_result_sha256": None if again is None else hashlib.sha256(again).hexdigest(),
        "recorded_result_sha256": recorded_sha,
        "matches_frozen_record": None if recorded_sha is None else stored_sha == recorded_sha,
        "problem": problem,
    }