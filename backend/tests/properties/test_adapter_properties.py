"""Adapter property tests on generated schedules (tasks 6.3 and 6.4, design 11).

Schedules are random over a few airports and tails, so invalid links of every kind are common.
Each property is checked against a restatement of the link rules written here, independently of
the adapter's code.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import pytest
from hypothesis import event, given, note
from hypothesis import strategies as st

from eventweft.domains.aviation import AdapterParams, Fate, PositionStatus, build
from eventweft.domains.aviation.adapter import POSITION_FOR_CHAIN_STATUS
from eventweft.engine import ChainStatus, simulate

pytestmark = pytest.mark.adapter

DAY = datetime(2023, 1, 11, tzinfo=UTC)
T0 = DAY + timedelta(minutes=300)
AIRPORTS = ["AAA", "BBB", "CCC"]
TAIL_AIRLINE = {"T1": "XA", "T2": "XB", "T3": "XA"}
PARAMS = AdapterParams(
    t0_utc=T0,
    departure_rate_per_hour={"AAA": 12, "BBB": 6, "CCC": 20},
    min_turnaround_s={"XA": 1800, "XB": 2400},
    rate_classification="assumed",
)


@dataclass(frozen=True)
class Spec:
    number: int
    airline: str
    tail: str | None
    origin: str
    dest: str
    sched_min: int
    elapsed_min: int
    fate: str  # "ok", "cancelled", "diverted"
    delay_min: int

    @property
    def flight_id(self) -> str:
        return f"20230111-{self.airline}{self.number:04d}-{self.origin}{self.dest}"

    @property
    def sched_dep(self) -> datetime:
        return DAY + timedelta(minutes=self.sched_min)

    @property
    def sched_arr(self) -> datetime:
        return self.sched_dep + timedelta(minutes=self.elapsed_min)


@st.composite
def schedules(draw: st.DrawFn) -> list[Spec]:
    specs = []
    for number in range(1, draw(st.integers(1, 14)) + 1):
        tail = draw(st.sampled_from(["T1", "T2", "T3", "T1", "T2", None]))
        specs.append(
            Spec(
                number=number,
                airline=TAIL_AIRLINE[tail] if tail else draw(st.sampled_from(["XA", "XB"])),
                tail=tail,
                origin=draw(st.sampled_from(AIRPORTS)),
                dest=draw(st.sampled_from(AIRPORTS)),
                sched_min=draw(st.integers(0, 120)) * 5,
                elapsed_min=draw(st.integers(1, 40)) * 5,
                fate=draw(st.sampled_from(["ok", "ok", "ok", "cancelled", "diverted"])),
                delay_min=draw(st.integers(-5, 120)),
            )
        )
    return specs


def frame(specs: list[Spec]) -> pd.DataFrame:
    rows = []
    for s in specs:
        rows.append(
            {
                "FlightDate": "2023-01-11",
                "Reporting_Airline": s.airline,
                "Tail_Number": s.tail,
                "Flight_Number_Reporting_Airline": s.number,
                "Origin": s.origin,
                "Dest": s.dest,
                "CRSElapsedTime": s.elapsed_min,
                "Cancelled": int(s.fate == "cancelled"),
                "Diverted": int(s.fate == "diverted"),
                "sched_dep_utc": pd.Timestamp(s.sched_dep),
                "actual_dep_utc": pd.NaT if s.fate == "cancelled" else pd.Timestamp(s.sched_dep + timedelta(minutes=s.delay_min)),
            }
        )
    return pd.DataFrame(rows)


def expected_reasons(p: Spec, f: Spec) -> tuple[str, ...]:
    """The link rules of design section 6, restated."""
    if p.fate != "ok":
        return ("removed_flight",)
    out = []
    if f.sched_dep < p.sched_arr:
        out.append("schedule_overlap")
    if p.dest != f.origin:
        out.append("origin_mismatch")
    return tuple(out)


def chains(specs: list[Spec]) -> dict[str, list[Spec]]:
    out: dict[str, list[Spec]] = {}
    for s in specs:
        if s.tail is not None:
            out.setdefault(s.tail, []).append(s)
    return {t: sorted(c, key=lambda s: (s.sched_dep, s.flight_id)) for t, c in out.items()}


def observe(specs: list[Spec]) -> None:
    note(repr(specs))
    pairs = [(p, f) for c in chains(specs).values() for p, f in zip(c, c[1:], strict=False) if f.fate == "ok"]
    reasons = [expected_reasons(p, f) for p, f in pairs]
    if () in reasons:
        event("has_valid_link")
    for name in ("removed_flight", "schedule_overlap", "origin_mismatch"):
        if any(name in r for r in reasons):
            event(name)
    if any(len(r) > 1 for r in reasons):
        event("multi_reason")
    if any(s.tail is None for s in specs):
        event("missing_tail")
    if any(s.fate != "ok" for s in specs):
        event("removed_flight_in_schedule")


@given(schedules())
def test_every_dependency_references_existing_entities(specs: list[Spec]) -> None:
    observe(specs)
    out = build(frame(specs), PARAMS)
    ids = [e.id for e in out.entities]
    assert len(set(ids)) == len(ids)
    known = set(ids)
    assert all(d.source_id in known and d.target_id in known for d in out.dependencies)
    assert len({d.id for d in out.dependencies}) == len(out.dependencies)
    capacity = [d for d in out.dependencies if d.type == "airport_departure_capacity"]
    assert len(capacity) == len(specs)  # one per flight, removed or not


@given(schedules())
def test_every_rotation_dependency_and_chain_status_has_matching_airports(specs: list[Spec]) -> None:
    observe(specs)
    out = build(frame(specs), PARAMS)
    by_id = {s.flight_id: s for s in specs}
    for d in out.dependencies:
        if d.type != "aircraft_rotation":
            continue
        p, f = by_id[d.source_id.removeprefix("flight:")], by_id[d.target_id.removeprefix("flight:")]
        assert p.dest == f.origin and p.fate == "ok" and f.sched_dep >= p.sched_arr and p.tail == f.tail
        assert d.params["predecessor_destination"] == d.params["successor_origin"] == f.origin
    chain_flights = {n.flight_id: n for n in out.flights if n.position_status in (
        PositionStatus.CHAIN_OBSERVED_DEPARTURE, PositionStatus.CHAIN_SIMULATED)}
    rotation_targets = {d.target_id.removeprefix("flight:") for d in out.dependencies if d.type == "aircraft_rotation"}
    assert set(chain_flights) == rotation_targets
    for fid, n in chain_flights.items():
        assert n.position_airport == by_id[fid].origin


@given(schedules())
def test_no_break_is_dropped_and_reasons_match_the_rules(specs: list[Spec]) -> None:
    observe(specs)
    out = build(frame(specs), PARAMS)
    breaks = {b.flight_id: b for b in out.chain_breaks}
    notes = {n.flight_id: n for n in out.flights}
    expected_breaks: dict[str, tuple[str, ...]] = {}
    valid: set[str] = set()
    for chain in chains(specs).values():
        for p, f in zip(chain, chain[1:], strict=False):
            if f.fate != "ok":
                continue
            reasons = expected_reasons(p, f)
            if reasons:
                expected_breaks[f.flight_id] = reasons
            else:
                valid.add(f.flight_id)
    assert {k: b.reasons for k, b in breaks.items()} == expected_breaks
    for fid, b in breaks.items():
        n = notes[fid]
        assert n.position_status is PositionStatus.UNKNOWN and n.position_unknown and n.position_airport is None
        assert n.break_reasons == b.reasons
        assert b.reasons == tuple(sorted(b.reasons, key=("removed_flight", "schedule_overlap", "origin_mismatch").index))
        assert (b.predecessor_destination is not None) == ("origin_mismatch" in b.reasons)
        assert ("removed_flight" in b.reasons) <= (len(b.reasons) == 1)
    assert {n.flight_id for n in out.flights if n.position_unknown} == set(breaks)
    for fid in valid:
        assert notes[fid].position_status in (PositionStatus.CHAIN_OBSERVED_DEPARTURE, PositionStatus.CHAIN_SIMULATED)
    counts = out.quality.chain_breaks_by_reason
    for reason in ("removed_flight", "schedule_overlap", "origin_mismatch"):
        assert counts[reason] == sum(reason in r for r in expected_breaks.values())
    assert out.quality.position_unknown_flights == len(expected_breaks)


@given(schedules())
def test_missing_tails_and_removed_flights_never_get_a_position(specs: list[Spec]) -> None:
    observe(specs)
    out = build(frame(specs), PARAMS)
    by_id = {s.flight_id: s for s in specs}
    for n in out.flights:
        s = by_id[n.flight_id]
        if s.fate != "ok":
            assert n.position_status is None and n.availability_basis is None and not n.position_unknown
            assert n.fate in (Fate.CANCELLED, Fate.DIVERTED)
        elif s.tail is None:
            assert n.position_status is PositionStatus.NO_AIRCRAFT_IDENTITY and not n.position_unknown
        if n.position_status in (PositionStatus.UNKNOWN, PositionStatus.SCHEDULE_ONLY, PositionStatus.NO_AIRCRAFT_IDENTITY):
            assert n.position_airport is None
    blob = json.dumps([e.attrs for e in out.entities]).lower()
    assert "confirmed" not in blob


@given(schedules(), st.randoms(use_true_random=False))
def test_row_order_does_not_change_the_output(specs: list[Spec], rng: Any) -> None:
    observe(specs)
    shuffled = list(specs)
    rng.shuffle(shuffled)
    assert build(frame(specs), PARAMS) == build(frame(shuffled), PARAMS)


@given(schedules())
def test_the_engine_agrees_with_the_adapters_chain_analysis(specs: list[Spec]) -> None:
    observe(specs)
    out = build(frame(specs), PARAMS)
    result = simulate(out.model, [], engine_version="prop")
    removed = {s.flight_id for s in specs if s.fate != "ok"}
    assert set(result.removed_activity_ids) == removed
    assert {a.activity_id for a in result.activities} == {s.flight_id for s in specs} - removed
    notes = {n.flight_id: n for n in out.flights}
    for a in result.activities:
        n = notes[a.activity_id]
        assert POSITION_FOR_CHAIN_STATUS[a.chain_status] is n.position_status
        assert a.availability_basis is n.availability_basis
        if a.chain_status is ChainStatus.BROKEN:
            assert a.chain_break_reasons == n.break_reasons

# --- excluded rows that carry a tail number break that tail's chain ------------------------------------------------

@dataclass(frozen=True)
class MarkerSpec:
    tail: str | None
    sched_min: int | None  # None: the row has no scheduled departure
    airline: str
    number: int
    origin: str
    dest: str

    @property
    def marker_id(self) -> str:
        return f"20230111-{self.airline}{self.number:04d}-{self.origin}{self.dest}"

    @property
    def sched_dep(self) -> datetime | None:
        return None if self.sched_min is None else DAY + timedelta(minutes=self.sched_min)


marker_specs = st.lists(
    st.builds(
        MarkerSpec,
        tail=st.sampled_from(["T1", "T2", "T3", "T1", "TX", None]),  # TX flies no flight that day
        sched_min=st.one_of(st.integers(0, 120).map(lambda n: n * 5), st.integers(0, 120).map(lambda n: n * 5), st.none()),
        airline=st.sampled_from(["XA", "XB"]),
        number=st.integers(50, 59),
        origin=st.sampled_from(AIRPORTS),
        dest=st.sampled_from(AIRPORTS),
    ),
    max_size=5,
    unique_by=lambda m: m.marker_id,
)


def excluded_frame(markers: list[MarkerSpec]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Tail_Number": m.tail,
                "sched_dep_utc": pd.NaT if m.sched_dep is None else pd.Timestamp(m.sched_dep),
                "FlightDate": "2023-01-11",
                "Reporting_Airline": m.airline,
                "Flight_Number_Reporting_Airline": str(m.number),
                "Origin": m.origin,
                "Dest": m.dest,
                "exclusion_reasons": "missing_crs_elapsed_time",
            }
            for m in markers
        ],
        columns=["Tail_Number", "sched_dep_utc", "FlightDate", "Reporting_Airline", "Flight_Number_Reporting_Airline", "Origin", "Dest", "exclusion_reasons"],
    )


def expected_breaks_with_markers(specs: list[Spec], markers: list[MarkerSpec]) -> dict[str, tuple[str, ...]]:
    """The rules restated: markers sit in their tail's chain, ordered by (time, id) with a marker before a flight on a tie."""
    expected: dict[str, tuple[str, ...]] = {}
    for tail, flights in chains(specs).items():
        mine = [m for m in markers if m.tail == tail]
        unplaced = [m for m in mine if m.sched_min is None]
        items: list[tuple[datetime, str, int, Any]] = [(f.sched_dep, f.flight_id, 1, f) for f in flights]
        items += [(m.sched_dep, m.marker_id, 0, m) for m in mine if m.sched_dep is not None]  # type: ignore[misc]
        items.sort(key=lambda x: x[:3])
        previous: Any = None
        for _, _, _, item in items:
            if isinstance(item, Spec) and item.fate == "ok":
                if unplaced:
                    expected[item.flight_id] = ("excluded_row",)
                elif isinstance(previous, MarkerSpec):
                    expected[item.flight_id] = ("excluded_row",)
                elif previous is not None and (reasons := expected_reasons(previous, item)):
                    expected[item.flight_id] = reasons
            previous = item
    return expected


