"""Generic engine inputs and outputs (design 5.1, 5.2, 5.3).

Every time is an integer number of seconds on one axis. Ids are strings and
compare by Unicode code point. This module knows nothing about any domain.
"""
from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

MAX_RATE_PER_HOUR = 3600
DEFAULT_STATE_STEP_SECONDS = 900


class ModelError(ValueError):
    """The model or its shocks break a validation rule."""


class FixedKind(StrEnum):
    DEPARTED = "departed"
    REMOVED = "removed"


class ChainStatus(StrEnum):
    FROM_FIXED = "from_fixed"
    FROM_SIMULATED = "from_simulated"
    CHAIN_START = "chain_start"
    AFTER_REMOVED = "after_removed"
    BROKEN = "broken"
    NO_UNIT = "no_unit"


class AvailabilityBasis(StrEnum):
    PREDECESSOR_END_PLUS_GAP = "predecessor_end_plus_gap"
    ASSUMED_AT_SCHEDULED_START = "assumed_at_scheduled_start"
    UNCONSTRAINED = "unconstrained"


class ResourceState(StrEnum):
    OPERATIONAL = "operational"
    DISRUPTED = "disrupted"
    RECOVERING = "recovering"
    RESTORED = "restored"


@dataclass(frozen=True)
class Activity:
    """Work with a scheduled start and a duration, started through one rate resource.

    `unit_id` is None when the activity has no unit. `chain_break_reasons` is a
    structured reason list supplied by an adapter that declares the unit chain
    broken before this activity; the engine never infers a break itself.
    """

    id: str
    scheduled_start: int
    duration: int
    rate_resource_id: str
    unit_id: str | None = None
    chain_break_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class UnitResource:
    """Used by one activity at a time, with a minimum gap between uses."""

    id: str
    min_gap: int = 0


@dataclass(frozen=True)
class RateResource:
    """Grants starts at `rate_per_hour`, spaced `ceil(3600 / rate)` seconds apart."""

    id: str
    rate_per_hour: int


@dataclass(frozen=True)
class Shock:
    """A rate resource is unavailable in the half-open window [start, end)."""

    id: str
    resource_id: str
    start: int
    end: int


@dataclass(frozen=True)
class FixedOutcome:
    """An activity whose outcome is given. `departed` fixes the start; `removed` deletes it from the run."""

    activity_id: str
    kind: FixedKind
    observed_start: int | None = None


def _sorted_unique(items: Iterable[Any], kind: str) -> tuple[Any, ...]:
    ordered = tuple(sorted(items, key=lambda x: x.id))
    ids = [x.id for x in ordered]
    dupes = sorted(i for i, n in Counter(ids).items() if n > 1)
    if dupes:
        raise ModelError(f"duplicate {kind} ids: {dupes}")
    return ordered


