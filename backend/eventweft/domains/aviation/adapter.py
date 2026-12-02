"""Aviation adapter (design section 6, requirements 4.1 to 4.6 and 6.2 to 6.4, 6.13, 6.14).

`build(day_df, params)` maps one normalized day of flights onto the generic engine:
flights become activities, tails become unit resources, and origin airports become
rate resources. It also returns the position status of every flight, the structured
chain breaks, and the Entity and Dependency rows for the network view.

`day_df` is the normalized frame (design section 4): BTS columns plus timezone-aware
UTC columns `sched_dep_utc` and `actual_dep_utc`. Ingestion excludes rows that lack
a required field and reports them (requirement 3.6). This module refuses such rows
instead of guessing, because dropping one would silently join its neighbours.

Rules that never bend:
- A rotation link is valid only when the predecessor operates in the run, its
  destination equals the successor's origin, and the successor departs no earlier
  than the predecessor's scheduled arrival.
- A removed predecessor (cancelled or diverted) gives the reason `removed_flight`
  alone. It is never a source of location and is not checked for overlap or mismatch.
- A row that ingestion excluded but that carries a tail number stays in that tail's chain as a marker: no activity,
  no resource use. The next flight on the tail gets the reason `excluded_row` alone and position `unknown`, because the
  aircraft may have flown the excluded row. A marker with no scheduled departure cannot be placed, so every flight on
  its tail gets `excluded_row`. Excluded rows without a tail change nothing.
- The adapter never infers how an aircraft moved between airports.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal, cast

import pandas as pd

from eventweft.engine import (
    Activity,
    AvailabilityBasis,
    ChainStatus,
    FixedKind,
    FixedOutcome,
    Model,
    RateResource,
    UnitResource,
)

REMOVED_FLIGHT = "removed_flight"
SCHEDULE_OVERLAP = "schedule_overlap"
ORIGIN_MISMATCH = "origin_mismatch"
EXCLUDED_ROW = "excluded_row"
# The fixed order of design section 6. `removed_flight` and `excluded_row` are only ever recorded alone.
BREAK_REASONS = (REMOVED_FLIGHT, SCHEDULE_OVERLAP, ORIGIN_MISMATCH, EXCLUDED_ROW)

AIRCRAFT_ROTATION = "aircraft_rotation"
AIRPORT_DEPARTURE_CAPACITY = "airport_departure_capacity"  # type name fixed by requirement 4.3

REQUIRED_COLUMNS = (
    "FlightDate",
    "Reporting_Airline",
    "Tail_Number",
    "Flight_Number_Reporting_Airline",
    "Origin",
    "Dest",
    "CRSElapsedTime",
    "Cancelled",
    "Diverted",
    "sched_dep_utc",
    "actual_dep_utc",
)


class AdapterError(ValueError):
    """The input or the parameters cannot be mapped without guessing."""


class PositionStatus(StrEnum):
    """What the model knows about where the aircraft is. Never labelled confirmed (design 5.2b)."""

    SCHEDULE_ONLY = "schedule_only"
    CHAIN_OBSERVED_DEPARTURE = "chain_observed_departure"
    CHAIN_SIMULATED = "chain_simulated"
    UNKNOWN = "unknown"
    NO_AIRCRAFT_IDENTITY = "no_aircraft_identity"


class Fate(StrEnum):
    SIMULATED = "simulated"
    DEPARTED = "departed"
    CANCELLED = "cancelled"
    DIVERTED = "diverted"


POSITION_FOR_CHAIN_STATUS: dict[ChainStatus, PositionStatus] = {
    ChainStatus.FROM_FIXED: PositionStatus.CHAIN_OBSERVED_DEPARTURE,
    ChainStatus.FROM_SIMULATED: PositionStatus.CHAIN_SIMULATED,
    ChainStatus.CHAIN_START: PositionStatus.SCHEDULE_ONLY,
    ChainStatus.AFTER_REMOVED: PositionStatus.UNKNOWN,
    ChainStatus.BROKEN: PositionStatus.UNKNOWN,
    ChainStatus.NO_UNIT: PositionStatus.NO_AIRCRAFT_IDENTITY,
}
LOCATED = frozenset({PositionStatus.CHAIN_OBSERVED_DEPARTURE, PositionStatus.CHAIN_SIMULATED})


@dataclass(frozen=True)
class AdapterParams:
    """Everything the adapter takes from the replay configuration or a test. No defaults on purpose."""

    t0_utc: datetime
    departure_rate_per_hour: Mapping[str, int]  # per origin airport, a throughput proxy
    min_turnaround_s: Mapping[str, int]  # per airline
    rate_classification: Literal["inferred", "assumed"]


@dataclass(frozen=True)
class ChainBreak:
    flight_id: str
    predecessor_id: str
    tail: str
    reasons: tuple[str, ...]
    predecessor_destination: str | None  # set only for origin_mismatch
    successor_origin: str | None  # set only for origin_mismatch


@dataclass(frozen=True)
class FlightAnnotation:
    flight_id: str
    tail: str | None
    airline: str
    origin: str
    dest: str
    fate: Fate
    position_status: PositionStatus | None  # None for a removed flight: it is not in the run
    position_airport: str | None
    availability_basis: AvailabilityBasis | None
    position_unknown: bool
    break_reasons: tuple[str, ...]


@dataclass(frozen=True)
class Entity:
    id: str
    type: str
    attrs: dict[str, Any]


@dataclass(frozen=True)
class Dependency:
    id: str
    type: str
    source_id: str
    target_id: str
    params: dict[str, Any]
    classification: str
    evidence_claim_ids: tuple[str, ...]


@dataclass(frozen=True)
class DataQuality:
    chain_breaks_by_reason: dict[str, int]
    position_unknown_flights: int
    position_status_counts: dict[str, int]
    removed_flights: dict[str, int]
    excluded_row_markers: int = 0  # excluded rows with a tail number that were placed in a chain
    unplaced_excluded_rows: int = 0  # excluded rows with a tail but no scheduled departure: they break the whole tail


@dataclass(frozen=True)
class AdapterOutput:
    model: Model
    flights: tuple[FlightAnnotation, ...]
    chain_breaks: tuple[ChainBreak, ...]
    entities: tuple[Entity, ...]
    dependencies: tuple[Dependency, ...]
    quality: DataQuality


@dataclass(frozen=True)
class _Flight:
    id: str
    tail: str | None
    airline: str
    number: int
    origin: str
    dest: str
    sched_dep: int
    duration: int
    fate: Fate
    actual_dep: int | None

    @property
    def sched_arr(self) -> int:
        return self.sched_dep + self.duration

    @property
    def removed(self) -> bool:
        return self.fate in (Fate.CANCELLED, Fate.DIVERTED)


@dataclass(frozen=True)
class _Marker:
    """An excluded row that carries a tail number. It breaks the tail's chain and does nothing else."""

    id: str
    tail: str
    sched_dep: int | None


