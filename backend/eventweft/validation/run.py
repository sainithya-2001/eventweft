"""Run the validation against the frozen runs and store one immutable ValidationRecord per variant (task 12).

    python -m eventweft.validation.run

Before any frozen run is used, its stored result is hashed and compared with `data/frozen/baseline_2023.json`. Nothing
under `data/frozen/` is written. The records go to `data/validation/` (a SQLite database and write-once results files).

Control days are the days decided `retained` or `flagged`; `excluded` days are not read. Each record holds, for the
position-unknown flights `included` and `excluded`, the network summary, the hourly network series (every UTC hour that
has an airport-hour, including those before the summary window), the reporting airports, every airport over the window,
and every airport-hour. The observed delay-cause panel and the modelled-components panel are two separate sections.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eventweft.config import CONFIG_PATH, FROZEN_RECORD_PATH, REPO_ROOT, ReplayConfig, config_hash, frozen_hash_problem, load_config
from eventweft.domains.aviation import AdapterParams, build
from eventweft.ingest.bts import read_day
from eventweft.runs.records import Base, ImmutableRecordError, ValidationRecord, new_id
from eventweft.runs.serialization import canonical_json
from eventweft.runs.store import ArtifactStore
from eventweft.validation import causes
from eventweft.validation.flights import (
    attach_modelled,
    flights_from_frame,
    unknown_in_result,
    unknown_positions,
)
from eventweft.validation.metrics import Validation, tabulate
from eventweft.validation.report import variant_block

NORMALIZED_DIR = REPO_ROOT / "data" / "normalized"
FROZEN_DIR = FROZEN_RECORD_PATH.parent
VALIDATION_DIR = REPO_ROOT / "data" / "validation"


class ValidationRunError(RuntimeError):
    """The frozen runs or the config cannot be used."""


def verify_frozen_runs(frozen_dir: Path = FROZEN_DIR) -> dict[str, Any]:
    """Hash every stored result of the frozen record. Returns the record. Raises if anything is missing or differs."""
    record_path = Path(frozen_dir) / FROZEN_RECORD_PATH.name
    if not record_path.is_file():
        raise ValidationRunError(f"no frozen record at {record_path}")
    record: dict[str, Any] = json.loads(record_path.read_text(encoding="utf-8"))
    store = ArtifactStore(Path(frozen_dir) / "runs" / "store")
    for entry in record["runs"]:
        for side in ("outage", "no_outage"):
            run = entry[side]
            try:
                content = store.read(run["results_path"])
            except Exception as error:
                raise ValidationRunError(
                    f"{entry['variant']}/{side}: stored result is missing ({error}). Regenerate data/frozen/runs/ from the frozen record."
                ) from error
            if hashlib.sha256(content).hexdigest() != run["result_sha256"]:
                raise ValidationRunError(f"{entry['variant']}/{side}: result SHA-256 differs from the frozen record")
    return record


def _fraction(x: float | int | str) -> Fraction:
    return Fraction(str(x))


def metric_definitions(config: ReplayConfig) -> dict[str, Any]:
    v = config.validation
    return {
        "design": "design.md section 8.1 to 8.3",
        "metrics": [v.raw_metric, v.normalized_metric],
        "delay": "departure delay minutes, negatives clipped to 0, bucketed by scheduled departure (local hour index k)",
        "numerator": "eligible flights only (operated, not diverted, valid DepDelayMinutes), the same flights on both sides",
        "denominator": "all scheduled departures, cancelled and diverted flights included",
        "D": "incident day minus the control mean; the normalized control mean is the mean of per-day ratios",
        "M": "S_outage minus S_no_outage",
        "E": "M - D",
        "R": "D - M",
        "percentage_error": "E / D where |D| exceeds the configured minimum, otherwise null",
        "control_alignment": v.control_alignment,
        "summary_window_utc": {"start": str(v.summary_window_utc.start_utc), "end": str(v.summary_window_utc.end_utc)}
        if not isinstance(v.summary_window_utc, str) else None,
        "recovery_threshold_raw_min_per_hour": v.recovery_threshold_raw_min_per_hour,
        "recovery_threshold_norm_min_per_departure": v.recovery_threshold_norm_min_per_departure,
        "min_abs_D_raw_for_percentage_error": v.min_abs_D_raw_for_percentage_error,
        "min_abs_D_norm_for_percentage_error": v.min_abs_D_norm_for_percentage_error,
    }  # fmt: skip


def _numbers(config: ReplayConfig) -> tuple[datetime, datetime, Fraction, Fraction, Fraction, Fraction]:
    v = config.validation
    w = v.summary_window_utc
    if isinstance(w, str):
        raise ValidationRunError("the summary window is not set")
    values = (
        v.recovery_threshold_raw_min_per_hour, v.recovery_threshold_norm_min_per_departure,
        v.min_abs_D_raw_for_percentage_error, v.min_abs_D_norm_for_percentage_error,
    )  # fmt: skip
    if any(isinstance(x, str) for x in values):
        raise ValidationRunError("a threshold is not set")
    a, b, c, d = (_fraction(x) for x in values)
    return w.start_utc, w.end_utc, a, b, c, d


def _padded_params(config: ReplayConfig, frame: pd.DataFrame, t0: datetime) -> AdapterParams:
    """Parameters for reading position statuses off a day. The chain structure does not depend on the rates, so an
    airport or airline the calibration did not see gets the floor values."""
    rates = dict(config.calibrated.departure_rate_per_hour)
    floor = config.calibration_rules.departure_rate_floor_per_hour
    for airport in frame["Origin"].astype(str).str.strip().unique():
        rates.setdefault(airport, floor)
    turnaround = {a: round(m * 60) for a, m in config.calibrated.min_turnaround_min.items()}
    for airline in frame["Reporting_Airline"].astype(str).str.strip().unique():
        turnaround.setdefault(airline, config.calibration_rules.turnaround_floor_min * 60)
    return AdapterParams(t0, rates, turnaround, "inferred")


def run_validation(
    *,
    config_path: Path = CONFIG_PATH,
    frozen_dir: Path = FROZEN_DIR,
    normalized_dir: Path = NORMALIZED_DIR,
    out_dir: Path = VALIDATION_DIR,
    created_at: datetime | None = None,
) -> list[dict[str, str]]:
    """One ValidationRecord per frozen variant. Returns the record ids with their variant and results hash."""
    config = load_config(config_path)
    problem = frozen_hash_problem(config_path, Path(frozen_dir) / FROZEN_RECORD_PATH.name)
    if problem:
        raise ValidationRunError(problem)
    frozen = verify_frozen_runs(frozen_dir)
    digest = config_hash(config_path)
    if frozen["config_hash"] != digest:
        raise ValidationRunError("the config hash differs from the frozen record")
    start, end, theta_raw, theta_norm, min_raw, min_norm = _numbers(config)
    t0 = config.ground_stop.selected.start_utc
    if isinstance(t0, str) or t0 is None:
        raise ValidationRunError("the selected ground stop is not set")
    incident_day: date = config.days.incident
    decisions = [d.model_dump(mode="json") for d in config.days.control_day_decisions]
    used = [d.day for d in config.days.control_day_decisions if d.decision in ("retained", "flagged")]

    # Observed side: the incident day and the control days.
    frames: dict[str, pd.DataFrame] = {}
    for day in [incident_day, *used]:
        included, excluded = read_day(Path(normalized_dir), day.isoformat())
        if len(excluded):
            raise ValidationRunError(f"{day}: excluded rows cannot be bucketed; none are expected on a validation day")
        frames[day.isoformat()] = included
    incident_key = incident_day.isoformat()
    unknown: dict[str, set[str]] = {}
    for name, frame in frames.items():
        day_t0 = datetime.combine(date.fromisoformat(name), t0.timetz()).astimezone(UTC)
        unknown[name] = unknown_positions(build(frame, _padded_params(config, frame, day_t0)).flights)
    observed = {name: flights_from_frame(frame, incident_day, unknown[name]) for name, frame in frames.items()}

    # Observed delay-cause diagnostic (arrival side). It is a separate panel and is never combined with the model.
    arrivals = {name: causes.arrival_cells(frame, incident_day) for name, frame in frames.items()}
    arrival_hours: dict[Any, datetime] = {}
    for _cells, hours in arrivals.values():
        arrival_hours.update(hours)
    observed_panel = causes.observed_panel(
        arrivals[incident_key][0], {d.isoformat(): arrivals[d.isoformat()][0] for d in used}, arrival_hours
    )

    store = ArtifactStore(Path(out_dir) / "store")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{(Path(out_dir) / 'validation.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    frozen_store = ArtifactStore(Path(frozen_dir) / "runs" / "store")
    results_cache: dict[str, Any] = {}

    def result_of(run: Mapping[str, str]) -> Any:
        if run["run_id"] not in results_cache:
            results_cache[run["run_id"]] = json.loads(frozen_store.read(run["results_path"]))
        return results_cache[run["run_id"]]

    written: list[dict[str, str]] = []
    reporting_rule = config.validation.reporting_airports
    stamp = created_at or datetime.now(UTC)
    with Session(engine) as session:
        for entry in frozen["runs"]:
            base, outage = result_of(entry["no_outage"]), result_of(entry["outage"])
            if unknown_in_result(base) != unknown[incident_key] & {a["activity_id"] for a in base["activities"]}:
                raise ValidationRunError(f"{entry['variant']}: stored chain statuses disagree with the adapter's position statuses")
            incident_flights = attach_modelled(observed[incident_key], base, outage)
            blocks: dict[str, Any] = {}
            incident_cells = tabulate(incident_flights, incident=True)
            for position_variant, exclude in (("included", False), ("excluded", True)):
                inc_cells = tabulate(incident_flights, exclude_position_unknown=exclude, incident=True)
                ctrl_cells = {d.isoformat(): tabulate(observed[d.isoformat()], exclude_position_unknown=exclude) for d in used}
                hour_of = {f.key: f.hour for fl in [incident_flights, *(observed[d.isoformat()] for d in used)] for f in fl}
                v = Validation(inc_cells, ctrl_cells, hour_of, min_raw, min_norm)
                blocks[position_variant] = variant_block(
                    v, start=start, end=end, t0=t0, theta_raw=theta_raw, theta_norm=theta_norm, reporting_rule=reporting_rule
                )
            results = {
                "variant": entry["variant"],
                "kind": entry["kind"],
                "description": entry["description"],
                "ground_stop": entry["ground_stop"],
                "rate_table": entry["rate_table"],
                "t0_utc": t0.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "summary_window_utc": {"start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")},
                "thresholds": {
                    "recovery_raw_min_per_hour": float(theta_raw), "recovery_norm_min_per_departure": float(theta_norm),
                    "min_abs_D_raw": float(min_raw), "min_abs_D_norm": float(min_norm),
                },
                "control_days": {"used": [d.isoformat() for d in used], "decisions": decisions},
                "runs": {"outage": entry["outage"]["run_id"], "no_outage": entry["no_outage"]["run_id"]},
                "position_unknown_flights": {"incident_day": len(unknown[incident_key])},
                "position_variants": blocks,
                "observed_delay_cause_diagnostic": observed_panel,
                "modelled_delay_components": causes.modelled_panel(incident_cells, {f.key: f.hour for f in incident_flights}),
            }  # fmt: skip
            content = canonical_json(results)
            sha = hashlib.sha256(content).hexdigest()
            existing = session.scalars(
                select(ValidationRecord).where(
                    ValidationRecord.variant == entry["variant"],
                    ValidationRecord.outage_run_id == entry["outage"]["run_id"],
                    ValidationRecord.no_outage_run_id == entry["no_outage"]["run_id"],
                )
            ).first()
            if existing is not None:
                if existing.results_sha256 != sha:
                    raise ImmutableRecordError(f"{entry['variant']}: a stored record has different results; records are never replaced")
                written.append({"id": existing.id, "variant": entry["variant"], "results_sha256": sha})
                continue
            rid = new_id()
            path = store.write_once(f"validation/{rid}/results.json", content)
            session.add(
                ValidationRecord(
                    id=rid, variant=entry["variant"], outage_run_id=entry["outage"]["run_id"],
                    no_outage_run_id=entry["no_outage"]["run_id"], control_day_decisions=decisions,
                    metric_definitions=metric_definitions(config), results_path=path, results_sha256=sha,
                    config_sha256=digest, created_at=stamp,
                )
            )  # fmt: skip
            session.flush()
            written.append({"id": rid, "variant": entry["variant"], "results_sha256": sha})
        session.commit()
    engine.dispose()
    return written


def main() -> int:
    for item in run_validation():
        print(f"{item['variant']:<22} {item['id']}  {item['results_sha256'][:16]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