@dataclass(frozen=True)
class Model:
    """Validated, canonically ordered engine input. `t0` is the run start."""

    t0: int
    activities: tuple[Activity, ...]
    unit_resources: tuple[UnitResource, ...] = ()
    rate_resources: tuple[RateResource, ...] = ()
    fixed_outcomes: tuple[FixedOutcome, ...] = ()
    state_step: int = DEFAULT_STATE_STEP_SECONDS

    def __post_init__(self) -> None:
        acts = _sorted_unique(self.activities, "activity")
        units = _sorted_unique(self.unit_resources, "unit resource")
        rates = _sorted_unique(self.rate_resources, "rate resource")
        fixed = tuple(sorted(self.fixed_outcomes, key=lambda f: f.activity_id))
        object.__setattr__(self, "activities", acts)
        object.__setattr__(self, "unit_resources", units)
        object.__setattr__(self, "rate_resources", rates)
        object.__setattr__(self, "fixed_outcomes", fixed)
        self._validate()

    def _validate(self) -> None:
        if self.state_step < 1:
            raise ModelError("state_step must be at least 1 second")
        unit_ids = {u.id for u in self.unit_resources}
        rate_ids = {r.id for r in self.rate_resources}
        for u in self.unit_resources:
            if u.min_gap < 0:
                raise ModelError(f"unit {u.id!r}: min_gap must be >= 0")
        for r in self.rate_resources:
            if not 1 <= r.rate_per_hour <= MAX_RATE_PER_HOUR:
                raise ModelError(f"rate resource {r.id!r}: rate must be 1 to {MAX_RATE_PER_HOUR} per hour")
        activity_ids = {a.id for a in self.activities}
        for a in self.activities:
            if a.duration < 1:
                raise ModelError(f"activity {a.id!r}: duration must be at least 1 second")
            if a.rate_resource_id not in rate_ids:
                raise ModelError(f"activity {a.id!r}: unknown rate resource {a.rate_resource_id!r}")
            if a.unit_id is not None and a.unit_id not in unit_ids:
                raise ModelError(f"activity {a.id!r}: unknown unit {a.unit_id!r}")
            if a.chain_break_reasons and a.unit_id is None:
                raise ModelError(f"activity {a.id!r}: a chain break needs a unit")
        seen: set[str] = set()
        for f in self.fixed_outcomes:
            if f.activity_id not in activity_ids:
                raise ModelError(f"fixed outcome for unknown activity {f.activity_id!r}")
            if f.activity_id in seen:
                raise ModelError(f"more than one fixed outcome for activity {f.activity_id!r}")
            seen.add(f.activity_id)
            if f.kind is FixedKind.DEPARTED and f.observed_start is None:
                raise ModelError(f"activity {f.activity_id!r}: a departed outcome needs observed_start")
            if f.kind is FixedKind.REMOVED and f.observed_start is not None:
                raise ModelError(f"activity {f.activity_id!r}: a removed outcome has no observed_start")


def validate_shocks(model: Model, shocks: Iterable[Shock]) -> tuple[Shock, ...]:
    """Return shocks in canonical order, or raise ModelError. Unit-resource shocks are not supported."""
    ordered = tuple(sorted(shocks, key=lambda s: (s.resource_id, s.id)))
    ids = [s.id for s in ordered]
    dupes = sorted(i for i, n in Counter(ids).items() if n > 1)
    if dupes:
        raise ModelError(f"duplicate shock ids: {dupes}")
    unit_ids = {u.id for u in model.unit_resources}
    rate_ids = {r.id for r in model.rate_resources}
    for s in ordered:
        if s.resource_id not in rate_ids and s.resource_id in unit_ids:
            raise ModelError(f"shock {s.id!r}: shocks on unit resources are not supported")
        if s.resource_id not in rate_ids:
            raise ModelError(f"shock {s.id!r}: unknown rate resource {s.resource_id!r}")
        if not s.start < s.end:
            raise ModelError(f"shock {s.id!r}: start must be before end")
    return ordered


@dataclass(frozen=True)
class ActivityResult:
    """Per-activity outcome. For a fixed activity ready equals sim_start and every component is 0."""

    activity_id: str
    fixed: bool
    scheduled_start: int
    unit_ready: int
    ready: int
    sim_start: int
    sim_end: int
    pre_t0_backlog: int
    rotation_wait: int
    outage_hold: int
    capacity_queue: int
    chain_status: ChainStatus
    availability_basis: AvailabilityBasis
    chain_break_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResourceSample:
    """State and queue length of one rate resource at a step instant, read after phase 4."""

    time: int
    state: ResourceState
    queue_length: int


@dataclass(frozen=True)
class ResourceReport:
    """Sampled states of one rate resource and its modelled recovery times.

    `samples` holds a ResourceSample at every step instant from t0, read after
    phase 4. `recovery_times` has one entry per merged shock span: the first
    sample at or after the span end with no active shock and an empty queue,
    or None if there is none.
    """

    resource_id: str
    samples: tuple[ResourceSample, ...]
    recovery_times: tuple[int | None, ...]


@dataclass(frozen=True)
class RunResult:
    engine_version: str
    t0: int
    activities: tuple[ActivityResult, ...]
    removed_activity_ids: tuple[str, ...]
    resources: tuple[ResourceReport, ...]
    event_trace: tuple[str, ...] = field(default=())

    def to_json(self) -> str:
        """Canonical serialization: sorted keys, activities already sorted by id."""
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
