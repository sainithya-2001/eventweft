"""Replay configuration schema, canonical hashing, and template/frozen state.

Design section 7 and requirements 1.2-1.4, 1.7, 7.1, 7.10.

The template at ``data/config/aviation_2023_replay.yaml`` must load while its
open choices are still ``TODO``. The schema therefore accepts ``TODO`` for
values the researcher chooses before freezing, and requires every key to be
present. Refusing to freeze while a value is unset is a separate check in
``eventweft.runs.freeze``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

# The repository root. EVENTWEFT_ROOT overrides it where the package is installed apart from the data (the API container).
REPO_ROOT = Path(os.environ["EVENTWEFT_ROOT"]) if os.environ.get("EVENTWEFT_ROOT") else Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "data" / "config" / "aviation_2023_replay.yaml"
FROZEN_RECORD_PATH = REPO_ROOT / "data" / "frozen" / "baseline_2023.json"
OVERRIDE_PATH = REPO_ROOT / "data" / "frozen" / "OVERRIDE.md"

TODO = "TODO"
Todo = Literal["TODO"]

# Engine invariants from design 5.2a. The template keys only describe them.
SAME_INSTANT_EVENT_ORDER = ["shock_end", "shock_start", "release", "request", "grant"]
EVENT_SORT_KEY = ["time", "phase", "phase_key", "kind", "entity_id", "ordinal"]
QUEUE_PRIORITY = ["ready_time", "scheduled_departure", "flight_id"]

RAW_METRIC_NAME = "total excess departure delay minutes"
NORMALIZED_METRIC_NAME = "excess departure delay minutes per scheduled departure"
COHORT_COUNTS = ["scheduled", "cancelled", "operated", "diverted", "missing", "eligible"]
CAUSE_FIELDS = ["CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay", "LateAircraftDelay"]

_TODO_RE = re.compile(r"^\s*TODO\b", re.IGNORECASE)


def is_unset(value: object) -> bool:
    """True for None, an empty or blank string, or a string starting with TODO."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip() or bool(_TODO_RE.match(value))
    return False


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CandidateTime(_Strict):
    """One candidate boundary, with the source's original wording (requirement 1.3)."""

    wording: str = Field(min_length=1)
    precision: Literal["exact_minute", "approximate", "hour_only"]
    model_reading_utc: AwareDatetime
    note: str

    @field_validator("model_reading_utc")
    @classmethod
    def _to_utc(cls, v: datetime) -> datetime:
        return v.astimezone(UTC)


class GroundStopCandidate(_Strict):
    label: str = Field(min_length=1)
    source_id: str | None
    # A source may give only one boundary. A missing boundary is null, never copied from another source.
    start: CandidateTime | None
    end: CandidateTime | None

    @model_validator(mode="after")
    def _ordered(self) -> GroundStopCandidate:
        if self.start is None and self.end is None:
            raise ValueError(f"candidate {self.label!r}: give at least one boundary")
        if self.start is not None and self.end is not None:
            if self.end.model_reading_utc <= self.start.model_reading_utc:
                raise ValueError(f"candidate {self.label!r}: end must be after start")
        return self


class SelectedGroundStop(_Strict):
    start_utc: AwareDatetime | Todo | None
    end_utc: AwareDatetime | Todo | None
    classification: Literal["assumed"]
    rationale: str | None

    @model_validator(mode="after")
    def _ordered(self) -> SelectedGroundStop:
        if isinstance(self.start_utc, datetime) and isinstance(self.end_utc, datetime):
            if self.end_utc <= self.start_utc:
                raise ValueError("selected end_utc must be after start_utc")
        return self


class GroundStop(_Strict):
    candidates: list[GroundStopCandidate] = Field(min_length=1)
    selected: SelectedGroundStop
    scope: str

    @model_validator(mode="after")
    def _unique_labels(self) -> GroundStop:
        labels = [c.label for c in self.candidates]
        if len(set(labels)) != len(labels):
            raise ValueError("ground-stop candidate labels must be unique")
        return self


class ControlDayDecision(_Strict):
    day: date
    decision: Literal["retained", "flagged", "excluded"] | Todo
    reason: str | None
    source_id: str | None = None


