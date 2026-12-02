"""Scenarios: immutable shock sets that form a tree through parent_id (requirement 7.6).

A child never edits its parent. Its `shock_overrides` are applied on top of the parent's effective
shocks: `set` adds a shock or replaces the one with the same id, `remove` drops shocks by id.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from eventweft.engine import Shock
from eventweft.runs.records import Scenario, new_id
from eventweft.runs.serialization import SerializationError, shock_from_json, shock_to_json


class ScenarioError(ValueError):
    """The scenario, its parent, or its overrides are invalid."""


def validate_overrides(overrides: Mapping[str, Any]) -> dict[str, Any]:
    """Return the canonical form {"set": [...], "remove": [...]} or raise ScenarioError."""
    unknown = set(overrides) - {"set", "remove"}
    if unknown:
        raise ScenarioError(f"unknown override keys: {sorted(unknown)}")
    try:
        shocks = [shock_from_json(s) for s in overrides.get("set", [])]
    except SerializationError as error:
        raise ScenarioError(str(error)) from error
    ids = [s.id for s in shocks]
    if len(set(ids)) != len(ids):
        raise ScenarioError("an override `set` list has duplicate shock ids")
    remove = [str(i) for i in overrides.get("remove", [])]
    if len(set(remove)) != len(remove):
        raise ScenarioError("an override `remove` list has duplicate ids")
    if set(ids) & set(remove):
        raise ScenarioError(f"a shock cannot be both set and removed: {sorted(set(ids) & set(remove))}")
    return {
        "set": [shock_to_json(s) for s in sorted(shocks, key=lambda s: s.id)],
        "remove": sorted(remove),
    }


def create_scenario(
    session: Session,
    *,
    name: str,
    shock_overrides: Mapping[str, Any] | None = None,
    parent_id: str | None = None,
    created_at: datetime | None = None,
    scenario_id: str | None = None,
) -> Scenario:
    overrides = validate_overrides(shock_overrides or {})
    if created_at is not None and created_at.tzinfo is None:
        raise ScenarioError("created_at must be timezone-aware")
    if parent_id is not None and session.get(Scenario, parent_id) is None:
        raise ScenarioError(f"unknown parent scenario {parent_id!r}")
    scenario = Scenario(
        id=scenario_id or new_id(),
        parent_id=parent_id,
        name=name,
        shock_overrides=overrides,
        created_at=created_at or datetime.now(UTC),
    )
    session.add(scenario)
    session.flush()
    return scenario


def lineage(session: Session, scenario_id: str) -> list[Scenario]:
    """The scenario and its ancestors, root first."""
    chain: list[Scenario] = []
    seen: set[str] = set()
    current: str | None = scenario_id
    while current is not None:
        if current in seen:
            raise ScenarioError(f"scenario {current!r} is its own ancestor")
        seen.add(current)
        row = session.get(Scenario, current)
        if row is None:
            raise ScenarioError(f"unknown scenario {current!r}")
        chain.append(row)
        current = row.parent_id
    return list(reversed(chain))


def effective_shocks(session: Session, scenario_id: str) -> tuple[Shock, ...]:
    """The shocks a run of this scenario applies, in canonical order."""
    shocks: dict[str, Shock] = {}
    for row in lineage(session, scenario_id):
        overrides = row.shock_overrides
        for gone in overrides.get("remove", []):
            if gone not in shocks:
                raise ScenarioError(f"scenario {row.id!r} removes shock {gone!r}, which its parent does not have")
            del shocks[gone]
        for raw in overrides.get("set", []):
            shock = shock_from_json(raw)
            shocks[shock.id] = shock
    return tuple(sorted(shocks.values(), key=lambda s: (s.resource_id, s.id)))


def ground_stop_overrides(resource_ids: Iterable[str], start: int, end: int, prefix: str = "ground_stop") -> dict[str, Any]:
    """One shock per resource over [start, end): a ground stop that applies to every listed resource."""
    return {"set": [{"id": f"{prefix}:{r}", "resource_id": r, "start": start, "end": end} for r in sorted(resource_ids)]}


def create_outage_pair(
    session: Session,
    *,
    resource_ids: Sequence[str],
    start: int,
    end: int,
    created_at: datetime | None = None,
) -> tuple[Scenario, Scenario]:
    """S_no_outage (no shocks) and S_outage, its child, which adds the ground stop and nothing else (requirement 6.1)."""
    baseline = create_scenario(session, name="S_no_outage", created_at=created_at)
    outage = create_scenario(
        session,
        name="S_outage",
        parent_id=baseline.id,
        shock_overrides=ground_stop_overrides(resource_ids, start, end),
        created_at=created_at,
    )
    return baseline, outage