def link_reasons(pred: _Flight, succ: _Flight) -> tuple[str, ...]:
    """Reasons the link pred -> succ is invalid, in the fixed order. Empty when the link is valid."""
    if pred.removed:
        return (REMOVED_FLIGHT,)
    reasons = []
    if succ.sched_dep < pred.sched_arr:
        reasons.append(SCHEDULE_OVERLAP)
    if pred.dest != succ.origin:
        reasons.append(ORIGIN_MISMATCH)
    return tuple(reasons)


# --- input parsing ---------------------------------------------------------------

def _blank(value: object) -> bool:
    return value is None or bool(pd.isna(cast(Any, value))) or (isinstance(value, str) and not value.strip())


def _epoch(value: object, what: str) -> int:
    ts = pd.Timestamp(value)  # type: ignore[arg-type]
    if ts.tzinfo is None:
        raise AdapterError(f"{what}: timestamp is not timezone-aware: {value!r}")
    if ts.microsecond or ts.nanosecond:
        raise AdapterError(f"{what}: sub-second timestamp {value!r}")
    return int(ts.timestamp())


def flight_id(date: object, airline: str, number: int, origin: str, dest: str) -> str:
    return f"{pd.Timestamp(date):%Y%m%d}-{airline}{number:04d}-{origin}{dest}"  # type: ignore[arg-type]