@given(schedules(), marker_specs)
def test_excluded_rows_with_a_tail_break_exactly_the_flights_after_them(specs: list[Spec], markers: list[MarkerSpec]) -> None:
    note(repr((specs, markers)))
    if any(m.tail for m in markers):
        event("markers_with_a_tail")
    if any(m.tail and m.sched_min is None for m in markers):
        event("unplaced_marker")
    base = build(frame(specs), PARAMS)
    out = build(frame(specs), PARAMS, excluded_frame(markers))
    expected = expected_breaks_with_markers(specs, markers)
    assert {b.flight_id: b.reasons for b in out.chain_breaks} == expected
    if any("excluded_row" in r for r in expected.values()):
        event("an_excluded_row_broke_a_chain")
    notes = {n.flight_id: n for n in out.flights}
    base_notes = {n.flight_id: n for n in base.flights}
    for fid, n in notes.items():
        if expected.get(fid) == ("excluded_row",):
            assert n.position_status is PositionStatus.UNKNOWN and n.position_unknown and n.position_airport is None
            assert n.break_reasons == ("excluded_row",)
        else:
            assert n == base_notes[fid], fid  # a flight no marker touches is exactly as before
    counts = out.quality.chain_breaks_by_reason
    assert counts["excluded_row"] == sum(r == ("excluded_row",) for r in expected.values())
    assert out.quality.position_unknown_flights == sum(n.position_unknown for n in out.flights)


