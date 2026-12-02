"""Canonical JSON for run records: the stored form of a model, its shocks, and a run's inputs.

A run is stored as two documents plus the result. `initial_conditions` holds what the run starts
from (the run start, every activity, every fixed outcome, the rate resources' idle start).
`parameters` holds the rest of the inputs (resources, shocks, sampling step, parameter ids).
Together with the engine version they are enough to re-run without any other table.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from eventweft.engine import (
    Activity,
    FixedKind,
    FixedOutcome,
    Model,
    RateResource,
    Shock,
    UnitResource,
)

RATE_RESOURCE_START = "idle_at_t0"  # design 5.2: every rate resource starts idle with next_free = T0


class SerializationError(ValueError):
    """A stored document does not describe a valid run."""


def canonical_json(obj: object) -> bytes:
    """Sorted keys, compact separators, UTF-8. Equal data gives equal bytes."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def shock_to_json(s: Shock) -> dict[str, Any]:
    return {"id": s.id, "resource_id": s.resource_id, "start": s.start, "end": s.end}


def shock_from_json(d: Mapping[str, Any]) -> Shock:
    try:
        shock = Shock(str(d["id"]), str(d["resource_id"]), _int(d["start"]), _int(d["end"]))
    except KeyError as error:
        raise SerializationError(f"shock lacks {error}") from error
    if not shock.start < shock.end:
        raise SerializationError(f"shock {shock.id!r}: start must be before end")
    return shock


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SerializationError(f"expected an integer, got {value!r}")
    return value


def initial_conditions(model: Model) -> dict[str, Any]:
    return {
        "t0": model.t0,
        "rate_resource_start": RATE_RESOURCE_START,
        "activities": [
            {
                "id": a.id,
                "scheduled_start": a.scheduled_start,
                "duration": a.duration,
                "rate_resource_id": a.rate_resource_id,
                "unit_id": a.unit_id,
                "chain_break_reasons": list(a.chain_break_reasons),
            }
            for a in model.activities
        ],
        "fixed_outcomes": [
            {"activity_id": f.activity_id, "kind": f.kind.value, "observed_start": f.observed_start}
            for f in model.fixed_outcomes
        ],
    }


def parameter_snapshot(
    model: Model, shocks: Iterable[Shock], model_parameter_ids: Sequence[str] = ()
) -> dict[str, Any]:
    return {
        "state_step": model.state_step,
        "rate_resources": [{"id": r.id, "rate_per_hour": r.rate_per_hour} for r in model.rate_resources],
        "unit_resources": [{"id": u.id, "min_gap": u.min_gap} for u in model.unit_resources],
        "shocks": [shock_to_json(s) for s in sorted(shocks, key=lambda s: (s.resource_id, s.id))],
        "model_parameter_ids": sorted(model_parameter_ids),
    }


def model_from_documents(
    conditions: Mapping[str, Any], parameters: Mapping[str, Any]
) -> tuple[Model, tuple[Shock, ...]]:
    """Rebuild the model and shocks from a stored run. Raises SerializationError if either is incomplete."""
    try:
        if conditions["rate_resource_start"] != RATE_RESOURCE_START:
            raise SerializationError(f"unsupported rate resource start {conditions['rate_resource_start']!r}")
        model = Model(
            t0=_int(conditions["t0"]),
            activities=tuple(
                Activity(
                    id=str(a["id"]),
                    scheduled_start=_int(a["scheduled_start"]),
                    duration=_int(a["duration"]),
                    rate_resource_id=str(a["rate_resource_id"]),
                    unit_id=None if a["unit_id"] is None else str(a["unit_id"]),
                    chain_break_reasons=tuple(str(r) for r in a["chain_break_reasons"]),
                )
                for a in conditions["activities"]
            ),
            unit_resources=tuple(
                UnitResource(str(u["id"]), _int(u["min_gap"])) for u in parameters["unit_resources"]
            ),
            rate_resources=tuple(
                RateResource(str(r["id"]), _int(r["rate_per_hour"])) for r in parameters["rate_resources"]
            ),
            fixed_outcomes=tuple(
                FixedOutcome(
                    str(f["activity_id"]),
                    FixedKind(f["kind"]),
                    None if f["observed_start"] is None else _int(f["observed_start"]),
                )
                for f in conditions["fixed_outcomes"]
            ),
            state_step=_int(parameters["state_step"]),
        )
        shocks = tuple(shock_from_json(s) for s in parameters["shocks"])
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, SerializationError):
            raise
        raise SerializationError(f"incomplete or invalid run documents: {error!r}") from error
    return model, shocks