def _parse(day_df: pd.DataFrame) -> list[_Flight]:
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in day_df.columns]
    if missing_cols:
        raise AdapterError(f"missing columns: {missing_cols}")
    flights: list[_Flight] = []
    for row in day_df.to_dict("records"):
        required = ("FlightDate", "Reporting_Airline", "Flight_Number_Reporting_Airline", "Origin", "Dest",
                    "CRSElapsedTime", "Cancelled", "Diverted", "sched_dep_utc")
        absent = [c for c in required if _blank(row[c])]
        if absent:
            raise AdapterError(f"row lacks required fields {absent}; ingestion must exclude it first: {row!r}")
        airline = str(row["Reporting_Airline"]).strip()
        number = int(float(row["Flight_Number_Reporting_Airline"]))
        origin, dest = str(row["Origin"]).strip(), str(row["Dest"]).strip()
        fid = flight_id(row["FlightDate"], airline, number, origin, dest)
        cancelled, diverted = int(float(row["Cancelled"])) == 1, int(float(row["Diverted"])) == 1
        if cancelled and diverted:
            raise AdapterError(f"{fid}: a flight cannot be both cancelled and diverted")
        minutes = int(float(row["CRSElapsedTime"]))
        if minutes < 1:
            raise AdapterError(f"{fid}: CRSElapsedTime must be at least 1 minute")
        fate = Fate.CANCELLED if cancelled else Fate.DIVERTED if diverted else Fate.SIMULATED
        actual: int | None = None
        if fate is Fate.SIMULATED:
            if _blank(row["actual_dep_utc"]):
                raise AdapterError(f"{fid}: operated flight without an actual departure; ingestion must exclude it")
            actual = _epoch(row["actual_dep_utc"], f"{fid} actual_dep_utc")
        tail = None if _blank(row["Tail_Number"]) else str(row["Tail_Number"]).strip()
        flights.append(
            _Flight(fid, tail, airline, number, origin, dest, _epoch(row["sched_dep_utc"], f"{fid} sched_dep_utc"),
                    minutes * 60, fate, actual)
        )
    ids = [f.id for f in flights]
    dupes = sorted(i for i, n in Counter(ids).items() if n > 1)
    if dupes:
        raise AdapterError(f"duplicate flight ids: {dupes}")
    return sorted(flights, key=lambda f: f.id)


def _marker_id(record: Mapping[str, object]) -> str:
    """A readable id for an excluded row, with `?` where the row lacks a part of the usual flight id."""
    try:
        day = f"{pd.Timestamp(str(record.get('FlightDate'))):%Y%m%d}"
    except (ValueError, TypeError):
        day = "????????"
    airline = "" if _blank(record.get("Reporting_Airline")) else str(record["Reporting_Airline"]).strip()
    try:
        number = f"{int(float(str(record.get('Flight_Number_Reporting_Airline')))):04d}"
    except (ValueError, TypeError):
        number = "????"
    origin = "" if _blank(record.get("Origin")) else str(record["Origin"]).strip()
    dest = "" if _blank(record.get("Dest")) else str(record["Dest"]).strip()
    return f"{day}-{airline or '??'}{number}-{origin or '???'}{dest or '???'}"


def _parse_markers(excluded_df: pd.DataFrame | None) -> list[_Marker]:
    if excluded_df is None or len(excluded_df) == 0:
        return []
    for column in ("Tail_Number", "sched_dep_utc"):
        if column not in excluded_df.columns:
            raise AdapterError(f"excluded rows lack column {column!r}")
    markers = []
    for record in cast(list[dict[str, Any]], excluded_df.to_dict("records")):
        if _blank(record["Tail_Number"]):
            continue  # an excluded row without a tail changes nothing
        sched = None if _blank(record["sched_dep_utc"]) else _epoch(record["sched_dep_utc"], "excluded row sched_dep_utc")
        markers.append(_Marker(_marker_id(record), str(record["Tail_Number"]).strip(), sched))
    return sorted(markers, key=lambda m: (m.sched_dep is None, m.sched_dep or 0, m.id))


# --- the build ------------------------------------------------------------------

