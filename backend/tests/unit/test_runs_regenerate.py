"""`python -m eventweft.runs.regenerate`: rebuild the frozen runs and the validation records from the committed record.

The quick tests check what is refused before anything runs. The slow ones rebuild everything into a temporary directory
and require the record's result SHA-256s, the bundle manifest's results SHA-256s and the committed bundle bytes. Every
test also requires that the config, the frozen record and the bundle are left byte for byte as they were.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eventweft.config import CONFIG_PATH, FROZEN_RECORD_PATH
from eventweft.runs.records import RunRecord, Scenario, ValidationRecord
from eventweft.runs.regenerate import (
    NORMALIZED_DIR,
    SCRATCH_SUFFIX,
    VALIDATION_DIR,
    RegenerateError,
    check_bundle,
    check_inputs,
    regenerate_runs,
    regenerate_validation,
)
from eventweft.validation.export import BUNDLE_DIR, load_records
from eventweft.validation.run import verify_frozen_runs

pytestmark = pytest.mark.runs

RECORD: dict[str, Any] = json.loads(FROZEN_RECORD_PATH.read_bytes())
MANIFEST: dict[str, Any] = json.loads((BUNDLE_DIR / "manifest.json").read_bytes())


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): _sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture(autouse=True)
def committed_files_untouched() -> Any:
    """The config, the frozen record and the bundle are read-only inputs."""
    before = (_sha(CONFIG_PATH), _sha(FROZEN_RECORD_PATH), _tree(BUNDLE_DIR))
    yield
    assert (_sha(CONFIG_PATH), _sha(FROZEN_RECORD_PATH), _tree(BUNDLE_DIR)) == before


def frozen_copy(tmp_path: Path, change: dict[str, Any] | None = None) -> Path:
    """A frozen directory holding only the record (optionally changed), as in a fresh clone."""
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    record = {**RECORD, **(change or {})}
    target = frozen / FROZEN_RECORD_PATH.name
    if change is None:
        shutil.copyfile(FROZEN_RECORD_PATH, target)
    else:
        target.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return frozen


def normalized_copy(tmp_path: Path) -> Path:
    out = tmp_path / "normalized"
    shutil.copytree(NORMALIZED_DIR, out)
    return out


# --- refused before anything runs --------------------------------------------------------------------------------


def test_the_committed_inputs_match_the_frozen_record() -> None:
    check_inputs(RECORD)


def test_a_config_that_differs_from_the_record_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    frozen = frozen_copy(tmp_path, {"config_hash": "0" * 64})
    before = _tree(frozen)
    with pytest.raises(RegenerateError, match="config hash .* differs from the frozen record"):
        regenerate_runs(frozen_dir=frozen)
    assert _tree(frozen) == before  # no runs/, no scratch directory, the record unchanged


def test_another_engine_version_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RegenerateError, match="frozen with engine 0.0.0"):
        regenerate_runs(frozen_dir=frozen_copy(tmp_path, {"engine_version": "0.0.0"}))
    assert not (tmp_path / "frozen" / "runs").exists()


def test_a_changed_normalized_file_is_refused(tmp_path: Path) -> None:
    normalized = normalized_copy(tmp_path)
    day = normalized / f"{RECORD['selected_ground_stop']['start_utc'][:10]}.parquet"
    day.write_bytes(day.read_bytes() + b"\0")
    with pytest.raises(RegenerateError, match=f"normalized/{day.name}: SHA-256 .* differs"):
        check_inputs(RECORD, normalized_dir=normalized)


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n"])
def test_a_json_file_with_other_line_ends_is_accepted_and_reported(tmp_path: Path, line_end: bytes) -> None:
    """Every normalized JSON file rewritten with one kind of line end: a note for exactly the files whose bytes then
    differ from the frozen record, whichever files those are on this checkout."""
    normalized = normalized_copy(tmp_path)
    for path in sorted(normalized.glob("*.json")):
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", line_end))
    expected = [
        f"{name}: matches the frozen record after line-end normalization"
        for name, sha in sorted(RECORD["dataset_sha256s"].items())
        if name.startswith("normalized/") and name.endswith(".json") and _sha(normalized / name.removeprefix("normalized/")) != sha
    ]
    assert check_inputs(RECORD, normalized_dir=normalized) == expected
    # The record holds both kinds (manifest.json was hashed with CRLF line ends, data_quality.json with LF), so each
    # rewrite leaves at least one file differing and the acceptance path is exercised every time.
    assert expected


def test_a_bundle_that_differs_from_its_records_is_refused(tmp_path: Path) -> None:
    if not (VALIDATION_DIR / "validation.sqlite").is_file():
        pytest.skip("data/validation/ is not present")
    bundle = tmp_path / "bundle"
    shutil.copytree(BUNDLE_DIR, bundle)
    check_bundle(load_records(VALIDATION_DIR), bundle)
    totals = bundle / "baseline" / "window_totals.json"
    totals.write_bytes(totals.read_bytes().replace(b'"baseline"', b'"Baseline"', 1))
    with pytest.raises(RegenerateError, match="baseline/window_totals.json"):
        check_bundle(load_records(VALIDATION_DIR), bundle)


# --- the whole regeneration ----------------------------------------------------------------------------------------


@pytest.mark.slow
def test_a_fresh_checkout_regenerates_the_runs_and_the_validation_records_exactly(tmp_path: Path) -> None:
    frozen = frozen_copy(tmp_path)
    runs = regenerate_runs(frozen_dir=frozen)
    assert runs["action"] == "regenerated" and runs["runs"] == 10
    assert not (frozen / f"runs{SCRATCH_SUFFIX}").exists()
    verify_frozen_runs(frozen)  # every stored result hashes to the record
    engine = create_engine(f"sqlite:///{(frozen / 'runs' / 'runs.sqlite').as_posix()}")
    with Session(engine) as session:
        run_ids = set(session.scalars(select(RunRecord.id)))
        scenario_ids = set(session.scalars(select(Scenario.id)))
        stored = {r.id: r for r in session.scalars(select(RunRecord))}
        assert all(r.dataset_sha256s == RECORD["dataset_sha256s"] and r.config_sha256 == RECORD["config_hash"] for r in stored.values())
    engine.dispose()
    assert run_ids == {e[s]["run_id"] for e in RECORD["runs"] for s in ("outage", "no_outage")}
    assert scenario_ids == {e[s]["scenario_id"] for e in RECORD["runs"] for s in ("outage", "no_outage")}
    assert regenerate_runs(frozen_dir=frozen)["action"] == "verified existing"  # a second call checks and leaves it

    validation = tmp_path / "validation"
    done = regenerate_validation(frozen_dir=frozen, validation_dir=validation)
    assert done == {"action": "regenerated", "records": len(MANIFEST["records"])}
    assert not (tmp_path / f"validation{SCRATCH_SUFFIX}").exists()
    records = load_records(validation)
    assert {r.id: r.results_sha256 for r, _ in records} == {m["validation_record_id"]: m["results_sha256"] for m in MANIFEST["records"]}
    check_bundle(records, BUNDLE_DIR)
    assert regenerate_validation(frozen_dir=frozen, validation_dir=validation)["action"] == "verified existing"
    assert all(isinstance(r, ValidationRecord) for r, _ in records)


@pytest.mark.slow
def test_a_result_that_differs_from_the_record_fails_and_leaves_nothing(tmp_path: Path) -> None:
    runs = json.loads(json.dumps(RECORD["runs"]))
    runs[-1]["outage"]["result_sha256"] = "0" * 64
    frozen = frozen_copy(tmp_path, {"runs": runs})
    with pytest.raises(RegenerateError, match=f"{runs[-1]['variant']}/outage: result SHA-256 .* differs from the frozen record"):
        regenerate_runs(frozen_dir=frozen)
    assert sorted(p.name for p in frozen.iterdir()) == [FROZEN_RECORD_PATH.name]