@given(schedules(), marker_specs)
def test_a_marker_is_never_an_activity_an_entity_or_a_dependency(specs: list[Spec], markers: list[MarkerSpec]) -> None:
    note(repr((specs, markers)))
    base = build(frame(specs), PARAMS)
    out = build(frame(specs), PARAMS, excluded_frame(markers))
    assert [a.id for a in out.model.activities] == [a.id for a in base.model.activities]
    assert out.model.unit_resources == base.model.unit_resources and out.model.rate_resources == base.model.rate_resources
    assert out.model.fixed_outcomes == base.model.fixed_outcomes
    assert [e.id for e in out.entities] == [e.id for e in base.entities]
    marker_ids = {m.marker_id for m in markers} - {s.flight_id for s in specs}
    blob = json.dumps([e.attrs for e in out.entities] + [d.params for d in out.dependencies]) + "".join(d.id for d in out.dependencies)
    assert not any(i in blob for i in marker_ids)
    assert {d.id for d in out.dependencies} <= {d.id for d in base.dependencies}  # markers only remove rotation links
    assert all(d.type != "aircraft_rotation" or d.target_id.removeprefix("flight:") not in {b.flight_id for b in out.chain_breaks}
               for d in out.dependencies)  # fmt: skip


@given(schedules(), marker_specs, st.randoms(use_true_random=False))
def test_the_engine_agrees_and_the_order_of_excluded_rows_does_not_matter(specs: list[Spec], markers: list[MarkerSpec], rng: Any) -> None:
    note(repr((specs, markers)))
    out = build(frame(specs), PARAMS, excluded_frame(markers))
    shuffled = list(markers)
    rng.shuffle(shuffled)
    assert build(frame(specs), PARAMS, excluded_frame(shuffled)) == out
    result = simulate(out.model, [], engine_version="prop")
    notes = {n.flight_id: n for n in out.flights}
    for a in result.activities:
        n = notes[a.activity_id]
        assert POSITION_FOR_CHAIN_STATUS[a.chain_status] is n.position_status
        if a.chain_status is ChainStatus.BROKEN:
            assert a.chain_break_reasons == n.break_reasons