def build(day_df: pd.DataFrame, params: AdapterParams, excluded_df: pd.DataFrame | None = None) -> AdapterOutput:
    if params.t0_utc.tzinfo is None:
        raise AdapterError("t0_utc must be timezone-aware")
    t0 = int(params.t0_utc.timestamp())
    flights = _parse(day_df)

    # Fixed outcomes: removed flights, and flights whose observed departure is before T0.
    fixed: list[FixedOutcome] = []
    departed: set[str] = set()
    for f in flights:
        if f.removed:
            fixed.append(FixedOutcome(f.id, FixedKind.REMOVED))
        elif f.actual_dep is not None and f.actual_dep < t0:
            fixed.append(FixedOutcome(f.id, FixedKind.DEPARTED, f.actual_dep))
            departed.add(f.id)

    # Rotation chains per tail, sorted by (scheduled departure, flight id).
    by_tail: dict[str, list[_Flight]] = {}
    for f in flights:
        if f.tail is not None:
            by_tail.setdefault(f.tail, []).append(f)
    markers = _parse_markers(excluded_df)
    markers_by_tail: dict[str, list[_Marker]] = {}
    for m in markers:
        markers_by_tail.setdefault(m.tail, []).append(m)
    breaks: dict[str, ChainBreak] = {}
    valid_pred: dict[str, _Flight] = {}
    for tail in sorted(by_tail):
        tail_flights = by_tail[tail]
        airlines = {f.airline for f in tail_flights}
        if len(airlines) != 1:
            raise AdapterError(f"tail {tail!r} is used by more than one airline: {sorted(airlines)}")
        tail_markers = markers_by_tail.get(tail, [])
        unplaced = [m for m in tail_markers if m.sched_dep is None]
        items: list[tuple[int, str, int, _Flight | _Marker]] = [(f.sched_dep, f.id, 1, f) for f in tail_flights]
        items += [(m.sched_dep, m.id, 0, m) for m in tail_markers if m.sched_dep is not None]
        items.sort(key=lambda x: x[:3])
        previous: _Flight | _Marker | None = None
        for _, _, _, item in items:
            if isinstance(item, _Flight) and not item.removed:
                if unplaced:
                    breaks[item.id] = ChainBreak(item.id, unplaced[0].id, tail, (EXCLUDED_ROW,), None, None)
                elif isinstance(previous, _Marker):
                    breaks[item.id] = ChainBreak(item.id, previous.id, tail, (EXCLUDED_ROW,), None, None)
                elif previous is not None:
                    reasons = link_reasons(previous, item)
                    if reasons:
                        mismatch = ORIGIN_MISMATCH in reasons
                        breaks[item.id] = ChainBreak(
                            item.id, previous.id, tail, reasons,
                            previous.dest if mismatch else None, item.origin if mismatch else None,
                        )
                    else:
                        valid_pred[item.id] = previous
            previous = item
    placed_markers = [m for m in markers if m.sched_dep is not None and m.tail in by_tail]
    unplaced_markers = [m for m in markers if m.sched_dep is None and m.tail in by_tail]

    # Annotations: position status, position airport, availability basis, flag.
    notes: list[FlightAnnotation] = []
    for f in flights:
        reasons = breaks[f.id].reasons if f.id in breaks else ()
        status: PositionStatus | None
        basis: AvailabilityBasis | None
        airport: str | None = None
        if f.removed:
            status, basis = None, None
        elif f.tail is None:
            status, basis = PositionStatus.NO_AIRCRAFT_IDENTITY, AvailabilityBasis.UNCONSTRAINED
        elif f.id in breaks:
            status, basis = PositionStatus.UNKNOWN, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START
        elif f.id in valid_pred:
            pred = valid_pred[f.id]
            status = (
                PositionStatus.CHAIN_OBSERVED_DEPARTURE if pred.id in departed else PositionStatus.CHAIN_SIMULATED
            )
            basis = AvailabilityBasis.PREDECESSOR_END_PLUS_GAP
            airport = pred.dest  # equals f.origin, because the link is valid
        else:
            status, basis = PositionStatus.SCHEDULE_ONLY, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START
        notes.append(
            FlightAnnotation(
                f.id, f.tail, f.airline, f.origin, f.dest, Fate.DEPARTED if f.id in departed else f.fate, status, airport, basis,
                status is PositionStatus.UNKNOWN, reasons,
            )
        )

    # Engine model.
    for airline in sorted({f.airline for f in flights if f.tail is not None}):
        if airline not in params.min_turnaround_s:
            raise AdapterError(f"no minimum turnaround configured for airline {airline!r}")
    origins = sorted({f.origin for f in flights})
    for airport in origins:
        if airport not in params.departure_rate_per_hour:
            raise AdapterError(f"no departure rate configured for airport {airport!r}")
    activities = tuple(
        Activity(
            id=f.id,
            scheduled_start=f.sched_dep,
            duration=f.duration,
            rate_resource_id=f.origin,
            unit_id=f.tail,
            chain_break_reasons=breaks[f.id].reasons if f.id in breaks else (),
        )
        for f in flights
    )
    tail_airline = {t: chain[0].airline for t, chain in by_tail.items()}
    model = Model(
        t0=t0,
        activities=activities,
        unit_resources=tuple(UnitResource(t, params.min_turnaround_s[a]) for t, a in sorted(tail_airline.items())),
        rate_resources=tuple(RateResource(a, params.departure_rate_per_hour[a]) for a in origins),
        fixed_outcomes=tuple(fixed),
    )

    entities, dependencies = _network(flights, notes, valid_pred, tail_airline, params)
    check_dependency_endpoints(entities, dependencies)
    chain_breaks = tuple(breaks[k] for k in sorted(breaks))
    return AdapterOutput(
        model, tuple(notes), chain_breaks, entities, dependencies,
        _quality(notes, chain_breaks, len(placed_markers), len(unplaced_markers)),
    )


