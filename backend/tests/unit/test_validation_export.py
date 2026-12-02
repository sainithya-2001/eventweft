"""The committed results bundle (`results/validation_2023/`) and its regeneration from the ValidationRecords."""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from fractions import Fraction as Fr
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eventweft.runs.records import Base, ValidationRecord
from eventweft.runs.serialization import canonical_json
from eventweft.runs.store import ArtifactStore
from eventweft.validation.export import (
    BUNDLE_DIR,
    VALIDATION_DIR,
    ExportError,
    build_bundle,
    export_bundle,
    load_records,
    verify_manifest,
)
from eventweft.validation.metrics import Flight, Modelled, Validation, tabulate
from eventweft.validation.report import variant_block
from eventweft.validation.summary import NOT_RECOVERED, recovery_text

pytestmark = pytest.mark.validation

H12, H13, H14 = (datetime(2023, 1, 11, h, tzinfo=UTC) for h in (12, 13, 14))


def small_validation() -> Validation:
    inc = [Flight("a", "AAA", 7, H12, False, False, 600, False, Modelled(0, 300)), Flight("b", "BBB", 8, H13, True, False, None)]
    ctrl = [Flight("c", "AAA", 7, H12, False, False, 120), Flight("d", "BBB", 8, H13, False, False, 60)]
    hour_of = {f.key: f.hour for f in [*inc, *ctrl]}
    return Validation(tabulate(inc, incident=True), {"C1": tabulate(ctrl)}, hour_of, Fr(1), Fr(1))


def results_doc(variant: str) -> dict[str, Any]:
    block = variant_block(small_validation(), start=H13, end=H14, t0=H13, theta_raw=Fr(1), theta_norm=Fr(1),
                          reporting_rule="top_1_by_incident_day_scheduled_departures")  # fmt: skip
    return {
        "variant": variant, "kind": "baseline", "description": f"the {variant} variant", "rate_table": "p95",
        "ground_stop": {"windows": []}, "t0_utc": "2023-01-11T12:15:00Z",
        "summary_window_utc": {"start": "2023-01-11T13:00:00Z", "end": "2023-01-11T14:00:00Z"},
        "thresholds": {"recovery_raw_min_per_hour": 1.0}, "control_days": {"used": ["C1"], "decisions": []},
        "position_variants": {"included": copy.deepcopy(block), "excluded": copy.deepcopy(block)},
    }  # fmt: skip


