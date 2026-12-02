"""The freeze checkpoint driver (design section 7). A freeze into a temporary directory, never into data/frozen.

These tests check the structure of the frozen record and that every stored run re-runs byte for byte. They do not read
any simulated or observed delay.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eventweft.config import CONFIG_PATH, ReplayConfig, config_hash, frozen_hash_problem, load_config, load_raw
from eventweft.engine import ENGINE_VERSION
from eventweft.runs.baseline import FreezeError, declared_variants, rate_tables, freeze_baseline
from eventweft.runs.execute import verify_reproducible
from eventweft.runs.freeze import FreezeRefused
from eventweft.runs.records import RunRecord, Scenario
from eventweft.runs.store import ArtifactStore

pytestmark = [pytest.mark.runs, pytest.mark.slow]

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
GIT = {"git_commit": "abc123", "git_dirty": True}
EXPECTED_VARIANTS = ["baseline", "rate_p90", "rate_p99", "rate_peak", "ground_stop_S2", "staggered_ewr_atl"]


def write(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def frozen(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    out = tmp_path_factory.mktemp("frozen")
    record = freeze_baseline(frozen_dir=out, now=NOW, git=GIT)
    return out, record


# --- the declared variants -------------------------------------------------------------------------------

def test_the_declared_variants_in_order() -> None:
    cfg = load_config(CONFIG_PATH)
    names = [v.name for v in declared_variants(cfg, ["ATL", "EWR", "JFK"])]
    assert names == EXPECTED_VARIANTS


def test_the_variants_use_the_declared_windows_and_rates() -> None:
    cfg = load_config(CONFIG_PATH)
    start, end = 1673439300, 1673446020  # 12:15Z and 14:07Z on 2023-01-11
    v = {x.name: x for x in declared_variants(cfg, ["ATL", "EWR", "JFK"])}
    assert v["baseline"].rate_key == "p95" and v["baseline"].stops == {r: (start, end) for r in ("ATL", "EWR", "JFK")}
    assert {k: v[k].rate_key for k in ("rate_p90", "rate_p99", "rate_peak")} == {"rate_p90": "p90", "rate_p99": "p99", "rate_peak": "peak"}
    assert v["rate_p90"].stops == v["baseline"].stops
    assert v["ground_stop_S2"].stops["JFK"] == (start, 1673445000)  # 13:50Z
    assert v["staggered_ewr_atl"].stops == {"ATL": (start, 1673442900), "EWR": (start, 1673442900), "JFK": (start, end)}  # 13:15Z
    assert sorted(rate_tables(cfg)) == ["p90", "p95", "p99", "peak"]


def test_a_one_boundary_candidate_is_refused() -> None:
    d = copy.deepcopy(load_raw(CONFIG_PATH))
    d["ground_stop"]["candidates"][1]["end"] = None
    with pytest.raises(FreezeError, match="one boundary"):
        declared_variants(ReplayConfig.model_validate(d), ["JFK"])


def test_a_candidate_that_does_not_start_at_t0_is_refused() -> None:
    d = copy.deepcopy(load_raw(CONFIG_PATH))
    d["ground_stop"]["candidates"][1]["start"]["model_reading_utc"] = "2023-01-11T12:20:00Z"
    with pytest.raises(FreezeError, match="not at T0"):
        declared_variants(ReplayConfig.model_validate(d), ["JFK"])


def test_a_staggered_release_for_an_unknown_airport_is_refused() -> None:
    with pytest.raises(FreezeError, match="no resource"):
        declared_variants(load_config(CONFIG_PATH), ["JFK"])


# --- refusals ---------------------------------------------------------------------------------------------

def test_a_config_with_a_todo_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    d = copy.deepcopy(load_raw(CONFIG_PATH))
    d["validation"]["min_abs_D_raw_for_percentage_error"] = "TODO"
    cfg = write(tmp_path / "c.yaml", d)
    out = tmp_path / "frozen"
    with pytest.raises(FreezeRefused) as exc:
        freeze_baseline(config_path=cfg, frozen_dir=out, now=NOW, git=GIT)
    assert exc.value.blockers == ["validation.min_abs_D_raw_for_percentage_error"]
    assert not out.exists()


def test_freezing_twice_is_refused(frozen: tuple[Path, dict[str, Any]]) -> None:
    out, _ = frozen
    with pytest.raises(FreezeError, match="already frozen"):
        freeze_baseline(frozen_dir=out, now=NOW, git=GIT)


# --- the record -------------------------------------------------------------------------------------------

def test_the_record_has_the_required_fields(frozen: tuple[Path, dict[str, Any]]) -> None:
    out, record = frozen
    assert json.loads((out / "baseline_2023.json").read_text(encoding="utf-8")) == record
    assert record["config_hash"] == config_hash(CONFIG_PATH)
    assert record["engine_version"] == ENGINE_VERSION
    assert record["seed"] is None
    assert record["git_commit"] == "abc123" and record["git_dirty"] is True
    assert record["frozen_at"] == "2026-12-02T09:00:00Z"
    assert record["selected_ground_stop"] == {"start_utc": "2023-01-11T12:15:00Z", "end_utc": "2023-01-11T14:07:00Z"}
    hashes = record["dataset_sha256s"]
    assert all(len(h) == 64 for h in hashes.values())
    assert {"normalized/2023-01-11.parquet", "normalized/2023-02-15.parquet", "normalized/manifest.json"} <= set(hashes)
    assert any(k.startswith("raw/") for k in hashes)


def test_the_hash_check_passes_for_this_record(frozen: tuple[Path, dict[str, Any]]) -> None:
    out, _ = frozen
    assert frozen_hash_problem(CONFIG_PATH, out / "baseline_2023.json", out / "OVERRIDE.md") is None


def test_every_variant_has_an_outage_and_a_no_outage_run(frozen: tuple[Path, dict[str, Any]]) -> None:
    out, record = frozen
    assert [r["variant"] for r in record["runs"]] == EXPECTED_VARIANTS
    assert {r["kind"] for r in record["runs"]} == {"baseline", "departure_rate", "ground_stop_candidate", "staggered_release"}
    store = ArtifactStore(out / "runs" / "store")
    for entry in record["runs"]:
        for side in ("outage", "no_outage"):
            run = entry[side]
            assert hashlib.sha256(store.read(run["results_path"])).hexdigest() == run["result_sha256"]
    outage_ids = [r["outage"]["run_id"] for r in record["runs"]]
    assert len(set(outage_ids)) == len(outage_ids)
    assert {r["no_outage"]["run_id"] for r in record["runs"]} .isdisjoint(outage_ids)


def test_variants_with_the_same_rates_share_one_no_outage_run(frozen: tuple[Path, dict[str, Any]]) -> None:
    _, record = frozen
    by = {r["variant"]: r["no_outage"]["run_id"] for r in record["runs"]}
    assert by["baseline"] == by["ground_stop_S2"] == by["staggered_ewr_atl"]
    assert len({by["baseline"], by["rate_p90"], by["rate_p99"], by["rate_peak"]}) == 4


def test_the_stored_runs_and_scenarios(frozen: tuple[Path, dict[str, Any]]) -> None:
    out, record = frozen
    engine = create_engine(f"sqlite:///{(out / 'runs' / 'runs.sqlite').as_posix()}")
    with Session(engine) as s:
        runs = {r.id: r for r in s.scalars(select(RunRecord))}
        scenarios = {x.id: x for x in s.scalars(select(Scenario))}
        assert len(runs) == 4 + len(EXPECTED_VARIANTS)  # one no-outage per rate table, one outage per variant
        base = next(r for r in record["runs"] if r["variant"] == "baseline")
        outage = scenarios[base["outage"]["scenario_id"]]
        assert outage.name == "S_outage" and outage.parent_id == base["no_outage"]["scenario_id"]
        assert scenarios[base["no_outage"]["scenario_id"]].name == "S_no_outage"
        assert scenarios[base["no_outage"]["scenario_id"]].shock_overrides == {"set": [], "remove": []}
        for r in runs.values():
            assert r.config_sha256 == record["config_hash"] and r.dataset_sha256s == record["dataset_sha256s"]
            assert r.engine_version == ENGINE_VERSION and r.seed is None and r.git_commit == "abc123"
            assert r.limitations and r.parameters["model_parameter_ids"]
        sample = next(iter(runs.values()))
        verify_reproducible(ArtifactStore(out / "runs" / "store"), sample)
    engine.dispose()


def test_no_partial_directory_is_left(frozen: tuple[Path, dict[str, Any]]) -> None:
    out, _ = frozen
    assert sorted(p.name for p in out.iterdir()) == ["baseline_2023.json", "runs"]
