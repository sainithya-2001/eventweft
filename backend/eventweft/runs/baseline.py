"""The freeze checkpoint (design section 7, steps 1 to 4; requirements 7.3 and 7.10).

`freeze_baseline` refuses unless `freeze_blockers` is empty, then runs S_outage and S_no_outage for the selected
baseline and for every declared sensitivity variant, checks that each run re-runs byte for byte from its stored record,
and writes `data/frozen/baseline_2023.json` last. The runs are stored in `data/frozen/runs/` (a SQLite database and
the write-once result files).

Nothing here reads a result back for display. The only comparison is the byte-identity check of a re-run against its own
stored result. Validation (task 12) is the first reader of the results.

Every run starts at T0 = the selected ground-stop start. A variant whose ground stop starts at another time is refused,
because the model state at T0 would no longer match the stop.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eventweft.config import (
    CONFIG_PATH,
    FROZEN_RECORD_PATH,
    REPO_ROOT,
    ReplayConfig,
    config_hash,
    config_state,
)
from eventweft.domains.aviation import AdapterParams, build_model
from eventweft.engine import ENGINE_VERSION, Model
from eventweft.ingest.bts import read_day
from eventweft.runs.execute import execute_run, verify_reproducible
from eventweft.runs.freeze import require_freezable
from eventweft.runs.records import Base, RunRecord, add_model_parameter
from eventweft.runs.scenarios import create_scenario, ground_stop_overrides
from eventweft.runs.store import ArtifactStore

NORMALIZED_DIR = REPO_ROOT / "data" / "normalized"
FROZEN_DIR = FROZEN_RECORD_PATH.parent
RUNS_DIRNAME = "runs"


class FreezeError(RuntimeError):
    """The freeze cannot proceed. Nothing is written when this is raised."""


@dataclass(frozen=True)
class Variant:
    name: str
    kind: str  # baseline | departure_rate | ground_stop_candidate | staggered_release
    description: str
    rate_key: str  # "p95", "p90", "p99", "peak"
    stops: Mapping[str, tuple[int, int]]  # rate resource id -> (start, end) in epoch seconds


def _epoch(value: datetime) -> int:
    return int(value.timestamp())


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def selected_window(config: ReplayConfig) -> tuple[datetime, datetime]:
    """The selected ground-stop start and end. The type is narrowed here, after the freeze check has refused TODO."""
    sel = config.ground_stop.selected
    if not isinstance(sel.start_utc, datetime) or not isinstance(sel.end_utc, datetime):
        raise FreezeError("the selected ground stop is not set")
    return sel.start_utc, sel.end_utc


def rate_tables(config: ReplayConfig) -> dict[str, dict[str, int]]:
    """The selected rate table and every declared sensitivity table, by key (`p95`, `p90`, `p99`, `peak`)."""
    cal = config.calibrated
    selected = f"p{config.calibration_rules.departure_rate_percentile}"
    tables = {selected: dict(cal.departure_rate_per_hour)}
    declared = [f"p{p}" for p in config.sensitivity_variants.departure_rate_percentiles]
    if config.sensitivity_variants.departure_rate_peak:
        declared.append("peak")
    for key in declared:
        if key == selected:
            continue
        if key not in cal.departure_rate_per_hour_sensitivity:
            raise FreezeError(f"sensitivity rate table {key} is declared but not calibrated")
        tables[key] = dict(cal.departure_rate_per_hour_sensitivity[key])
    return tables


def declared_variants(config: ReplayConfig, resource_ids: list[str]) -> list[Variant]:
    """The baseline first, then every declared sensitivity variant, in a fixed order."""
    t_start, t_end = selected_window(config)
    start, end = _epoch(t_start), _epoch(t_end)
    selected_key = f"p{config.calibration_rules.departure_rate_percentile}"
    whole = {r: (start, end) for r in resource_ids}
    out = [Variant("baseline", "baseline", "selected ground stop and selected departure rates", selected_key, whole)]

    sv = config.sensitivity_variants
    keys = [f"p{p}" for p in sv.departure_rate_percentiles] + (["peak"] if sv.departure_rate_peak else [])
    for key in keys:
        if key != selected_key:
            out.append(Variant(f"rate_{key}", "departure_rate", f"departure rates at {key}", key, whole))

    wanted = {c.label for c in config.ground_stop.candidates} if sv.ground_stop_candidates == "all" else set(sv.ground_stop_candidates)
    for c in config.ground_stop.candidates:
        if c.label not in wanted:
            continue
        if c.start is None or c.end is None:
            raise FreezeError(
                f"candidate {c.label!r} gives one boundary only; how it becomes a runnable variant has not been decided"
            )
        c_start, c_end = _epoch(c.start.model_reading_utc), _epoch(c.end.model_reading_utc)
        if (c_start, c_end) == (start, end):
            continue  # the selected candidate is the baseline
        if c_start != start:
            raise FreezeError(f"candidate {c.label!r} starts at {_iso(c_start)}, not at T0 {_iso(start)}")
        out.append(
            Variant(
                f"ground_stop_{c.label.split()[0]}", "ground_stop_candidate",
                f"ground stop of candidate {c.label}: {_iso(c_start)} to {_iso(c_end)}", selected_key,
                {r: (c_start, c_end) for r in resource_ids},
            )
        )  # fmt: skip

    for r in sv.staggered_release:
        release = _epoch(r.release_utc)
        unknown = sorted(set(r.airports) - set(resource_ids))
        if unknown:
            raise FreezeError(f"staggered release {r.label!r} names airports with no resource: {unknown}")
        if not start < release <= end:
            raise FreezeError(f"staggered release {r.label!r} is not between the selected start and end")
        stops = {a: (start, release if a in r.airports else end) for a in resource_ids}
        out.append(
            Variant(
                f"staggered_{r.airports[0].lower()}_{'_'.join(a.lower() for a in r.airports[1:])}".rstrip("_"),
                "staggered_release",
                f"{r.label}: {', '.join(r.airports)} released at {_iso(release)}, every other airport at {_iso(end)}",
                selected_key, stops,
            )
        )  # fmt: skip
    names = [v.name for v in out]
    if len(set(names)) != len(names):
        raise FreezeError(f"variant names are not unique: {names}")
    return out


def dataset_hashes(normalized_dir: Path = NORMALIZED_DIR) -> dict[str, str]:
    """SHA-256 of every normalized file, of the manifest and quality report, and of the raw downloads."""
    manifest_path = Path(normalized_dir) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    out = {f"normalized/{f['path']}": f["sha256"] for f in manifest["files"]}
    out["normalized/data_quality.json"] = manifest["data_quality"]["sha256"]
    out["normalized/manifest.json"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    for raw in manifest.get("raw_files", []):
        out[f"raw/{raw['name']}"] = raw["sha256"]
    return dict(sorted(out.items()))


def git_state(repo: Path = REPO_ROOT) -> dict[str, Any]:
    """HEAD and whether the working tree has uncommitted changes. The freeze is made before the commit."""

    def run(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    try:
        return {"git_commit": run("rev-parse", "HEAD"), "git_dirty": bool(run("status", "--porcelain"))}
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": None, "git_dirty": None}


def _adapter_params(config: ReplayConfig, rates: Mapping[str, int]) -> AdapterParams:
    return AdapterParams(
        t0_utc=selected_window(config)[0],
        departure_rate_per_hour=dict(rates),
        min_turnaround_s={a: round(m * 60) for a, m in config.calibrated.min_turnaround_min.items()},
        rate_classification="inferred",
    )


def _parameter_ids(session: Session, config: ReplayConfig, key: str, rates: Mapping[str, int], digest: str) -> list[str]:
    """Model parameter rows for one rate table: T0, the rates, and the turnarounds, each with its classification."""
    cal = config.calibrated
    assumed = set(cal.assumed_departure_rate_airports)
    rows = [
        add_model_parameter(
            session, name="t0_utc", value=_iso(_epoch(selected_window(config)[0])), unit="UTC time",
            classification="assumed", method_or_rationale="the run starts at the selected ground-stop start",
            config_sha256=digest,
        ),
        add_model_parameter(
            session, name=f"departure_rate_per_hour[{key}]", unit="departures per hour", classification="inferred",
            value={a: r for a, r in sorted(rates.items()) if a not in assumed}, config_sha256=digest,
            method_or_rationale=f"{key} of active-hour departures on the calibration days. A throughput proxy, not capacity. {cal.method}",
        ),
        add_model_parameter(
            session, name="min_turnaround_min", value=dict(sorted(cal.min_turnaround_min.items())), unit="minutes",
            classification="inferred", config_sha256=digest,
            method_or_rationale="percentile of observed same-tail turnaround gaps, bounded by the configured floor and ceiling",
        ),
    ]  # fmt: skip
    for a in sorted(assumed):
        rows.append(
            add_model_parameter(
                session, name=f"departure_rate_per_hour.{a}", value=rates[a], unit="departures per hour",
                classification="assumed", config_sha256=digest,
                method_or_rationale="no departure on any calibration day, so the floor rate is assumed",
            )
        )  # fmt: skip
    return [r.id for r in rows]


def _limitations(config: ReplayConfig) -> list[str]:
    return [
        "Departure rates are an inferred throughput proxy from the calibration days, not airport capacity.",
        f"Airports with an assumed floor rate: {', '.join(config.calibrated.assumed_departure_rate_airports) or 'none'}.",
        "The ground-stop times are assumed readings of the sources, not confirmed times.",
        "Turnaround reflects scheduled ground time, so rotation_wait is likely overstated.",
    ]


def _run_info(record: RunRecord, scenario_id: str) -> dict[str, str]:
    return {
        "scenario_id": scenario_id,
        "run_id": record.id,
        "results_path": record.results_path,
        "initial_conditions_path": record.initial_conditions_path,
    }


def freeze_baseline(
    *,
    config_path: Path = CONFIG_PATH,
    normalized_dir: Path = NORMALIZED_DIR,
    frozen_dir: Path = FROZEN_DIR,
    now: datetime | None = None,
    git: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Freeze. Returns the record that was written; raises FreezeRefused or FreezeError without writing."""
    config = require_freezable(config_path)  # step 1
    record_path = Path(frozen_dir) / FROZEN_RECORD_PATH.name
    runs_dir = Path(frozen_dir) / RUNS_DIRNAME
    partial = Path(frozen_dir) / f"{RUNS_DIRNAME}.partial"
    if record_path.exists() or config_state(record_path) == "frozen":
        raise FreezeError(f"already frozen: {record_path}")
    if runs_dir.exists() or partial.exists():
        raise FreezeError(f"{runs_dir} or {partial} exists; remove it by hand if it is a leftover")
    digest = config_hash(config_path)  # step 2
    stamp = now or datetime.now(UTC)
    state = dict(git) if git is not None else git_state()

    day_df, excluded_df = read_day(Path(normalized_dir), str(config.days.incident))
    tables = rate_tables(config)
    models: dict[str, Model] = {k: build_model(day_df, _adapter_params(config, r), excluded_df) for k, r in tables.items()}
    resource_ids = sorted(r.id for r in next(iter(models.values())).rate_resources)
    variants = declared_variants(config, resource_ids)
    hashes = dataset_hashes(Path(normalized_dir))

    partial.mkdir(parents=True)
    try:
        engine = create_engine(f"sqlite:///{(partial / 'runs.sqlite').as_posix()}")
        Base.metadata.create_all(engine)
        store = ArtifactStore(partial / "store")
        entries: list[dict[str, Any]] = []
        with Session(engine) as session:
            common: dict[str, Any] = {
                "config_sha256": digest, "dataset_sha256s": hashes, "git_commit": state["git_commit"],
                "limitations": _limitations(config), "started_at": stamp,
            }  # fmt: skip
            baselines: dict[str, tuple[str, RunRecord, list[str]]] = {}
            for key, rates in tables.items():  # one no-outage run per rate table
                ids = _parameter_ids(session, config, key, rates, digest)
                scenario = create_scenario(session, name="S_no_outage" if key == next(iter(tables)) else f"S_no_outage [{key}]", created_at=stamp)
                record = execute_run(session, store, scenario_id=scenario.id, model=models[key], model_parameter_ids=ids, **common)
                baselines[key] = (scenario.id, record, ids)
            all_records: list[RunRecord] = [r for _, r, _ in baselines.values()]
            for v in variants:
                parent_id, parent_record, ids = baselines[v.rate_key]
                by_window: dict[tuple[int, int], list[str]] = {}
                for resource, window in v.stops.items():
                    by_window.setdefault(window, []).append(resource)
                overrides: dict[str, Any] = {"set": []}
                for (start, end), resources in sorted(by_window.items()):
                    overrides["set"] += ground_stop_overrides(resources, start, end)["set"]
                scenario = create_scenario(
                    session, name="S_outage" if v.name == "baseline" else f"S_outage [{v.name}]",
                    parent_id=parent_id, shock_overrides=overrides, created_at=stamp,
                )  # fmt: skip
                record = execute_run(session, store, scenario_id=scenario.id, model=models[v.rate_key], model_parameter_ids=ids, **common)
                all_records.append(record)
                entries.append(
                    {
                        "variant": v.name,
                        "kind": v.kind,
                        "description": v.description,
                        "rate_table": v.rate_key,
                        "ground_stop": {
                            "windows": [
                                {"start_utc": _iso(s), "end_utc": _iso(e), "airports": len(rs), "airport_codes": rs if len(rs) <= 5 else None}
                                for (s, e), rs in sorted(by_window.items())
                            ]
                        },
                        "outage": _run_info(record, scenario.id),
                        "no_outage": _run_info(parent_record, parent_id),
                    }
                )  # fmt: skip
            session.commit()
            for record in all_records:  # each run must reproduce from its stored record alone
                verify_reproducible(store, record)
            result_hashes = {r.id: hashlib.sha256(store.read(r.results_path)).hexdigest() for r in all_records}
        engine.dispose()
        for entry in entries:
            for side in ("outage", "no_outage"):
                entry[side]["result_sha256"] = result_hashes[entry[side]["run_id"]]
        record_json = {
            "frozen_at": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "config_hash": digest,
            "config_path": config_path.resolve().relative_to(REPO_ROOT).as_posix() if config_path.resolve().is_relative_to(REPO_ROOT) else str(config_path),
            "dataset_sha256s": hashes,
            "engine_version": ENGINE_VERSION,
            "git_commit": state["git_commit"],
            "git_dirty": state["git_dirty"],
            "seed": None,
            "selected_ground_stop": {
                "start_utc": _iso(_epoch(selected_window(config)[0])),
                "end_utc": _iso(_epoch(selected_window(config)[1])),
            },
            "store": {"database": f"{RUNS_DIRNAME}/runs.sqlite", "artifacts": f"{RUNS_DIRNAME}/store"},
            "runs": entries,
        }
        os.replace(partial, runs_dir)
        record_path.write_text(json.dumps(record_json, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return record_json
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)  # this function created it
        raise


def main() -> int:
    record = freeze_baseline()
    print(f"frozen: config {record['config_hash']}")
    print(f"{len(record['runs'])} variants, {len({r['outage']['run_id'] for r in record['runs']} | {r['no_outage']['run_id'] for r in record['runs']})} runs")
    print(f"engine {record['engine_version']}, git {record['git_commit']} dirty={record['git_dirty']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
