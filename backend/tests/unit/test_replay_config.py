"""Replay configuration schema, hashing, state, and freeze preconditions (task 2)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from eventweft.config import (
    CONFIG_PATH,
    ReplayConfig,
    canonical_yaml,
    config_hash,
    config_state,
    frozen_hash_problem,
    load_config,
    load_raw,
    override_is_valid,
)
from eventweft.runs.freeze import freeze_blockers, require_freezable

pytestmark = pytest.mark.config


def template() -> dict[str, Any]:
    return copy.deepcopy(load_raw(CONFIG_PATH))


def filled() -> dict[str, Any]:
    """A config with every freeze-blocking value set."""
    d = template()
    for c in d["ground_stop"]["candidates"]:
        c["source_id"] = "src-" + c["label"].split()[0].lower()
        for side in ("start", "end"):
            if c[side] is not None:
                c[side]["note"] = "reading note"
    for r in d["sensitivity_variants"]["staggered_release"]:
        r["note"] = "reading note"
    d["ground_stop"]["selected"].update(
        start_utc="2023-01-11T12:15:00Z", end_utc="2023-01-11T14:07:00Z", rationale="most precise end"
    )
    for dec in d["days"]["control_day_decisions"]:
        dec.update(decision="retained", reason="no weather or disruption")
    v = d["validation"]
    v["summary_window_utc"] = {"start_utc": "2023-01-11T11:00:00Z", "end_utc": "2023-01-11T23:00:00Z"}
    v["recovery_threshold_raw_min_per_hour"] = 100
    v["recovery_threshold_norm_min_per_departure"] = 0.5
    v["min_abs_D_raw_for_percentage_error"] = 50
    v["min_abs_D_norm_for_percentage_error"] = 0.25
    return d


def write(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


# --- 2.1 schema ------------------------------------------------------------

def test_committed_config_has_the_decided_values() -> None:
    cfg = load_config(CONFIG_PATH)
    w = cfg.validation.summary_window_utc
    assert not isinstance(w, str)
    assert w.start_utc.isoformat() == "2023-01-11T12:00:00+00:00" and w.end_utc.isoformat() == "2023-01-12T04:00:00+00:00"
    assert cfg.ground_stop.selected.classification == "assumed"
    v = cfg.validation
    assert (v.recovery_threshold_raw_min_per_hour, v.recovery_threshold_norm_min_per_departure) == (4000, 4.0)
    assert (v.min_abs_D_raw_for_percentage_error, v.min_abs_D_norm_for_percentage_error) == (8000, 8.0)
    decisions = {d.day.isoformat(): d.decision for d in cfg.days.control_day_decisions}
    assert decisions == {
        "2023-01-04": "excluded", "2023-01-18": "retained", "2023-01-25": "flagged",
        "2023-02-01": "excluded", "2023-02-08": "retained", "2023-02-15": "retained",
    }  # fmt: skip


def test_candidates_keep_wording_precision_and_note() -> None:
    cfg = load_config(CONFIG_PATH)
    first = cfg.ground_stop.candidates[0]
    assert first.label == "S1 Nolen testimony" and first.source_id == "faa-nolen-testimony-2023-02-15"
    assert first.start.wording == "at approximately 7:15 a.m. EST"  # type: ignore[union-attr]
    assert first.start.precision == "approximate"  # type: ignore[union-attr]
    assert first.start.note  # type: ignore[union-attr]
    assert first.start.model_reading_utc.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert first.end.precision == "exact_minute"  # type: ignore[union-attr]
    second = cfg.ground_stop.candidates[1]
    assert second.label == "S2 FAA statements" and second.source_id == "faa-notam-statements-2023-01-11"
    assert second.start.precision == second.end.precision == "approximate"  # type: ignore[union-attr]
    assert "ordered airlines to pause all domestic departures" in second.start.wording  # type: ignore[union-attr]
    assert "ground stop has been lifted" in second.end.wording  # type: ignore[union-attr]
    assert [c.label for c in cfg.ground_stop.candidates] == ["S1 Nolen testimony", "S2 FAA statements"]


def test_filled_config_validates() -> None:
    cfg = ReplayConfig.model_validate(filled())
    assert cfg.validation.recovery_threshold_raw_min_per_hour == 100


def test_no_hard_coded_ground_stop_duration() -> None:
    assert "duration" not in ReplayConfig.model_fields["ground_stop"].annotation.model_fields  # type: ignore[union-attr]
    d = template()
    d["ground_stop"]["duration_min"] = 90
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)


@pytest.mark.parametrize(
    "key",
    [
        "summary_window_utc",
        "recovery_threshold_raw_min_per_hour",
        "recovery_threshold_norm_min_per_departure",
        "min_abs_D_raw_for_percentage_error",
        "min_abs_D_norm_for_percentage_error",
        "delay_cause_diagnostic",
    ],
)
def test_required_metric_keys(key: str) -> None:
    d = template()
    del d["validation"][key]
    with pytest.raises(ValidationError, match=key):
        ReplayConfig.model_validate(d)


@pytest.mark.parametrize("key", ["alignment", "fields", "not_attributed", "late_aircraft_attribution"])
def test_delay_cause_block_keys_required(key: str) -> None:
    d = template()
    del d["validation"]["delay_cause_diagnostic"][key]
    with pytest.raises(ValidationError, match=key):
        ReplayConfig.model_validate(d)


def test_delay_cause_diagnostic_rules() -> None:
    d = template()
    d["validation"]["delay_cause_diagnostic"]["late_aircraft_attribution"] = "numerical"
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)
    d = template()
    d["validation"]["delay_cause_diagnostic"]["not_attributed"] = ["WeatherDelay"]
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("same_instant_event_order", ["shock_start", "shock_end", "release", "request", "grant"]),
        ("same_instant_event_order", ["shock_end", "shock_start", "release", "request"]),
        ("event_sort_key", ["phase", "time", "phase_key", "kind", "entity_id", "ordinal"]),
        ("queue_priority", ["scheduled_departure", "ready_time", "flight_id"]),
        ("queue_priority", []),
    ],
)
def test_engine_invariants_cannot_differ(key: str, bad: list[str]) -> None:
    d = template()
    d["model_rules"][key] = bad
    with pytest.raises(ValidationError, match=key):
        ReplayConfig.model_validate(d)


@pytest.mark.parametrize("key", ["same_instant_event_order", "event_sort_key", "queue_priority"])
def test_engine_invariant_keys_required(key: str) -> None:
    d = template()
    del d["model_rules"][key]
    with pytest.raises(ValidationError, match=key):
        ReplayConfig.model_validate(d)


def test_invalid_precision_rejected() -> None:
    d = template()
    d["ground_stop"]["candidates"][0]["start"]["precision"] = "exactish"
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)


def test_invalid_control_decision_rejected() -> None:
    d = template()
    d["days"]["control_day_decisions"][0]["decision"] = "maybe"
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)


def test_control_decisions_must_cover_controls() -> None:
    d = template()
    d["days"]["control_day_decisions"].pop()
    with pytest.raises(ValidationError, match="one entry per control day"):
        ReplayConfig.model_validate(d)


@pytest.mark.parametrize("day", ["2023-01-10", "2023-01-11", "2023-01-12", "2023-01-04"])
def test_calibration_excludes_incident_window_and_controls(day: str) -> None:
    d = template()
    d["days"]["calibration"].append(day)
    with pytest.raises(ValidationError, match="calibration days"):
        ReplayConfig.model_validate(d)


def test_selected_end_must_follow_start() -> None:
    d = filled()
    d["ground_stop"]["selected"]["end_utc"] = "2023-01-11T12:00:00Z"
    with pytest.raises(ValidationError, match="after start"):
        ReplayConfig.model_validate(d)


def test_unknown_key_rejected() -> None:
    d = template()
    d["surprise"] = 1
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)


def test_unknown_variant_label_rejected() -> None:
    d = template()
    d["sensitivity_variants"]["ground_stop_candidates"] = ["Nope"]
    with pytest.raises(ValidationError, match="unknown ground-stop candidate"):
        ReplayConfig.model_validate(d)


def test_summary_window_must_be_whole_hours() -> None:
    d = filled()
    d["validation"]["summary_window_utc"]["start_utc"] = "2023-01-11T11:30:00Z"
    with pytest.raises(ValidationError, match="on the hour"):
        ReplayConfig.model_validate(d)


# --- 2.2 hashing and state ---------------------------------------------------

def test_hash_is_sha256_hex_and_stable() -> None:
    h = config_hash(CONFIG_PATH)
    assert len(h) == 64 and int(h, 16) >= 0
    assert h == config_hash(CONFIG_PATH)


def test_hash_ignores_comments_whitespace_and_key_order(tmp_path: Path) -> None:
    base = template()
    a = write(tmp_path / "a.yaml", base)
    reordered = dict(reversed(list(base.items())))
    b = tmp_path / "b.yaml"
    b.write_text(
        "# a comment\n\n" + yaml.safe_dump(reordered, sort_keys=False, indent=4, width=20) + "\n\n",
        encoding="utf-8",
    )
    assert config_hash(a) == config_hash(b)


def test_hash_changes_with_a_value(tmp_path: Path) -> None:
    d = template()
    before = config_hash(write(tmp_path / "a.yaml", d))
    d["calibration_rules"]["departure_rate_percentile"] = 96
    assert config_hash(write(tmp_path / "b.yaml", d)) != before


def test_canonical_yaml_is_sorted() -> None:
    assert canonical_yaml({"b": 1, "a": {"d": 1, "c": 2}}) == "a:\n  c: 2\n  d: 1\nb: 1\n"


def test_state_template_without_record_and_frozen_with_one(tmp_path: Path) -> None:
    record = tmp_path / "baseline_2023.json"
    assert config_state(record) == "template"
    record.write_text("{}", encoding="utf-8")
    assert config_state(record) == "frozen"


def test_repo_state_matches_record_presence() -> None:
    from eventweft.config import FROZEN_RECORD_PATH

    assert config_state() == ("frozen" if FROZEN_RECORD_PATH.is_file() else "template")


def test_hash_check_not_applicable_in_template_state(tmp_path: Path) -> None:
    assert frozen_hash_problem(CONFIG_PATH, tmp_path / "missing.json", tmp_path / "OVERRIDE.md") is None


def test_hash_check_in_frozen_state(tmp_path: Path) -> None:
    cfg = write(tmp_path / "c.yaml", template())
    record = tmp_path / "baseline_2023.json"
    override = tmp_path / "OVERRIDE.md"
    record.write_text(json.dumps({"config_hash": config_hash(cfg)}), encoding="utf-8")
    assert frozen_hash_problem(cfg, record, override) is None
    d = template()
    d["calibration_rules"]["turnaround_floor_min"] = 16
    write(cfg, d)
    assert "differs" in (frozen_hash_problem(cfg, record, override) or "")
    override.write_text("Reason: fixed a typo\nDate: 2026-02-01\n", encoding="utf-8")
    assert frozen_hash_problem(cfg, record, override) is None


@pytest.mark.parametrize("text", ["", "Reason: x\n", "Date: 2026-02-01\n", "Reason: TODO\nDate: 2026-02-01\n"])
def test_incomplete_override_is_not_valid(tmp_path: Path, text: str) -> None:
    p = tmp_path / "OVERRIDE.md"
    p.write_text(text, encoding="utf-8")
    assert not override_is_valid(p)


# --- 2.3 freeze preconditions ---------------------------------------------

def test_committed_config_has_no_freeze_blockers() -> None:
    assert freeze_blockers(load_config(CONFIG_PATH)) == []
    assert require_freezable(CONFIG_PATH).incident_id

def test_filled_config_is_freezable(tmp_path: Path) -> None:
    assert freeze_blockers(ReplayConfig.model_validate(filled())) == []
    assert require_freezable(write(tmp_path / "c.yaml", filled())).incident_id


def _blockers(d: dict[str, Any]) -> list[str]:
    return freeze_blockers(ReplayConfig.model_validate(d))


@pytest.mark.parametrize("bad", [None, "TODO", "", "  ", "todo: pick one"])
def test_each_unset_marker_blocks_text_fields(bad: str | None) -> None:
    d = filled()
    d["ground_stop"]["candidates"][0]["source_id"] = bad
    d["ground_stop"]["selected"]["rationale"] = bad
    d["days"]["control_day_decisions"][0]["reason"] = bad
    assert _blockers(d) == [
        "ground_stop.candidates[S1 Nolen testimony].source_id",
        "ground_stop.selected.rationale",
        "days.control_day_decisions[2023-01-04].reason",
    ]


@pytest.mark.parametrize("bad", [None, "TODO"])
def test_unset_selected_values_and_decisions_block(bad: str | None) -> None:
    d = filled()
    d["ground_stop"]["selected"]["start_utc"] = bad
    d["ground_stop"]["selected"]["end_utc"] = bad
    d["days"]["control_day_decisions"][1]["decision"] = "TODO"
    assert _blockers(d) == [
        "ground_stop.selected.start_utc",
        "ground_stop.selected.end_utc",
        "days.control_day_decisions[2023-01-18].decision",
    ]


@pytest.mark.parametrize(
    "key",
    [
        "summary_window_utc",
        "recovery_threshold_raw_min_per_hour",
        "recovery_threshold_norm_min_per_departure",
        "min_abs_D_raw_for_percentage_error",
        "min_abs_D_norm_for_percentage_error",
    ],
)
def test_each_metric_key_blocks_alone(key: str) -> None:
    d = filled()
    d["validation"][key] = "TODO"
    assert _blockers(d) == [f"validation.{key}"]


def test_approximate_candidate_needs_a_note_but_exact_minute_does_not() -> None:
    d = filled()
    d["ground_stop"]["candidates"][0]["end"]["note"] = "TODO"  # exact_minute
    assert _blockers(d) == []
    d["ground_stop"]["candidates"][0]["start"]["note"] = "TODO"  # approximate
    assert _blockers(d) == ["ground_stop.candidates[S1 Nolen testimony].start.note"]

def test_a_candidate_may_give_one_boundary_but_not_none() -> None:
    d = template()
    d["ground_stop"]["candidates"][1]["start"] = None
    assert ReplayConfig.model_validate(d).ground_stop.candidates[1].start is None
    d["ground_stop"]["candidates"][1]["end"] = None
    with pytest.raises(ValidationError, match="at least one boundary"):
        ReplayConfig.model_validate(d)


def test_staggered_release_variant_is_declared_with_its_source() -> None:
    cfg = load_config(CONFIG_PATH)
    (r,) = cfg.sensitivity_variants.staggered_release
    assert r.airports == ["EWR", "ATL"] and r.other_airports == "selected_end"
    assert r.release_utc.isoformat() == "2023-01-11T13:15:00+00:00"  # 8:15 a.m. EST
    assert r.source_id == "faa-notam-statements-2023-01-11" and r.precision == "approximate"


def test_staggered_release_validation() -> None:
    for change in ({"airports": []}, {"airports": ["EWR", "EWR"]}, {"airports": ["ewr"]}, {"other_airports": "never"}):
        d = template()
        d["sensitivity_variants"]["staggered_release"][0].update(change)
        with pytest.raises(ValidationError):
            ReplayConfig.model_validate(d)
    d = template()
    del d["sensitivity_variants"]["staggered_release"]
    with pytest.raises(ValidationError, match="staggered_release"):
        ReplayConfig.model_validate(d)


def test_an_unsourced_staggered_release_blocks_freezing() -> None:
    d = filled()
    r = d["sensitivity_variants"]["staggered_release"][0]
    r["source_id"] = "TODO"
    r["note"] = "TODO"
    assert _blockers(d) == [
        "sensitivity_variants.staggered_release[S2 EWR and ATL released at 8:15 a.m. EST].source_id",
        "sensitivity_variants.staggered_release[S2 EWR and ATL released at 8:15 a.m. EST].note",
    ]


def test_the_baseline_is_the_s1_candidate() -> None:
    cfg = load_config(CONFIG_PATH)
    s = cfg.ground_stop.selected
    s1 = cfg.ground_stop.candidates[0]
    assert s1.label == "S1 Nolen testimony" and s1.start is not None and s1.end is not None
    assert s.start_utc == s1.start.model_reading_utc and s.end_utc == s1.end.model_reading_utc
    assert s.start_utc.isoformat() == "2023-01-11T12:15:00+00:00" and s.end_utc.isoformat() == "2023-01-11T14:07:00+00:00"  # type: ignore[union-attr]
    assert s.classification == "assumed"
    assert s.rationale == "Only source giving both order and lift times; S2 gives statement publication times, which are upper bounds."
    assert len(cfg.ground_stop.candidates) == 2  # S2 stays as a sensitivity variant
    assert cfg.sensitivity_variants.ground_stop_candidates == "all"

# --- the calibrated block (task 10) -------------------------------------------------------------------------------------------

def with_calibrated(**block: Any) -> dict[str, Any]:
    d = template()
    d["calibrated"] = {"classification": "inferred", **block}
    return d


GOOD = {
    "departure_rate_per_hour": {"ATL": 69, "ABE": 1},
    "departure_rate_per_hour_sensitivity": {"p90": {"ATL": 60, "ABE": 1}, "p99": {"ATL": 78, "ABE": 2}, "peak": {"ATL": 85, "ABE": 3}},
    "min_turnaround_min": {"AA": 46, "DL": 57},
    "method": "percentile of hourly departures",
    "input_sha256": {"2023-01-03.parquet": "ab" * 32},
}


def test_the_template_has_an_empty_calibrated_block_labelled_inferred() -> None:
    cfg = load_config(CONFIG_PATH)
    assert cfg.calibrated.classification == "inferred"


def test_a_calibrated_block_that_follows_the_rules_is_accepted() -> None:
    cfg = ReplayConfig.model_validate(with_calibrated(**GOOD))
    assert cfg.calibrated.departure_rate_per_hour["ATL"] == 69
    assert cfg.calibrated.departure_rate_per_hour_sensitivity["p99"]["ATL"] == 78


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"departure_rate_per_hour": {"ATL": 0}}, "outside 1 to 3600"),
        ({"departure_rate_per_hour": {"ATL": 3601}}, "outside 1 to 3600"),
        ({"departure_rate_per_hour_sensitivity": {"p50": {"ATL": 40, "ABE": 1}}}, "declared sensitivity percentiles"),
        ({"departure_rate_per_hour_sensitivity": {"p95": {"ATL": 69, "ABE": 1}}}, "declared sensitivity percentiles"),
        ({"departure_rate_per_hour_sensitivity": {"p90": {"ATL": 60}, "p99": {"ATL": 78, "ABE": 2}}}, "airports differ"),
        ({"departure_rate_per_hour_sensitivity": {"p90": {"ATL": 70, "ABE": 1}, "p99": {"ATL": 78, "ABE": 2}}}, "higher percentile"),
        ({"departure_rate_per_hour_sensitivity": {"p90": {"ATL": 60, "ABE": 1}, "p99": {"ATL": 65, "ABE": 2}}}, "higher percentile"),
        ({"departure_rate_per_hour_sensitivity": {"p90": {"ATL": 60, "ABE": 1}, "p99": {"ATL": 78, "ABE": 2}, "peak": {"ATL": 70, "ABE": 2}}}, "higher percentile"),  # peak below p99
        ({"min_turnaround_min": {"AA": 14}}, "turnaround outside"),
        ({"min_turnaround_min": {"AA": 91}}, "turnaround outside"),
    ],
)
def test_a_calibrated_block_that_breaks_the_rules_is_refused(change: dict[str, Any], text: str) -> None:
    block = {**GOOD, **change}
    with pytest.raises(ValidationError, match=text):
        ReplayConfig.model_validate(with_calibrated(**block))


def test_calibrated_values_are_never_labelled_anything_but_inferred() -> None:
    d = with_calibrated(**GOOD)
    d["calibrated"]["classification"] = "confirmed"
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)
    d["calibrated"]["classification"] = "inferred"
    d["calibrated"]["capacity_per_hour"] = {"ATL": 99}  # a throughput proxy is never called capacity
    with pytest.raises(ValidationError):
        ReplayConfig.model_validate(d)

def test_assumed_rate_airports_must_sit_at_the_floor_in_every_rate_table() -> None:
    good = {
        **GOOD,
        "departure_rate_per_hour_sensitivity": {"p90": {"ATL": 60, "ABE": 1}, "p99": {"ATL": 78, "ABE": 1}, "peak": {"ATL": 85, "ABE": 1}},
        "assumed_departure_rate_airports": ["ABE"],
    }
    assert ReplayConfig.model_validate(with_calibrated(**good)).calibrated.assumed_departure_rate_airports == ["ABE"]
    for change, text in (
        ({"assumed_departure_rate_airports": ["ATL"]}, "assumed rates must be the floor"),  # ATL has a calibrated rate of 69
        ({"assumed_departure_rate_airports": ["XYZ"]}, "assumed rates must be the floor"),  # no rate at all
        ({"assumed_departure_rate_airports": ["ABE", "ABE"]}, "sorted and unique"),
        ({"assumed_departure_rate_airports": ["ABE"], "departure_rate_per_hour_sensitivity": GOOD["departure_rate_per_hour_sensitivity"]},
         "assumed rates must be the floor"),  # p99 gives ABE 2
    ):
        with pytest.raises(ValidationError, match=text):
            ReplayConfig.model_validate(with_calibrated(**{**good, **change}))

def test_the_peak_variant_is_declared_in_the_template_and_needed_for_a_peak_table() -> None:
    cfg = load_config(CONFIG_PATH)
    assert cfg.sensitivity_variants.departure_rate_percentiles == [90, 99] and cfg.sensitivity_variants.departure_rate_peak is True
    d = with_calibrated(**GOOD)
    d["sensitivity_variants"]["departure_rate_peak"] = False  # a peak table is then not a declared variant
    with pytest.raises(ValidationError, match="declared sensitivity percentiles"):
        ReplayConfig.model_validate(d)
    d = template()
    del d["sensitivity_variants"]["departure_rate_peak"]
    with pytest.raises(ValidationError, match="departure_rate_peak"):
        ReplayConfig.model_validate(d)