def build_model(day_df: pd.DataFrame, params: AdapterParams, excluded_df: pd.DataFrame | None = None) -> Model:
    """The engine model alone (design section 6)."""
    return build(day_df, params, excluded_df).model


# --- network rows and data quality ---------------------------------------------------

def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _network(
    flights: list[_Flight],
    notes: list[FlightAnnotation],
    valid_pred: dict[str, _Flight],
    tail_airline: dict[str, str],
    params: AdapterParams,
) -> tuple[tuple[Entity, ...], tuple[Dependency, ...]]:
    entities: list[Entity] = []
    for airport in sorted({f.origin for f in flights} | {f.dest for f in flights}):
        entities.append(Entity(f"airport:{airport}", "airport", {"iata": airport}))
    for tail, airline in sorted(tail_airline.items()):
        entities.append(Entity(f"aircraft:{tail}", "aircraft", {"tail": tail, "airline": airline}))
    for f, n in zip(flights, notes, strict=True):
        entities.append(
            Entity(
                f"flight:{f.id}",
                "flight",
                {
                    "flight_id": f.id,
                    "airline": f.airline,
                    "flight_number": f.number,
                    "tail": f.tail,
                    "origin": f.origin,
                    "dest": f.dest,
                    "sched_dep_utc": _iso(f.sched_dep),
                    "sched_dep_epoch": f.sched_dep,
                    "sched_arr_utc": _iso(f.sched_arr),
                    "fate": n.fate.value,
                    "position_status": None if n.position_status is None else n.position_status.value,
                    "position_airport": n.position_airport,
                    "availability_basis": None if n.availability_basis is None else n.availability_basis.value,
                    "position_unknown": n.position_unknown,
                    "break_reasons": list(n.break_reasons),
                },
            )
        )
    deps: list[Dependency] = []
    for succ_id in sorted(valid_pred):
        pred = valid_pred[succ_id]
        succ = next(f for f in flights if f.id == succ_id)
        assert pred.dest == succ.origin  # a valid link, by construction
        deps.append(
            Dependency(
                f"{AIRCRAFT_ROTATION}:{pred.id}>{succ.id}",
                AIRCRAFT_ROTATION,
                f"flight:{pred.id}",
                f"flight:{succ.id}",
                {
                    "tail": succ.tail,
                    "min_turnaround_s": params.min_turnaround_s[succ.airline],
                    "predecessor_destination": pred.dest,
                    "successor_origin": succ.origin,
                },
                "inferred",
                (),
            )
        )
    for f in flights:
        deps.append(
            Dependency(
                f"{AIRPORT_DEPARTURE_CAPACITY}:{f.id}",
                AIRPORT_DEPARTURE_CAPACITY,
                f"flight:{f.id}",
                f"airport:{f.origin}",
                {"departure_rate_per_hour": params.departure_rate_per_hour[f.origin], "removed": f.removed},
                params.rate_classification,
                (),
            )
        )
    return tuple(entities), tuple(sorted(deps, key=lambda d: (d.type, d.id)))


def check_dependency_endpoints(entities: tuple[Entity, ...], dependencies: tuple[Dependency, ...]) -> None:
    """Requirement 4.6: reject any dependency whose source or target entity does not exist."""
    known = {e.id for e in entities}
    bad = [d.id for d in dependencies if d.source_id not in known or d.target_id not in known]
    if bad:
        raise AdapterError(f"dependencies reference missing entities: {bad}")


def _quality(
    notes: list[FlightAnnotation], breaks: tuple[ChainBreak, ...], placed_markers: int = 0, unplaced_markers: int = 0
) -> DataQuality:
    by_reason = {reason: 0 for reason in BREAK_REASONS}
    for b in breaks:
        for reason in b.reasons:
            by_reason[reason] += 1
    status_counts = Counter(n.position_status.value for n in notes if n.position_status is not None)
    removed = Counter(n.fate.value for n in notes if n.fate in (Fate.CANCELLED, Fate.DIVERTED))
    return DataQuality(
        chain_breaks_by_reason=by_reason,
        position_unknown_flights=sum(1 for n in notes if n.position_unknown),
        position_status_counts={k: status_counts[k] for k in sorted(status_counts)},
        removed_flights={k: removed[k] for k in ("cancelled", "diverted")},
        excluded_row_markers=placed_markers,
        unplaced_excluded_rows=unplaced_markers,
    )