class Days(_Strict):
    incident: date
    controls: list[date] = Field(min_length=1)
    control_day_decisions: list[ControlDayDecision]
    calibration: list[date] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Days:
        controls = set(self.controls)
        if len(controls) != len(self.controls):
            raise ValueError("control days must be unique")
        decided = [d.day for d in self.control_day_decisions]
        if len(set(decided)) != len(decided) or set(decided) != controls:
            raise ValueError("control_day_decisions must have exactly one entry per control day")
        if self.incident in controls:
            raise ValueError("the incident day cannot be a control day")
        # Requirement 7.2: calibration excludes Jan 10-12, 2023 and all control days.
        blocked = {date(2023, 1, 10), date(2023, 1, 11), date(2023, 1, 12), self.incident} | controls
        bad = sorted(str(d) for d in set(self.calibration) & blocked)
        if bad:
            raise ValueError(f"calibration days must not include Jan 10-12, the incident, or control days: {bad}")
        return self


class CalibrationRules(_Strict):
    departure_rate_percentile: int = Field(ge=1, le=100)
    departure_rate_floor_per_hour: int = Field(ge=1)
    turnaround_percentile: int = Field(ge=1, le=100)
    turnaround_floor_min: int = Field(ge=0)
    turnaround_ceiling_min: int

    @model_validator(mode="after")
    def _bounds(self) -> CalibrationRules:
        if self.turnaround_ceiling_min < self.turnaround_floor_min:
            raise ValueError("turnaround_ceiling_min must be >= turnaround_floor_min")
        return self


