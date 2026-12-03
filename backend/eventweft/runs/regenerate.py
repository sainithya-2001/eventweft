"""Rebuild `data/frozen/runs/` and `data/validation/` from the committed frozen record, and prove they match it.

    python -m eventweft.runs.regenerate

Inputs, all read-only: `data/frozen/baseline_2023.json`, the replay config, `data/normalized/` and
`results/validation_2023/`. This command never freezes and never writes the config, the frozen record or the bundle.

1. Refuse unless the config hashes to the record's config hash (an OVERRIDE.md is not accepted here), the engine version
   is the record's, and every normalized file hashes to the record's dataset SHA-256.
2. Re-run every frozen run under its recorded scenario id and run id, at the recorded time, into a scratch directory.
   Each result must hash to the record's result SHA-256 and re-run byte for byte from its stored record. Then the
   scratch directory becomes `data/frozen/runs/`.
3. Rebuild each ValidationRecord under the id in `results/validation_2023/manifest.json`, into a scratch directory.
   Each results file must hash to the manifest's results SHA-256, and the bundle exported from the rebuilt records must
   equal the committed bundle byte for byte. Then the scratch directory becomes `data/validation/`.

Any mismatch raises RegenerateError and removes the scratch directory, so nothing half-built is left. An output
directory that already exists is checked the same way and left as it is.

Line ends: the frozen record hashed `data/normalized/manifest.json` as it was checked out when the freeze ran. A checkout
with the other line ends (CRLF or LF) holds the same text; such a JSON file is accepted when its line-end-normalized bytes
hash to the record, and the command says so. The run records keep the record's dataset SHA-256s unchanged.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eventweft.config import CONFIG_PATH, FROZEN_RECORD_PATH, REPO_ROOT, config_hash, load_config
from eventweft.domains.aviation import build_model
from eventweft.engine import ENGINE_VERSION
from eventweft.ingest.bts import read_day
from eventweft.runs.baseline import (
    RUNS_DIRNAME,
    adapter_params,
    declared_variants,
    limitations,
    parameter_ids,
    rate_tables,
)
from eventweft.runs.execute import ReplayError, execute_run, verify_reproducible
from eventweft.runs.records import Base, RunRecord, ValidationRecord
from eventweft.runs.scenarios import create_scenario, ground_stop_overrides
from eventweft.runs.serialization import canonical_json
from eventweft.runs.store import ArtifactStore, StoreError
from eventweft.validation.export import BUNDLE_DIR, ExportError, build_bundle, load_records, verify_manifest
from eventweft.validation.run import (
    ValidationRunError,
    build_results,
    metric_definitions,
    prepare_inputs,
    verify_frozen_runs,
)

NORMALIZED_DIR = REPO_ROOT / "data" / "normalized"
FROZEN_DIR = FROZEN_RECORD_PATH.parent
VALIDATION_DIR = REPO_ROOT / "data" / "validation"
SCRATCH_SUFFIX = ".regenerating"


class RegenerateError(RuntimeError):
    """The committed inputs and the frozen record disagree, or a regenerated file differs. Nothing is left behind."""


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _line_end_variants(content: bytes) -> list[bytes]:
    lf = content.replace(b"\r\n", b"\n")
    return [lf, lf.replace(b"\n", b"\r\n")]


def _load_record(frozen_dir: Path) -> dict[str, Any]:
    path = Path(frozen_dir) / FROZEN_RECORD_PATH.name
    if not path.is_file():
        raise RegenerateError(f"no frozen record at {path}")
    record: dict[str, Any] = json.loads(path.read_bytes())
    return record


def _scratch(target: Path) -> Path:
    """A fresh scratch directory next to the target. Only this command creates names with this suffix."""
    scratch = target.with_name(target.name + SCRATCH_SUFFIX)
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    return scratch


# --- step 1: the inputs ------------------------------------------------------------------------------------------


def check_inputs(record: Mapping[str, Any], config_path: Path = CONFIG_PATH, normalized_dir: Path = NORMALIZED_DIR) -> list[str]:
    """Raise unless the config, the engine and the normalized data are the ones the record was frozen with.
    Returns notes on files accepted after line-end normalization. Raw downloads are not in the repository and are skipped."""
    current = config_hash(config_path)
    if current != record["config_hash"]:
        raise RegenerateError(f"config hash {current} differs from the frozen record {record['config_hash']}")
    if record["engine_version"] != ENGINE_VERSION:
        raise RegenerateError(f"the record was frozen with engine {record['engine_version']}; this is engine {ENGINE_VERSION}")
    notes: list[str] = []
    for name, expected in sorted(record["dataset_sha256s"].items()):
        if name.startswith("raw/"):
            continue
        if not name.startswith("normalized/"):
            raise RegenerateError(f"unknown dataset entry {name!r} in the frozen record")
        path = Path(normalized_dir) / name.removeprefix("normalized/")
        if not path.is_file():
            raise RegenerateError(f"{name} is missing")
        content = path.read_bytes()
        if _sha(content) == expected:
            continue
        if path.suffix == ".json" and any(_sha(v) == expected for v in _line_end_variants(content)):
            notes.append(f"{name}: matches the frozen record after line-end normalization")
            continue
        raise RegenerateError(f"{name}: SHA-256 {_sha(content)} differs from the frozen record {expected}")
    return notes


# --- step 2: the frozen runs ---------------------------------------------------------------------------------------


def _windows(stops: Mapping[str, tuple[int, int]]) -> dict[tuple[int, int], list[str]]:
    by_window: dict[tuple[int, int], list[str]] = {}
    for resource, window in stops.items():
        by_window.setdefault(window, []).append(resource)
    return dict(sorted(by_window.items()))


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def regenerate_runs(
    *, frozen_dir: Path = FROZEN_DIR, config_path: Path = CONFIG_PATH, normalized_dir: Path = NORMALIZED_DIR
) -> dict[str, Any]:
    """Rebuild `<frozen_dir>/runs/` from `<frozen_dir>/baseline_2023.json`. Returns what was done and checked."""
    record = _load_record(frozen_dir)
    runs_dir = Path(frozen_dir) / RUNS_DIRNAME
    if runs_dir.exists():
        try:
            verify_frozen_runs(frozen_dir)
        except ValidationRunError as error:
            raise RegenerateError(f"{runs_dir} exists but does not match the frozen record: {error}") from error
        return {"action": "verified existing", "runs": _run_count(record), "notes": []}
    notes = check_inputs(record, config_path, normalized_dir)
    config = load_config(config_path)
    stamp = datetime.strptime(record["frozen_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    digest = record["config_hash"]

    day_df, excluded_df = read_day(Path(normalized_dir), str(config.days.incident))
    tables = rate_tables(config)
    models = {k: build_model(day_df, adapter_params(config, r), excluded_df) for k, r in tables.items()}
    resource_ids = sorted(r.id for r in next(iter(models.values())).rate_resources)
    variants = declared_variants(config, resource_ids)
    entries: list[dict[str, Any]] = record["runs"]
    if [v.name for v in variants] != [e["variant"] for e in entries]:
        raise RegenerateError(f"the config declares {[v.name for v in variants]}; the record has {[e['variant'] for e in entries]}")
    for v, e in zip(variants, entries, strict=True):
        windows = [
            {"start_utc": _iso(s), "end_utc": _iso(t), "airports": len(rs), "airport_codes": rs if len(rs) <= 5 else None}
            for (s, t), rs in _windows(v.stops).items()
        ]
        if (v.kind, v.description, v.rate_key, windows) != (e["kind"], e["description"], e["rate_table"], e["ground_stop"]["windows"]):
            raise RegenerateError(f"{v.name}: the variant from the config differs from the frozen record")
    no_outage: dict[str, dict[str, Any]] = {}
    for key in tables:
        sides = {json.dumps(e["no_outage"], sort_keys=True) for e in entries if e["rate_table"] == key}
        if len(sides) != 1:
            raise RegenerateError(f"rate table {key}: the record does not name exactly one no-ground-stop run")
        no_outage[key] = json.loads(sides.pop())

    scratch = _scratch(runs_dir)
    engine = create_engine(f"sqlite:///{(scratch / 'runs.sqlite').as_posix()}")
    try:
        Base.metadata.create_all(engine)
        store = ArtifactStore(scratch / "store")
        made: list[tuple[str, Mapping[str, Any], RunRecord]] = []
        with Session(engine) as session:
            common: dict[str, Any] = {
                "config_sha256": digest, "dataset_sha256s": record["dataset_sha256s"], "git_commit": record["git_commit"],
                "limitations": limitations(config), "started_at": stamp,
            }  # fmt: skip
            parents: dict[str, tuple[str, list[str]]] = {}
            first = next(iter(tables))
            for key, rates in tables.items():  # the same order and rows as the freeze
                ids = parameter_ids(session, config, key, rates, digest)
                info = no_outage[key]
                scenario = create_scenario(
                    session, name="S_no_outage" if key == first else f"S_no_outage [{key}]", created_at=stamp,
                    scenario_id=info["scenario_id"],
                )  # fmt: skip
                run = execute_run(session, store, scenario_id=scenario.id, model=models[key], model_parameter_ids=ids, run_id=info["run_id"], **common)
                made.append((f"no_outage [{key}]", info, run))
                parents[key] = (scenario.id, ids)
            for v, e in zip(variants, entries, strict=True):
                parent_id, ids = parents[v.rate_key]
                overrides: dict[str, Any] = {"set": []}
                for (start, end), resources in _windows(v.stops).items():
                    overrides["set"] += ground_stop_overrides(resources, start, end)["set"]
                scenario = create_scenario(
                    session, name="S_outage" if v.name == "baseline" else f"S_outage [{v.name}]", parent_id=parent_id,
                    shock_overrides=overrides, created_at=stamp, scenario_id=e["outage"]["scenario_id"],
                )  # fmt: skip
                run = execute_run(session, store, scenario_id=scenario.id, model=models[v.rate_key], model_parameter_ids=ids, run_id=e["outage"]["run_id"], **common)
                made.append((f"{v.name}/outage", e["outage"], run))
            session.commit()
            for label, recorded, run in made:
                if (run.results_path, run.initial_conditions_path) != (recorded["results_path"], recorded["initial_conditions_path"]):
                    raise RegenerateError(f"{label}: stored paths differ from the frozen record")
                sha = _sha(store.read(run.results_path))
                if sha != recorded["result_sha256"]:
                    raise RegenerateError(f"{label}: result SHA-256 {sha} differs from the frozen record {recorded['result_sha256']}")
                verify_reproducible(store, run)
        engine.dispose()
        os.replace(scratch, runs_dir)
    except (ReplayError, StoreError) as error:
        engine.dispose()
        shutil.rmtree(scratch, ignore_errors=True)
        raise RegenerateError(str(error)) from error
    except BaseException:
        engine.dispose()
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    return {"action": "regenerated", "runs": len(made), "notes": notes}


def _run_count(record: Mapping[str, Any]) -> int:
    return len({e[side]["run_id"] for e in record["runs"] for side in ("outage", "no_outage")})


# --- step 3: the validation records ---------------------------------------------------------------------------------


def check_bundle(records: list[tuple[ValidationRecord, dict[str, Any]]], bundle_dir: Path = BUNDLE_DIR) -> None:
    """Raise unless the bundle exported from these records equals the committed bundle, byte for byte."""
    root = Path(bundle_dir)
    built = build_bundle(records)
    committed = {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
    differ = sorted(n for n in built.keys() | committed.keys() if built.get(n) != committed.get(n))
    if differ:
        raise RegenerateError(f"the bundle exported from the regenerated records differs from {root}: {', '.join(differ)}")


def regenerate_validation(
    *,
    frozen_dir: Path = FROZEN_DIR,
    config_path: Path = CONFIG_PATH,
    normalized_dir: Path = NORMALIZED_DIR,
    bundle_dir: Path = BUNDLE_DIR,
    validation_dir: Path = VALIDATION_DIR,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    """Rebuild `validation_dir` from the frozen runs, under the record ids of the committed bundle."""
    problems = verify_manifest(Path(bundle_dir))
    if problems:
        raise RegenerateError(f"{bundle_dir} does not match its own manifest: {', '.join(problems)}")
    manifest = json.loads((Path(bundle_dir) / "manifest.json").read_bytes())
    target = Path(validation_dir)
    if target.exists():
        try:
            check_bundle(load_records(target), bundle_dir)
        except ExportError as error:
            raise RegenerateError(f"{target} exists but cannot be read: {error}") from error
        return {"action": "verified existing", "records": len(manifest["records"])}
    try:
        frozen = verify_frozen_runs(frozen_dir)
    except ValidationRunError as error:
        raise RegenerateError(str(error)) from error
    current = config_hash(config_path)
    if not current == frozen["config_hash"] == manifest["config_sha256"]:
        raise RegenerateError(f"config hash {current}, frozen record {frozen['config_hash']} and bundle {manifest['config_sha256']} differ")
    by_variant = {m["variant"]: m for m in manifest["records"]}
    if sorted(by_variant) != sorted(e["variant"] for e in frozen["runs"]):
        raise RegenerateError("the bundle and the frozen record list different variants")

    inputs = prepare_inputs(config_path, normalized_dir)
    definitions = metric_definitions(inputs.config)
    frozen_store = ArtifactStore(Path(frozen_dir) / RUNS_DIRNAME / "store")
    cache: dict[str, Any] = {}

    def result_of(run: Mapping[str, str]) -> Any:
        if run["run_id"] not in cache:
            cache[run["run_id"]] = json.loads(frozen_store.read(run["results_path"]))
        return cache[run["run_id"]]

    stamp = created_at or datetime.now(UTC)
    scratch = _scratch(target)
    engine = create_engine(f"sqlite:///{(scratch / 'validation.sqlite').as_posix()}")
    try:
        Base.metadata.create_all(engine)
        store = ArtifactStore(scratch / "store")
        with Session(engine) as session:
            for entry in frozen["runs"]:
                m = by_variant[entry["variant"]]
                if (m["outage_run_id"], m["no_outage_run_id"]) != (entry["outage"]["run_id"], entry["no_outage"]["run_id"]):
                    raise RegenerateError(f"{entry['variant']}: the bundle and the frozen record name different runs")
                results = build_results(
                    inputs, variant=entry["variant"], kind=entry["kind"], description=entry["description"],
                    ground_stop=entry["ground_stop"], rate_table=entry["rate_table"],
                    outage_run_id=entry["outage"]["run_id"], no_outage_run_id=entry["no_outage"]["run_id"],
                    base=result_of(entry["no_outage"]), outage=result_of(entry["outage"]),
                )  # fmt: skip
                content = canonical_json(results)
                sha = _sha(content)
                if sha != m["results_sha256"]:
                    raise RegenerateError(f"{entry['variant']}: results SHA-256 {sha} differs from the bundle manifest {m['results_sha256']}")
                rid = m["validation_record_id"]
                session.add(
                    ValidationRecord(
                        id=rid, variant=entry["variant"], outage_run_id=m["outage_run_id"], no_outage_run_id=m["no_outage_run_id"],
                        control_day_decisions=inputs.decisions, metric_definitions=definitions,
                        results_path=store.write_once(f"validation/{rid}/results.json", content), results_sha256=sha,
                        config_sha256=inputs.config_sha256, created_at=stamp,
                    )
                )  # fmt: skip
            session.commit()
        engine.dispose()
        check_bundle(load_records(scratch), bundle_dir)
        os.replace(scratch, target)
    except BaseException:
        engine.dispose()
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    return {"action": "regenerated", "records": len(by_variant)}


def regenerate(
    *,
    frozen_dir: Path = FROZEN_DIR,
    config_path: Path = CONFIG_PATH,
    normalized_dir: Path = NORMALIZED_DIR,
    bundle_dir: Path = BUNDLE_DIR,
    validation_dir: Path = VALIDATION_DIR,
) -> dict[str, Any]:
    runs = regenerate_runs(frozen_dir=frozen_dir, config_path=config_path, normalized_dir=normalized_dir)
    validation = regenerate_validation(
        frozen_dir=frozen_dir, config_path=config_path, normalized_dir=normalized_dir, bundle_dir=bundle_dir,
        validation_dir=validation_dir,
    )  # fmt: skip
    return {"runs": runs, "validation": validation}


def main() -> int:
    try:
        done = regenerate()
    except (RegenerateError, ValidationRunError, ExportError, StoreError, ReplayError) as error:
        print(f"regenerate failed: {error}", file=sys.stderr)
        return 1
    runs, validation = done["runs"], done["validation"]
    for note in runs["notes"]:
        print(f"note: {note}")
    print(f"data/frozen/runs/: {runs['action']}, {runs['runs']} runs, every result SHA-256 equal to {FROZEN_RECORD_PATH.name}")
    print(f"data/validation/: {validation['action']}, {validation['records']} records, every results file equal to results/validation_2023/manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