def make_records(root: Path, docs: dict[str, dict[str, Any]], config_sha: str = "c" * 64) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{(root / 'validation.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    store = ArtifactStore(root / "store")
    with Session(engine) as s:
        for variant, doc in docs.items():
            content = canonical_json(doc)
            rid = f"id-{variant}"
            path = store.write_once(f"validation/{rid}/results.json", content)
            s.add(ValidationRecord(
                id=rid, variant=variant, outage_run_id=f"out-{variant}", no_outage_run_id=f"base-{variant}",
                control_day_decisions=[], metric_definitions={}, results_path=path,
                results_sha256=hashlib.sha256(content).hexdigest(), config_sha256=config_sha,
                created_at=datetime(2026, 12, 2, tzinfo=UTC),
            ))  # fmt: skip
        s.commit()
    engine.dispose()
    return root


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def records_dir(tmp_path: Path) -> Path:
    recovered = results_doc("rate_p90")
    recovered["position_variants"]["included"]["network"]["summary"]["recovery_hour_utc"]["D_raw"] = "2023-01-11T15:00:00Z"
    return make_records(tmp_path / "validation", {"baseline": results_doc("baseline"), "rate_p90": recovered})


# --- regeneration ---------------------------------------------------------------------------------------------

def test_the_bundle_regenerates_byte_identically_from_the_records(records_dir: Path, tmp_path: Path) -> None:
    export_bundle(records_dir, tmp_path / "a")
    export_bundle(records_dir, tmp_path / "b")
    assert tree(tmp_path / "a") == tree(tmp_path / "b")
    assert tree(tmp_path / "a") == build_bundle(load_records(records_dir))  # what is written is what was built


def test_the_files_are_clean_text(records_dir: Path, tmp_path: Path) -> None:
    files = export_bundle(records_dir, tmp_path / "a")
    assert all(b"\r" not in content for content in files.values())
    assert files[".gitattributes"] == b"* -text\n"  # git must not change line ends under the hashes
    assert sorted(files) == sorted([
        ".gitattributes", "README.md", "manifest.json",
        *(f"{v}/{n}" for v in ("baseline", "rate_p90") for n in ("hourly_network.csv", "window_totals.json", "airports_window.csv")),
    ])  # fmt: skip


# --- the manifest ties files to records ----------------------------------------------------------------------

def test_the_manifest_ties_each_variant_to_its_record_and_runs(records_dir: Path, tmp_path: Path) -> None:
    export_bundle(records_dir, tmp_path / "a")
    manifest = json.loads((tmp_path / "a" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["config_sha256"] == "c" * 64 and manifest["hash_algorithm"] == "sha256"
    assert [e["variant"] for e in manifest["records"]] == ["baseline", "rate_p90"]  # the baseline first
    base = manifest["records"][0]
    assert (base["validation_record_id"], base["outage_run_id"], base["no_outage_run_id"]) == ("id-baseline", "out-baseline", "base-baseline")
    stored = (records_dir / "store" / "validation" / "id-baseline" / "results.json").read_bytes()
    assert base["results_sha256"] == hashlib.sha256(stored).hexdigest()
    assert set(base["files"]) == {"hourly_network.csv", "window_totals.json", "airports_window.csv"}
    assert verify_manifest(tmp_path / "a") == []


def test_a_changed_or_extra_file_breaks_the_manifest(records_dir: Path, tmp_path: Path) -> None:
    export_bundle(records_dir, tmp_path / "a")
    (tmp_path / "a" / "baseline" / "hourly_network.csv").write_bytes(b"x\n")
    (tmp_path / "a" / "extra.txt").write_bytes(b"x\n")
    assert verify_manifest(tmp_path / "a") == ["baseline/hourly_network.csv", "unlisted file extra.txt"]


def test_a_results_file_that_differs_from_its_record_is_refused(records_dir: Path) -> None:
    (records_dir / "store" / "validation" / "id-baseline" / "results.json").write_bytes(b"{}")
    with pytest.raises(ExportError, match="SHA-256"):
        load_records(records_dir)


def test_records_from_different_configs_are_refused(tmp_path: Path) -> None:
    root = make_records(tmp_path / "v", {"baseline": results_doc("baseline")})
    other = make_records(tmp_path / "w", {"rate_p90": results_doc("rate_p90")}, config_sha="d" * 64)
    a, b = load_records(root), load_records(other)
    with pytest.raises(ExportError, match="different configs"):
        build_bundle([*a, *b])


def test_no_records_is_an_error(tmp_path: Path) -> None:
    root = make_records(tmp_path / "v", {})
    with pytest.raises(ExportError, match="no ValidationRecords"):
        load_records(root)
    with pytest.raises(ExportError, match="no validation database"):
        load_records(tmp_path / "nowhere")


# --- what is shown -------------------------------------------------------------------------------------------------

def test_a_recovery_that_never_happened_is_not_shown_as_null(records_dir: Path, tmp_path: Path) -> None:
    files = export_bundle(records_dir, tmp_path / "a")
    base = json.loads(files["baseline/window_totals.json"])
    recovery = base["position_unknown_included"]["recovery_hour_utc"]
    assert set(recovery.values()) == {NOT_RECOVERED} and NOT_RECOVERED == "not recovered within summary window"
    assert b"null" not in json.dumps(recovery).encode() and base["not_recovered_text"] == NOT_RECOVERED
    p90 = json.loads(files["rate_p90/window_totals.json"])["position_unknown_included"]["recovery_hour_utc"]
    assert p90["D_raw"] == "2023-01-11T15:00:00Z" and p90["M_raw"] == NOT_RECOVERED  # a real hour stays an hour
    assert recovery_text(None) == NOT_RECOVERED and recovery_text(H13) == "2023-01-11T13:00:00Z"


def test_the_hourly_csv_by_hand(records_dir: Path, tmp_path: Path) -> None:
    files = export_bundle(records_dir, tmp_path / "a")
    lines = files["baseline/hourly_network.csv"].decode().splitlines()
    header = lines[0].split(",")
    assert header[:9] == ["position_unknown", "hour_utc", "in_window", "incident_scheduled", "incident_cancelled",
                          "incident_operated", "incident_diverted", "incident_missing", "incident_eligible"]  # fmt: skip
    assert "raw_min_control_min" in header and "per_departure_min_D" in header
    rows = [dict(zip(header, line.split(","), strict=True)) for line in lines[1:]]
    assert [(r["position_unknown"], r["hour_utc"], r["in_window"]) for r in rows] == [
        ("included", "2023-01-11T12:00:00Z", "false"), ("included", "2023-01-11T13:00:00Z", "true"),
        ("excluded", "2023-01-11T12:00:00Z", "false"), ("excluded", "2023-01-11T13:00:00Z", "true"),
    ]  # the hour before the window is kept
    h12 = rows[0]
    assert h12["raw_min_observed"] == "10.0" and h12["raw_min_control_mean"] == "2.0" and h12["raw_min_D"] == "8.0"  # 600 s and 120 s
    assert h12["raw_min_M"] == "5.0" and h12["raw_min_E"] == "-3.0" and h12["raw_min_R"] == "3.0"
    assert h12["raw_min_percentage_error"] == "-0.375"  # E / D = -3 / 8, and 8 > 1
    h13 = rows[1]  # the incident flight was cancelled, so there is no numerator
    assert h13["incident_scheduled"] == "1" and h13["incident_cancelled"] == "1" and h13["raw_min_observed"] == "0.0"


def test_an_undefined_value_is_an_empty_cell(records_dir: Path, tmp_path: Path) -> None:
    files = export_bundle(records_dir, tmp_path / "a")
    airports = files["baseline/airports_window.csv"].decode().splitlines()
    header = airports[0].split(",")
    row = dict(zip(header, airports[1].split(","), strict=True))
    assert row["airport"] == "BBB" and row["position_unknown"] == "included"
    assert row["per_departure_min_percentage_error"] == ""  # |D| is not above the minimum: null, never 0
    assert row["incident_scheduled"] == "1" and row["incident_cancelled"] == "1"


def test_window_totals_carry_the_six_counts_for_the_incident_and_each_control_day(records_dir: Path, tmp_path: Path) -> None:
    files = export_bundle(records_dir, tmp_path / "a")
    doc = json.loads(files["baseline/window_totals.json"])
    counts = doc["position_unknown_included"]["network_window_totals"]["counts"]
    assert doc["cohort_count_names"] == counts["names"] == ["scheduled", "cancelled", "operated", "diverted", "missing", "eligible"]
    assert counts["incident"] == [1, 1, 0, 0, 0, 0] and counts["controls"] == {"C1": [1, 0, 1, 0, 0, 1]}
    assert doc["validation_record_id"] == "id-baseline" and doc["control_days"]["used"] == ["C1"]


# --- the committed bundle -------------------------------------------------------------------------------------------

@pytest.mark.skipif(not (BUNDLE_DIR / "manifest.json").exists(), reason="no bundle committed yet")
def test_the_committed_bundle_matches_its_manifest() -> None:
    assert verify_manifest(BUNDLE_DIR) == []
    manifest = json.loads((BUNDLE_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert [e["variant"] for e in manifest["records"]] == [
        "baseline", "ground_stop_S2", "rate_p90", "rate_p99", "rate_peak", "staggered_ewr_atl",
    ]  # fmt: skip
    for text in BUNDLE_DIR.rglob("*.json"):
        assert "null" not in json.dumps(json.loads(text.read_text(encoding="utf-8")).get("position_unknown_included", {}).get("recovery_hour_utc", {}))


@pytest.mark.slow
@pytest.mark.skipif(
    not (BUNDLE_DIR / "manifest.json").exists() or not (VALIDATION_DIR / "validation.sqlite").exists(),
    reason="needs the committed bundle and data/validation/",
)
def test_the_committed_bundle_regenerates_byte_identically_from_the_real_records(tmp_path: Path) -> None:
    export_bundle(VALIDATION_DIR, tmp_path / "again")
    assert tree(tmp_path / "again") == tree(BUNDLE_DIR)