class StaggeredRelease(_Strict):
    """A variant in which some airports are released earlier than the selected end (source: a statement)."""

    label: str = Field(min_length=1)
    source_id: str | None
    airports: list[Annotated[str, Field(pattern=r"^[A-Z]{3}$")]] = Field(min_length=1)
    release_utc: AwareDatetime
    wording: str = Field(min_length=1)
    precision: Literal["exact_minute", "approximate", "hour_only"]
    note: str
    other_airports: Literal["selected_end"]  # every other airport is released at the selected end

    @field_validator("release_utc")
    @classmethod
    def _to_utc(cls, v: datetime) -> datetime:
        return v.astimezone(UTC)

    @field_validator("airports")
    @classmethod
    def _unique(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("airports must be unique")
        return v


class SensitivityVariants(_Strict):
    departure_rate_percentiles: list[int]
    departure_rate_peak: bool  # a further variant: the largest hourly departure count seen on the calibration days
    ground_stop_candidates: Literal["all"] | list[str]
    staggered_release: list[StaggeredRelease]
    position_unknown: list[Literal["included", "excluded"]]

    @field_validator("departure_rate_percentiles")
    @classmethod
    def _pct(cls, v: list[int]) -> list[int]:
        if any(not 1 <= p <= 100 for p in v):
            raise ValueError("percentiles must be between 1 and 100")
        return v


class Calibrated(_Strict):
    """Written by calibrate.py. A throughput proxy, never called capacity."""

    classification: Literal["inferred"] = "inferred"
    method: str = ""
    input_sha256: dict[str, str] = Field(default_factory=dict)  # the normalized files the values came from
    departure_rate_per_hour: dict[str, int] = Field(default_factory=dict)  # the selected percentile
    departure_rate_per_hour_sensitivity: dict[str, dict[str, int]] = Field(default_factory=dict)  # "p90" -> {airport: rate}
    # Airports with no departure on the calibration days. Their rate is the floor and its classification is `assumed`.
    assumed_departure_rate_airports: list[str] = Field(default_factory=list)
    min_turnaround_min: dict[str, int | float] = Field(default_factory=dict)


class ModelRules(_Strict):
    initial_state: str
    arrival_rule: str
    cancellations: str
    diversions: str
    cancelled_and_diverted_in_delay_numerators: str
    pre_t0_backlog: str
    chain_after_removed_flight: str
    chain_origin_mismatch: str
    position_unknown_assumption: str
    same_instant_event_order: list[str]
    event_sort_key: list[str]
    queue_priority: list[str]

    @field_validator("same_instant_event_order")
    @classmethod
    def _order(cls, v: list[str]) -> list[str]:
        if v != SAME_INSTANT_EVENT_ORDER:
            raise ValueError(f"must equal {SAME_INSTANT_EVENT_ORDER} (design 5.2a engine invariant)")
        return v

    @field_validator("event_sort_key")
    @classmethod
    def _sort_key(cls, v: list[str]) -> list[str]:
        if v != EVENT_SORT_KEY:
            raise ValueError(f"must equal {EVENT_SORT_KEY} (design 5.2a engine invariant)")
        return v

    @field_validator("queue_priority")
    @classmethod
    def _queue(cls, v: list[str]) -> list[str]:
        if v != QUEUE_PRIORITY:
            raise ValueError(f"must equal {QUEUE_PRIORITY} (design 5.2a engine invariant)")
        return v


class SummaryWindow(_Strict):
    """Contiguous UTC hours [start_utc, end_utc), both on the hour (design 8.2)."""

    start_utc: AwareDatetime
    end_utc: AwareDatetime

    @model_validator(mode="after")
    def _hours(self) -> SummaryWindow:
        for v in (self.start_utc, self.end_utc):
            if v.minute or v.second or v.microsecond:
                raise ValueError("summary window boundaries must be on the hour")
        if self.end_utc <= self.start_utc:
            raise ValueError("summary window end must be after start")
        return self


class DelayCauseDiagnostic(_Strict):
    """Observed arrival-side BTS diagnostic (design 8.3)."""

    alignment: Literal["destination_airport_actual_arrival_hour"]
    fields: list[str]
    not_attributed: list[str]
    late_aircraft_attribution: Literal["deferred"]

    @field_validator("fields")
    @classmethod
    def _fields(cls, v: list[str]) -> list[str]:
        if v != CAUSE_FIELDS:
            raise ValueError(f"must equal {CAUSE_FIELDS}")
        return v

    @field_validator("not_attributed")
    @classmethod
    def _not_attr(cls, v: list[str]) -> list[str]:
        if set(v) != {"WeatherDelay", "CarrierDelay", "SecurityDelay"}:
            raise ValueError("weather, carrier, and security must be 'not attributed'")
        return v


class Validation(_Strict):
    metric: str
    raw_metric: Literal["total excess departure delay minutes"]
    normalized_metric: Literal["excess departure delay minutes per scheduled departure"]
    cohort_counts_displayed_with_metrics: list[str]
    hour_basis: Literal["utc"]
    control_alignment: str
    reporting_airports: str
    summary_window_utc: SummaryWindow | Todo
    recovery_threshold_raw_min_per_hour: Annotated[float, Field(ge=0)] | Todo
    recovery_threshold_norm_min_per_departure: Annotated[float, Field(ge=0)] | Todo
    min_abs_D_raw_for_percentage_error: Annotated[float, Field(gt=0)] | Todo
    min_abs_D_norm_for_percentage_error: Annotated[float, Field(gt=0)] | Todo
    delay_cause_diagnostic: DelayCauseDiagnostic

    @field_validator("cohort_counts_displayed_with_metrics")
    @classmethod
    def _cohorts(cls, v: list[str]) -> list[str]:
        if v != COHORT_COUNTS:
            raise ValueError(f"must equal {COHORT_COUNTS}")
        return v


class Datasets(_Strict):
    manifest: str
    hashes: dict[str, str] = Field(default_factory=dict)  # SHA-256 per normalized file, written by ingest


class ReplayConfig(_Strict):
    config_version: int
    incident_id: str
    domain: str
    ground_stop: GroundStop
    days: Days
    calibration_rules: CalibrationRules
    sensitivity_variants: SensitivityVariants
    calibrated: Calibrated
    model_rules: ModelRules
    validation: Validation
    datasets: Datasets

    @model_validator(mode="after")
    def _calibrated_values(self) -> ReplayConfig:
        """Calibrated values must respect the declared rules, whoever wrote them."""
        cal, rules = self.calibrated, self.calibration_rules
        declared = {f"p{p}" for p in self.sensitivity_variants.departure_rate_percentiles}
        if self.sensitivity_variants.departure_rate_peak:
            declared.add("peak")
        selected = f"p{rules.departure_rate_percentile}"
        low = [a for a, r in cal.departure_rate_per_hour.items() if r < rules.departure_rate_floor_per_hour or r > 3600]
        if low:
            raise ValueError(f"calibrated rates outside {rules.departure_rate_floor_per_hour} to 3600 per hour: {sorted(low)}")
        if set(cal.departure_rate_per_hour_sensitivity) - (declared - {selected}):
            raise ValueError("calibrated sensitivity rates must be for declared sensitivity percentiles only")
        assumed = cal.assumed_departure_rate_airports
        if assumed != sorted(set(assumed)):
            raise ValueError("assumed_departure_rate_airports must be sorted and unique")
        by_percentile = {selected: cal.departure_rate_per_hour, **cal.departure_rate_per_hour_sensitivity}
        for key, rates in by_percentile.items():
            wrong = [a for a in assumed if rates.get(a) != rules.departure_rate_floor_per_hour]
            if wrong:
                raise ValueError(f"{key}: assumed rates must be the floor, and the airports must have a rate: {wrong}")
        for key, rates in cal.departure_rate_per_hour_sensitivity.items():
            if set(rates) != set(cal.departure_rate_per_hour):
                raise ValueError(f"{key}: the airports differ from the selected rates")
            if any(not rules.departure_rate_floor_per_hour <= r <= 3600 for r in rates.values()):
                raise ValueError(f"{key}: a rate is outside the allowed range")
        ordered = sorted(by_percentile, key=lambda k: (k == "peak", 0 if k == "peak" else int(k[1:])))  # peak last: it is the largest
        for lower, upper in zip(ordered, ordered[1:], strict=False):
            if any(by_percentile[lower][a] > by_percentile[upper][a] for a in by_percentile[upper]):
                raise ValueError(f"a higher percentile gives a lower rate: {lower} against {upper}")
        out = [c for c, m in cal.min_turnaround_min.items() if not rules.turnaround_floor_min <= m <= rules.turnaround_ceiling_min]
        if out:
            raise ValueError(f"calibrated turnaround outside the configured bounds: {sorted(out)}")
        return self

    @model_validator(mode="after")
    def _variant_labels(self) -> ReplayConfig:
        variants = self.sensitivity_variants.ground_stop_candidates
        if isinstance(variants, list):
            known = {c.label for c in self.ground_stop.candidates}
            unknown = sorted(set(variants) - known)
            if unknown:
                raise ValueError(f"unknown ground-stop candidate labels in sensitivity_variants: {unknown}")
        return self


def load_raw(path: Path = CONFIG_PATH) -> dict[str, Any]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a YAML mapping at the top level")
    return data


def load_config(path: Path = CONFIG_PATH) -> ReplayConfig:
    """Load and validate the replay YAML. Raises pydantic.ValidationError if invalid."""
    return ReplayConfig.model_validate(load_raw(path))


# --- Canonical hashing (design 7, step 2) ---------------------------------

def canonical_yaml(data: object) -> str:
    """Sorted keys, block style, fixed indent, no comments: whitespace and key order do not matter."""
    return yaml.safe_dump(
        data,
        sort_keys=True,
        default_flow_style=False,
        allow_unicode=True,
        indent=2,
        width=2**20,
    )


def config_hash(path: Path = CONFIG_PATH) -> str:
    """SHA-256 hex digest of the canonicalized YAML."""
    return hashlib.sha256(canonical_yaml(load_raw(path)).encode("utf-8")).hexdigest()


# --- Template / frozen state (design 7) -----------------------------------

def config_state(frozen_record: Path = FROZEN_RECORD_PATH) -> Literal["template", "frozen"]:
    """`frozen` once a frozen record exists, otherwise `template`."""
    return "frozen" if Path(frozen_record).is_file() else "template"


def override_is_valid(override: Path = OVERRIDE_PATH) -> bool:
    """OVERRIDE.md must give a `Reason:` and an ISO `Date:` (requirement 7.4)."""
    p = Path(override)
    if not p.is_file():
        return False
    text = p.read_text(encoding="utf-8")
    reason = re.search(r"^\s*(?:[-*]\s*)?\**reason\**\s*:\**\s*(\S.*)$", text, re.IGNORECASE | re.MULTILINE)
    when = re.search(r"^\s*(?:[-*]\s*)?\**date\**\s*:\**\s*(\d{4}-\d{2}-\d{2})\b", text, re.IGNORECASE | re.MULTILINE)
    return bool(reason and when and not is_unset(reason.group(1)))


def frozen_hash_problem(
    config_path: Path = CONFIG_PATH,
    frozen_record: Path = FROZEN_RECORD_PATH,
    override: Path = OVERRIDE_PATH,
) -> str | None:
    """None when the config may be used; otherwise a message. Not applicable in the template state."""
    if config_state(frozen_record) == "template":
        return None
    record = json.loads(Path(frozen_record).read_text(encoding="utf-8"))
    recorded = record.get("config_hash")
    current = config_hash(config_path)
    if recorded == current:
        return None
    if override_is_valid(override):
        return None
    return (
        f"config hash {current} differs from frozen record {recorded}; "
        "add data/frozen/OVERRIDE.md with a Reason and a Date, and report results as post-freeze"
    )
