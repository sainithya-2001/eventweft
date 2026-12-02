"""ValidationRecord storage and the run against the frozen runs (task 12.4).

The integration tests run the whole validation into a temporary directory, so they need `data/frozen/runs/`
(regenerable from the frozen record) and the normalized data. They check structure and identities only. They do not
read any value as a finding.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.orm import Session

from eventweft.config import load_config
from eventweft.ingest.bts import read_day
from eventweft.runs.records import Base, ImmutableRecordError, ValidationRecord
from eventweft.runs.store import ArtifactStore
from eventweft.validation.flights import flights_from_frame
from eventweft.validation.run import (
    FROZEN_DIR,
    NORMALIZED_DIR,
    ValidationRunError,
    run_validation,
    verify_frozen_runs,
)

pytestmark = pytest.mark.validation

EXPECTED_VARIANTS = ["baseline", "rate_p90", "rate_p99", "rate_peak", "ground_stop_S2", "staggered_ewr_atl"]
HAVE_FROZEN_RUNS = (FROZEN_DIR / "runs" / "runs.sqlite").exists() and (FROZEN_DIR / "baseline_2023.json").exists()
needs_frozen = pytest.mark.skipif(not HAVE_FROZEN_RUNS, reason="data/frozen/runs/ is not present; regenerate it from the frozen record")


# --- verifying the frozen runs -------------------------------------------------------------------------------

def fake_frozen(tmp_path: Path, content: bytes = b"{}") -> Path:
    store = ArtifactStore(tmp_path / "runs" / "store")
    path = store.write_result("r1", content)
    run = {"scenario_id": "s", "run_id": "r1", "results_path": path, "result_sha256": hashlib.sha256(b"{}").hexdigest()}
    record = {"config_hash": "x", "runs": [{"variant": "baseline", "outage": run, "no_outage": run}]}
    (tmp_path / "baseline_2023.json").write_text(json.dumps(record), encoding="utf-8")
    return tmp_path


def test_a_matching_result_is_accepted(tmp_path: Path) -> None:
    assert verify_frozen_runs(fake_frozen(tmp_path))["config_hash"] == "x"


def test_a_changed_result_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationRunError, match="SHA-256 differs"):
        verify_frozen_runs(fake_frozen(tmp_path, b'{"a":1}'))


def test_a_missing_result_is_refused_with_the_regeneration_hint(tmp_path: Path) -> None:
    root = fake_frozen(tmp_path)
    (root / "runs" / "store" / "runs" / "r1" / "result.json").unlink()
    with pytest.raises(ValidationRunError, match="Regenerate"):
        verify_frozen_runs(root)


def test_no_frozen_record_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationRunError, match="no frozen record"):
        verify_frozen_runs(tmp_path)


# --- the table is immutable -------------------------------------------------------------------------------------

def make_row(rid: str = "v1") -> ValidationRecord:
    return ValidationRecord(
        id=rid, variant="baseline", outage_run_id="o", no_outage_run_id="n", control_day_decisions=[{"day": "2023-01-18"}],
        metric_definitions={"D": "x"}, results_path="validation/v1/results.json", results_sha256="0" * 64,
        config_sha256="1" * 64, created_at=datetime(2026, 12, 2, tzinfo=UTC),
    )  # fmt: skip


def test_a_stored_validation_record_cannot_be_changed_or_deleted() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(make_row())
        s.commit()
        row = s.get(ValidationRecord, "v1")
        assert row is not None and row.created_at.tzinfo is not None
        row.variant = "other"
        with pytest.raises(ImmutableRecordError):
            s.flush()
        s.rollback()
        s.delete(s.get(ValidationRecord, "v1"))
        with pytest.raises(ImmutableRecordError):
            s.flush()
        s.rollback()
        with pytest.raises(ImmutableRecordError):
            s.execute(update(ValidationRecord).values(variant="x"))
        with pytest.raises(ImmutableRecordError):
            s.execute(delete(ValidationRecord))
        assert s.get(ValidationRecord, "v1").variant == "baseline"  # type: ignore[union-attr]
    engine.dispose()


# --- the whole run ----------------------------------------------------------------------------------------------------

def tree_state(root: Path) -> dict[str, tuple[int, int]]:
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    if not HAVE_FROZEN_RUNS:
        pytest.skip("data/frozen/runs/ is not present")
    out = tmp_path_factory.mktemp("validation")
    before = tree_state(FROZEN_DIR)
    written = run_validation(out_dir=out, created_at=datetime(2026, 12, 2, tzinfo=UTC))
    again = run_validation(out_dir=out, created_at=datetime(2026, 12, 3, tzinfo=UTC))
    after = tree_state(FROZEN_DIR)
    engine = create_engine(f"sqlite:///{(out / 'validation.sqlite').as_posix()}")
    with Session(engine) as s:
        rows = {r.variant: r for r in s.scalars(select(ValidationRecord))}
        s.expunge_all()
    store = ArtifactStore(out / "store")
    results = {v: json.loads(store.read(r.results_path)) for v, r in rows.items()}
    engine.dispose()
    return {"written": written, "again": again, "rows": rows, "results": results, "store": store, "before": before, "after": after}


@needs_frozen
@pytest.mark.slow
def test_one_record_per_variant_and_a_rerun_adds_nothing(run: dict[str, Any]) -> None:
    assert [w["variant"] for w in run["written"]] == EXPECTED_VARIANTS
    assert run["again"] == run["written"]  # same ids, same hashes
    assert sorted(run["rows"]) == sorted(EXPECTED_VARIANTS)


@needs_frozen
@pytest.mark.slow
def test_nothing_under_data_frozen_is_written(run: dict[str, Any]) -> None:
    assert run["before"] == run["after"]


@needs_frozen
@pytest.mark.slow
def test_each_record_links_its_runs_the_control_days_and_the_results_file(run: dict[str, Any]) -> None:
    frozen = json.loads((FROZEN_DIR / "baseline_2023.json").read_text(encoding="utf-8"))
    by_variant = {e["variant"]: e for e in frozen["runs"]}
    cfg_decisions = {d.day.isoformat(): d.decision for d in load_config().days.control_day_decisions}
    for variant, row in run["rows"].items():
        entry = by_variant[variant]
        assert (row.outage_run_id, row.no_outage_run_id) == (entry["outage"]["run_id"], entry["no_outage"]["run_id"])
        assert row.config_sha256 == frozen["config_hash"]
        assert hashlib.sha256(run["store"].read(row.results_path)).hexdigest() == row.results_sha256
        assert {d["day"]: d["decision"] for d in row.control_day_decisions} == cfg_decisions
        assert row.metric_definitions["D"].startswith("incident day minus")
        res = run["results"][variant]
        assert res["control_days"]["used"] == ["2023-01-18", "2023-01-25", "2023-02-08", "2023-02-15"]  # excluded days are not read


@needs_frozen
@pytest.mark.slow
def test_every_flight_is_in_exactly_one_airport_hour_on_every_day(run: dict[str, Any]) -> None:
    res = run["results"]["baseline"]["position_variants"]["included"]
    rows = {d: len(read_day(NORMALIZED_DIR, d)[0]) for d in ["2023-01-11", "2023-01-18", "2023-01-25", "2023-02-08", "2023-02-15"]}
    inc = sum(h["counts"]["incident"][0] for h in res["airport_hours"])
    assert inc == rows["2023-01-11"] == sum(h["counts"]["incident"][0] for h in res["network"]["hours"])
    for day in ("2023-01-18", "2023-01-25", "2023-02-08", "2023-02-15"):
        assert sum(h["counts"]["controls"][day][0] for h in res["airport_hours"]) == rows[day]
    for h in res["airport_hours"]:
        c = h["counts"]["incident"]
        assert c[0] == c[1] + c[2] and c[2] == c[3] + c[4] + c[5]


@needs_frozen
@pytest.mark.slow
def test_the_position_variants_share_denominators_and_counts(run: dict[str, Any]) -> None:
    blocks = run["results"]["baseline"]["position_variants"]
    a, b = blocks["included"]["network"]["summary"]["totals"], blocks["excluded"]["network"]["summary"]["totals"]
    assert a["counts"]["incident"] == b["counts"]["incident"] and a["counts"]["controls"] == b["counts"]["controls"]
    assert a["counts"]["removed_by_position_variant"]["incident"] == 0
    assert b["counts"]["removed_by_position_variant"]["incident"] > 0


@needs_frozen
@pytest.mark.slow
def test_total_m_equals_the_sum_over_the_eligible_flights_of_the_stored_runs(run: dict[str, Any]) -> None:
    frozen = json.loads((FROZEN_DIR / "baseline_2023.json").read_text(encoding="utf-8"))
    entry = next(e for e in frozen["runs"] if e["variant"] == "baseline")
    store = ArtifactStore(FROZEN_DIR / "runs" / "store")
    base = {a["activity_id"]: a for a in json.loads(store.read(entry["no_outage"]["results_path"]))["activities"]}
    out = {a["activity_id"]: a for a in json.loads(store.read(entry["outage"]["results_path"]))["activities"]}
    frame = read_day(NORMALIZED_DIR, "2023-01-11")[0]
    eligible = [f.flight_id for f in flights_from_frame(frame, load_config().days.incident) if f.eligible]

    def delay(a: dict[str, Any]) -> int:
        return max(0, a["sim_start"] - a["scheduled_start"])

    seconds = sum(delay(out[i]) - delay(base[i]) for i in eligible)
    res = run["results"]["baseline"]
    total_m = sum(h["total_excess_departure_delay_minutes"]["M"] for h in res["position_variants"]["included"]["network"]["hours"])
    assert abs(total_m - seconds / 60) < 1e-6
    parts = sum(sum(r["m"].values()) for r in res["modelled_delay_components"]["rows"])
    assert parts == seconds  # the four components add up to the modelled effect


@needs_frozen
@pytest.mark.slow
def test_the_hourly_series_reaches_back_before_the_window(run: dict[str, Any]) -> None:
    hours = run["results"]["baseline"]["position_variants"]["included"]["network"]["hours"]
    assert any(not h["in_window"] and h["hour_utc"] < "2023-01-11T12:00:00Z" for h in hours)
    assert {h["hour_utc"] for h in hours if h["in_window"]} == {f"2023-01-{d}T{t:02d}:00:00Z" for d, t in
        [("11", x) for x in range(12, 24)] + [("12", x) for x in range(0, 4)]}  # fmt: skip


@needs_frozen
@pytest.mark.slow
def test_the_two_panels_are_separate_sections_with_their_labels(run: dict[str, Any]) -> None:
    res = run["results"]["baseline"]
    assert res["observed_delay_cause_diagnostic"]["label"] == "observed" and res["modelled_delay_components"]["label"] == "modelled"
    assert "not causal proof" in res["observed_delay_cause_diagnostic"]["title"]
    text = json.dumps(res["modelled_delay_components"])
    assert "CarrierDelay" not in text and "NASDelay" not in text  # nothing from the observed panel in the modelled one


@needs_frozen
@pytest.mark.slow
def test_variants_differ_only_in_what_the_model_changed(run: dict[str, Any]) -> None:
    base = run["results"]["baseline"]["position_variants"]["included"]["network"]["summary"]["totals"]
    for variant in EXPECTED_VARIANTS[1:]:
        other = run["results"][variant]["position_variants"]["included"]["network"]["summary"]["totals"]
        for name in ("excess_departure_delay_minutes_per_scheduled_departure", "total_excess_departure_delay_minutes"):
            assert other[name]["observed"] == base[name]["observed"]  # the observed side does not depend on the variant
            assert other[name]["D"] == base[name]["D"]
        assert other["counts"] == base["counts"]
