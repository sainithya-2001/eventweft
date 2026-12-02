"""Aviation adapter on the hand-built fixture (tasks 6.2, 6.3, 6.4; requirements 4.1 to 4.6, 6.2 to 6.4, 6.13, 6.14).

The expected model below was approved before it was written here. Times are Unix epoch seconds on
the UTC axis, and `scheduled start = 1673395200 + 3600 h + 60 m` for the UTC clock time h:m on
2023-01-11 (1673395200 is 2023-01-11T00:00Z). Durations are CRSElapsedTime x 60.

Fixture rows, with the short names used in this file (F1 = 20230111-AA0101-JFKORD and so on):
  N101AA  F1 JFK>ORD departed before T0 | F2 ORD>LAX valid link, F1 departed | F3 LAX>JFK valid link, F2 simulated
  N102AA  F4 ORD>JFK | F5 LAX>ORD origin mismatch (F4 arrives at JFK)
  N103AA  F6 JFK>LAX cancelled | F7 ORD>JFK after a removed flight (airports also differ)
  N104DL  F8 LAX>ORD | F9 JFK>LAX departs 16:00Z before F8 arrives 17:20Z and from the wrong airport
  N105DL  F10 ORD>JFK cancelled | F11 JFK>LAX departs 17:00Z before F10's scheduled arrival 18:00Z
  N106DL  F14 JFK>ORD diverted | F15 ORD>JFK, airports match F14's route
  no tail F12 JFK>ORD delayed past T0 (30 min of pre-T0 backlog) | F13 ORD>JFK departed before T0
T0 = 12:30Z = 1673440200. Rates: JFK 12, ORD 12, LAX 6 per hour. Turnaround: AA 2700 s, DL 2400 s.
A removed predecessor gives `removed_flight` alone: overlap and mismatch are not evaluated against it.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from eventweft.domains.aviation import (
    AdapterError,
    AdapterOutput,
    AdapterParams,
    Fate,
    PositionStatus,
    build,
    build_model,
    check_dependency_endpoints,
)
from eventweft.domains.aviation.adapter import POSITION_FOR_CHAIN_STATUS
from eventweft.engine import (
    Activity,
    AvailabilityBasis,
    ChainStatus,
    FixedKind,
    FixedOutcome,
    RateResource,
    Shock,
    UnitResource,
    simulate,
)

pytestmark = pytest.mark.adapter

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "aviation" / "bts_day_fixture_normalized.csv"
T0 = 1673440200
PARAMS = AdapterParams(
    t0_utc=datetime(2023, 1, 11, 12, 30, tzinfo=UTC),
    departure_rate_per_hour={"JFK": 12, "ORD": 12, "LAX": 6},
    min_turnaround_s={"AA": 2700, "DL": 2400},
    rate_classification="assumed",
)

ID = {
    "F1": "20230111-AA0101-JFKORD", "F2": "20230111-AA0102-ORDLAX", "F3": "20230111-AA0103-LAXJFK",
    "F4": "20230111-AA0201-ORDJFK", "F5": "20230111-AA0202-LAXORD", "F6": "20230111-AA0301-JFKLAX",
    "F7": "20230111-AA0302-ORDJFK", "F8": "20230111-DL0401-LAXORD", "F9": "20230111-DL0402-JFKLAX",
    "F10": "20230111-DL0501-ORDJFK", "F11": "20230111-DL0502-JFKLAX", "F12": "20230111-DL0601-JFKORD",
    "F13": "20230111-DL0602-ORDJFK", "F14": "20230111-DL0701-JFKORD", "F15": "20230111-DL0702-ORDJFK",
}  # fmt: skip
NAME = {v: k for k, v in ID.items()}


def load() -> pd.DataFrame:
    df = pd.read_csv(FIXTURE, dtype=str, keep_default_na=False)
    for c in ("sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc"):
        df[c] = pd.to_datetime(df[c].replace("", pd.NA), utc=True)
    df["Tail_Number"] = df["Tail_Number"].replace("", pd.NA)
    return df


@pytest.fixture(scope="module")
def out() -> AdapterOutput:
    return build(load(), PARAMS)


# (unit, rate resource, scheduled start, duration, break reasons passed to the engine)
EXPECTED_ACTIVITIES = {
    "F1": ("N101AA", "JFK", 1673434800, 9000, ()),
    "F2": ("N101AA", "ORD", 1673449200, 16200, ()),
    "F3": ("N101AA", "LAX", 1673467200, 18000, ()),
    "F4": ("N102AA", "ORD", 1673442000, 7200, ()),
    "F5": ("N102AA", "LAX", 1673460000, 12600, ("origin_mismatch",)),
    "F6": ("N103AA", "JFK", 1673442000, 23400, ()),
    "F7": ("N103AA", "ORD", 1673467200, 7200, ("removed_flight",)),
    "F8": ("N104DL", "LAX", 1673445600, 12000, ()),
    "F9": ("N104DL", "JFK", 1673452800, 21600, ("schedule_overlap", "origin_mismatch")),
    "F10": ("N105DL", "ORD", 1673452800, 7200, ()),
    "F11": ("N105DL", "JFK", 1673456400, 21600, ("removed_flight",)),
    "F12": (None, "JFK", 1673438400, 9000, ()),
    "F13": (None, "ORD", 1673436600, 7200, ()),
    "F14": ("N106DL", "JFK", 1673445600, 9000, ()),
    "F15": ("N106DL", "ORD", 1673467200, 7200, ("removed_flight",)),
}  # fmt: skip

# (fate, position status, position airport, availability basis, position_unknown, reasons)
S, U, N = PositionStatus.SCHEDULE_ONLY, PositionStatus.UNKNOWN, PositionStatus.NO_AIRCRAFT_IDENTITY
OBS, SIM = PositionStatus.CHAIN_OBSERVED_DEPARTURE, PositionStatus.CHAIN_SIMULATED
ASSUMED, ENDGAP, FREE = (
    AvailabilityBasis.ASSUMED_AT_SCHEDULED_START,
    AvailabilityBasis.PREDECESSOR_END_PLUS_GAP,
    AvailabilityBasis.UNCONSTRAINED,
)
EXPECTED_NOTES = {
    "F1": (Fate.DEPARTED, S, None, ASSUMED, False, ()),
    "F2": (Fate.SIMULATED, OBS, "ORD", ENDGAP, False, ()),
    "F3": (Fate.SIMULATED, SIM, "LAX", ENDGAP, False, ()),
    "F4": (Fate.SIMULATED, S, None, ASSUMED, False, ()),
    "F5": (Fate.SIMULATED, U, None, ASSUMED, True, ("origin_mismatch",)),
    "F6": (Fate.CANCELLED, None, None, None, False, ()),
    "F7": (Fate.SIMULATED, U, None, ASSUMED, True, ("removed_flight",)),
    "F8": (Fate.SIMULATED, S, None, ASSUMED, False, ()),
    "F9": (Fate.SIMULATED, U, None, ASSUMED, True, ("schedule_overlap", "origin_mismatch")),
    "F10": (Fate.CANCELLED, None, None, None, False, ()),
    "F11": (Fate.SIMULATED, U, None, ASSUMED, True, ("removed_flight",)),
    "F12": (Fate.SIMULATED, N, None, FREE, False, ()),
    "F13": (Fate.DEPARTED, N, None, FREE, False, ()),
    "F14": (Fate.DIVERTED, None, None, None, False, ()),
    "F15": (Fate.SIMULATED, U, None, ASSUMED, True, ("removed_flight",)),
}  # fmt: skip


# --- 6.2: the engine model -----------------------------------------------------------

def test_activities_match_the_approved_model(out: AdapterOutput) -> None:
    got = {
        NAME[a.id]: (a.unit_id, a.rate_resource_id, a.scheduled_start, a.duration, a.chain_break_reasons)
        for a in out.model.activities
    }
    assert got == EXPECTED_ACTIVITIES


def test_model_resources_and_fixed_outcomes(out: AdapterOutput) -> None:
    m = out.model
    assert m.t0 == T0
    assert m.rate_resources == tuple(sorted((RateResource("JFK", 12), RateResource("LAX", 6), RateResource("ORD", 12)), key=lambda r: r.id))
    assert m.unit_resources == (
        UnitResource("N101AA", 2700), UnitResource("N102AA", 2700), UnitResource("N103AA", 2700),
        UnitResource("N104DL", 2400), UnitResource("N105DL", 2400), UnitResource("N106DL", 2400),
    )  # fmt: skip
    expected = [
        FixedOutcome(ID["F1"], FixedKind.DEPARTED, 1673435400),
        FixedOutcome(ID["F6"], FixedKind.REMOVED),
        FixedOutcome(ID["F10"], FixedKind.REMOVED),
        FixedOutcome(ID["F13"], FixedKind.DEPARTED, 1673436600),
        FixedOutcome(ID["F14"], FixedKind.REMOVED),
    ]
    assert list(m.fixed_outcomes) == sorted(expected, key=lambda f: f.activity_id)


def test_build_model_returns_the_same_model(out: AdapterOutput) -> None:
    assert build_model(load(), PARAMS) == out.model


def test_f12_is_delayed_past_t0_so_it_is_simulated_with_backlog(out: AdapterOutput) -> None:
    assert all(f.activity_id != ID["F12"] for f in out.model.fixed_outcomes)
    result = simulate(out.model, [], engine_version="test")
    f12 = next(a for a in result.activities if a.activity_id == ID["F12"])
    assert (f12.pre_t0_backlog, f12.sim_start) == (1800, T0)  # scheduled 12:00Z, T0 12:30Z


def test_engine_agrees_with_the_adapters_position_statuses(out: AdapterOutput) -> None:
    result = simulate(out.model, [], engine_version="test")
    by_id = {a.activity_id: a for a in result.activities}
    removed = {n.flight_id for n in out.flights if n.fate in (Fate.CANCELLED, Fate.DIVERTED)}
    assert set(result.removed_activity_ids) == removed == {ID["F6"], ID["F10"], ID["F14"]}
    assert set(by_id) == {n.flight_id for n in out.flights} - removed
    for n in out.flights:
        if n.flight_id in removed:
            continue
        r = by_id[n.flight_id]
        assert POSITION_FOR_CHAIN_STATUS[r.chain_status] is n.position_status, NAME[n.flight_id]
        assert r.availability_basis is n.availability_basis, NAME[n.flight_id]
        if r.chain_status is ChainStatus.BROKEN:
            assert r.chain_break_reasons == n.break_reasons


def test_valid_link_uses_the_predecessors_observed_end_plus_the_turnaround(out: AdapterOutput) -> None:
    by_id = {a.activity_id: a for a in simulate(out.model, [], engine_version="test").activities}
    f1, f2 = by_id[ID["F1"]], by_id[ID["F2"]]
    assert f1.fixed and f1.sim_end == 1673435400 + 9000
    assert f2.unit_ready == f1.sim_end + 2700 == 1673447100  # before the schedule at 1673449200
    assert f2.ready == 1673449200 and f2.rotation_wait == 0


def test_after_removed_flights_are_ready_at_their_scheduled_start(out: AdapterOutput) -> None:
    by_id = {a.activity_id: a for a in simulate(out.model, [], engine_version="test").activities}
    for name in ("F7", "F11", "F15"):
        a = by_id[ID[name]]
        assert a.chain_status is ChainStatus.AFTER_REMOVED and a.unit_ready == a.scheduled_start


# --- position status and flags -----------------------------------------------------------

def test_annotations_match_the_approved_table(out: AdapterOutput) -> None:
    got = {
        NAME[n.flight_id]: (n.fate, n.position_status, n.position_airport, n.availability_basis,
                            n.position_unknown, n.break_reasons)
        for n in out.flights
    }  # fmt: skip
    assert got == EXPECTED_NOTES


def test_position_airport_is_set_only_for_chain_statuses(out: AdapterOutput) -> None:
    for n in out.flights:
        has_airport = n.position_airport is not None
        assert has_airport == (n.position_status in (OBS, SIM)), n.flight_id
        if has_airport:
            assert n.position_airport == n.origin


def test_no_unknown_status_carries_a_location_or_the_word_confirmed(out: AdapterOutput) -> None:
    for n in out.flights:
        if n.position_status in (U, S, N):
            assert n.position_airport is None
    blob = json.dumps([e.attrs for e in out.entities] + [d.params for d in out.dependencies]).lower()
    assert "confirmed" not in blob
    assert not {"confirmed", "observed", "located"} & {str(n.position_status) for n in out.flights}
    for e in out.entities:
        if e.type == "flight" and e.attrs["position_status"] in ("unknown", "schedule_only", "no_aircraft_identity"):
            assert e.attrs["position_airport"] is None


# --- 6.4: chain breaks and counts ---------------------------------------------------------

def test_chain_breaks_are_structured_and_ordered(out: AdapterOutput) -> None:
    got = {
        NAME[b.flight_id]: (NAME[b.predecessor_id], b.tail, b.reasons, b.predecessor_destination, b.successor_origin)
        for b in out.chain_breaks
    }
    assert got == {
        "F5": ("F4", "N102AA", ("origin_mismatch",), "JFK", "LAX"),
        "F7": ("F6", "N103AA", ("removed_flight",), None, None),
        "F9": ("F8", "N104DL", ("schedule_overlap", "origin_mismatch"), "ORD", "JFK"),
        "F11": ("F10", "N105DL", ("removed_flight",), None, None),
        "F15": ("F14", "N106DL", ("removed_flight",), None, None),
    }
    assert [b.flight_id for b in out.chain_breaks] == sorted(b.flight_id for b in out.chain_breaks)


def test_a_removed_predecessor_gives_only_removed_flight(out: AdapterOutput) -> None:
    # F7 differs in origin from its removed predecessor, and F11 overlaps it: neither is evaluated.
    reasons = {NAME[b.flight_id]: b.reasons for b in out.chain_breaks}
    assert reasons["F7"] == ("removed_flight",) and reasons["F11"] == ("removed_flight",)
    assert reasons["F15"] == ("removed_flight",)  # a diverted predecessor is removed too


def test_multi_reason_breaks_use_the_fixed_order(out: AdapterOutput) -> None:
    f9 = next(b for b in out.chain_breaks if b.flight_id == ID["F9"])
    assert f9.reasons == ("schedule_overlap", "origin_mismatch")


def test_data_quality_counts(out: AdapterOutput) -> None:
    q = out.quality
    assert q.chain_breaks_by_reason == {"removed_flight": 3, "schedule_overlap": 1, "origin_mismatch": 2, "excluded_row": 0}
    assert (q.excluded_row_markers, q.unplaced_excluded_rows) == (0, 0)
    assert q.position_unknown_flights == 5
    assert q.position_status_counts == {
        "chain_observed_departure": 1, "chain_simulated": 1, "no_aircraft_identity": 2,
        "schedule_only": 3, "unknown": 5,
    }  # fmt: skip
    assert q.removed_flights == {"cancelled": 2, "diverted": 1}
    # Reason entries (6) exceed flagged flights (5) because F9 has two reasons.
    assert sum(q.chain_breaks_by_reason.values()) == 6 and len(out.chain_breaks) == 5


def test_missing_tail_gives_no_link_and_no_break(out: AdapterOutput) -> None:
    assert not {ID["F12"], ID["F13"]} & {b.flight_id for b in out.chain_breaks}
    assert not any(ID["F12"] in d.id or ID["F13"] in d.id for d in out.dependencies if d.type == "aircraft_rotation")


# --- 6.3: Entity and Dependency rows --------------------------------------------------------

def test_entities(out: AdapterOutput) -> None:
    by_type: dict[str, list[str]] = {}
    for e in out.entities:
        by_type.setdefault(e.type, []).append(e.id)
    assert by_type["airport"] == ["airport:JFK", "airport:LAX", "airport:ORD"]
    assert by_type["aircraft"] == [f"aircraft:N10{i}{c}" for i, c in ((1, "AA"), (2, "AA"), (3, "AA"), (4, "DL"), (5, "DL"), (6, "DL"))]
    assert by_type["flight"] == sorted(f"flight:{v}" for v in ID.values())
    assert len(out.entities) == 24
    assert len({e.id for e in out.entities}) == 24


def test_flight_entity_attributes(out: AdapterOutput) -> None:
    f9 = next(e for e in out.entities if e.id == f"flight:{ID['F9']}")
    assert f9.attrs["sched_dep_utc"] == "2023-01-11T16:00:00Z" and f9.attrs["sched_dep_epoch"] == 1673452800
    assert f9.attrs["sched_arr_utc"] == "2023-01-11T22:00:00Z"
    assert f9.attrs["position_status"] == "unknown" and f9.attrs["position_unknown"] is True
    assert f9.attrs["break_reasons"] == ["schedule_overlap", "origin_mismatch"]
    f3 = next(e for e in out.entities if e.id == f"flight:{ID['F3']}")
    assert f3.attrs["sched_arr_utc"] == "2023-01-12T01:00:00Z"  # crosses UTC midnight


def test_rotation_dependencies_exist_only_for_valid_links(out: AdapterOutput) -> None:
    rotations = [d for d in out.dependencies if d.type == "aircraft_rotation"]
    assert [(d.source_id, d.target_id) for d in rotations] == [
        (f"flight:{ID['F1']}", f"flight:{ID['F2']}"),
        (f"flight:{ID['F2']}", f"flight:{ID['F3']}"),
    ]
    for d in rotations:
        assert d.classification == "inferred" and d.evidence_claim_ids == ()
        assert d.params["predecessor_destination"] == d.params["successor_origin"]
        assert d.params["min_turnaround_s"] == 2700 and d.params["tail"] == "N101AA"


def test_every_flight_has_a_departure_rate_dependency_on_its_origin(out: AdapterOutput) -> None:
    caps = {d.source_id: d for d in out.dependencies if d.type == "airport_departure_capacity"}
    assert len(caps) == 15
    rate = {"JFK": 12, "ORD": 12, "LAX": 6}
    for name, (_, origin, *_rest) in EXPECTED_ACTIVITIES.items():
        d = caps[f"flight:{ID[name]}"]
        assert d.target_id == f"airport:{origin}"
        assert d.params == {"departure_rate_per_hour": rate[origin], "removed": name in ("F6", "F10", "F14")}
        assert d.classification == "assumed" and d.evidence_claim_ids == ()


def test_dependency_totals_and_endpoints(out: AdapterOutput) -> None:
    assert len(out.dependencies) == 17
    assert len({d.id for d in out.dependencies}) == 17
    check_dependency_endpoints(out.entities, out.dependencies)


def test_a_dependency_with_a_missing_endpoint_is_rejected(out: AdapterOutput) -> None:
    from dataclasses import replace

    bad = replace(out.dependencies[0], target_id="flight:does-not-exist")
    with pytest.raises(AdapterError, match="missing entities"):
        check_dependency_endpoints(out.entities, (bad, *out.dependencies[1:]))


def test_rate_classification_follows_the_parameters() -> None:
    inferred = AdapterParams(PARAMS.t0_utc, PARAMS.departure_rate_per_hour, PARAMS.min_turnaround_s, "inferred")
    deps = build(load(), inferred).dependencies
    assert {d.classification for d in deps if d.type == "airport_departure_capacity"} == {"inferred"}


# --- determinism and refusals -------------------------------------------------------------------

def test_row_order_does_not_change_the_output(out: AdapterOutput) -> None:
    df = load()
    assert build(df.iloc[::-1].reset_index(drop=True), PARAMS) == out
    assert build(df.sample(frac=1.0, random_state=7).reset_index(drop=True), PARAMS) == out


def test_missing_rate_or_turnaround_is_an_error_not_a_guess() -> None:
    no_rate = AdapterParams(PARAMS.t0_utc, {"JFK": 12, "ORD": 12}, PARAMS.min_turnaround_s, "assumed")
    with pytest.raises(AdapterError, match="LAX"):
        build(load(), no_rate)
    no_gap = AdapterParams(PARAMS.t0_utc, PARAMS.departure_rate_per_hour, {"AA": 2700}, "assumed")
    with pytest.raises(AdapterError, match="DL"):
        build(load(), no_gap)


def test_rows_missing_required_fields_are_refused() -> None:
    df = load()
    df.loc[2, "sched_dep_utc"] = pd.NaT
    with pytest.raises(AdapterError, match="required fields"):
        build(df, PARAMS)
    df = load()
    df.loc[0, "actual_dep_utc"] = pd.NaT  # operated, but no actual departure
    with pytest.raises(AdapterError, match="actual departure"):
        build(df, PARAMS)


def test_duplicate_flight_ids_and_naive_timestamps_are_refused() -> None:
    df = load()
    with pytest.raises(AdapterError, match="duplicate"):
        build(pd.concat([df, df.iloc[[0]]], ignore_index=True), PARAMS)
    df = load()
    df["sched_dep_utc"] = df["sched_dep_utc"].dt.tz_localize(None)
    with pytest.raises(AdapterError, match="timezone-aware"):
        build(df, PARAMS)


def test_a_tail_shared_by_two_airlines_is_refused() -> None:
    df = load()
    df.loc[df["Flight_Number_Reporting_Airline"] == "102", "Reporting_Airline"] = "DL"
    with pytest.raises(AdapterError, match="more than one airline"):
        build(df, PARAMS)


def test_activities_are_engine_activities_only() -> None:
    out = build(load(), PARAMS)
    assert all(isinstance(a, Activity) for a in out.model.activities)

# --- the T0 boundary ---------------------------------------------------------------------------

def with_actual_departure(epoch: int) -> pd.DataFrame:
    df = load()
    row = df["Flight_Number_Reporting_Airline"] == "601"  # F12, scheduled 12:00Z, JFK
    df.loc[row, "actual_dep_utc"] = pd.Timestamp(epoch, unit="s", tz="UTC")
    return df


def test_a_flight_departing_exactly_at_t0_is_simulated_and_queued_at_t0() -> None:
    out = build(with_actual_departure(T0), PARAMS)
    f12 = ID["F12"]
    assert all(f.activity_id != f12 for f in out.model.fixed_outcomes)  # not FixedOutcome(departed)
    assert next(n for n in out.flights if n.flight_id == f12).fate is Fate.SIMULATED

    stop_end = T0 + 1800
    result = simulate(out.model, [Shock("ground_stop:JFK", "JFK", T0, stop_end)], engine_version="test")
    activity = next(a for a in result.activities if a.activity_id == f12)
    assert not activity.fixed
    events = [json.loads(e) for e in result.event_trace]
    requests = [e for e in events if e[3] == "request" and e[4] == f12]
    assert [(e[0], e[2]) for e in requests] == [(T0, [1673438400, 1673438400, f12])]  # queued at T0, true key kept
    assert not [e for e in events if e[3] == "grant" and e[0] == T0 and e[4] == "JFK"]  # blocked at T0
    # The stop covers [T0, T0 + 1800), so the grant is at its end. The 1800 s before T0 is backlog.
    assert (activity.sim_start, activity.pre_t0_backlog, activity.outage_hold) == (stop_end, 1800, 1800)


def test_a_flight_departing_one_second_before_t0_is_fixed() -> None:
    out = build(with_actual_departure(T0 - 1), PARAMS)
    fixed = {f.activity_id: f for f in out.model.fixed_outcomes}
    assert fixed[ID["F12"]] == FixedOutcome(ID["F12"], FixedKind.DEPARTED, T0 - 1)
    assert next(n for n in out.flights if n.flight_id == ID["F12"]).fate is Fate.DEPARTED

# --- excluded rows that carry a tail break that tail's chain ------------------------------------------------------

def excluded(*rows: dict[str, object], **one: object) -> pd.DataFrame:
    """Excluded rows as ingestion writes them: dicts, or one row as keyword arguments. Needs Tail_Number and sched_dep_utc."""
    rows = (*rows, one) if one else rows
    base: dict[str, object] = {
        "Tail_Number": None, "sched_dep_utc": pd.NaT, "FlightDate": "2023-01-11", "Reporting_Airline": "AA",
        "Flight_Number_Reporting_Airline": "150", "Origin": "ORD", "Dest": "LAX",
        "exclusion_reasons": "missing_crs_elapsed_time",
    }  # fmt: skip
    return pd.DataFrame([{**base, **r} for r in rows])


def zt(clock: str) -> pd.Timestamp:
    return pd.Timestamp(f"2023-01-11T{clock}:00Z")


def note(out: AdapterOutput, short: str) -> Any:
    return next(n for n in out.flights if n.flight_id == ID[short])


def same_apart_from_markers(a: AdapterOutput, b: AdapterOutput) -> bool:
    return (a.model, a.flights, a.chain_breaks, a.entities, a.dependencies) == (
        b.model, b.flights, b.chain_breaks, b.entities, b.dependencies
    )  # fmt: skip


def test_an_excluded_row_with_a_tail_breaks_the_chain_so_the_next_flight_is_position_unknown() -> None:
    base = build(load(), PARAMS)
    # N101AA flies F1 (06:00 local, 11:00Z), F2 (15:00Z), F3 (20:00Z). An excluded row sits between F2 and F3.
    out = build(load(), PARAMS, excluded(Tail_Number="N101AA", sched_dep_utc=zt("17:00")))
    f3, before = note(out, "F3"), note(base, "F3")
    assert (before.position_status, before.position_airport) == (SIM, "LAX")  # linked to F2 without the marker
    assert (f3.position_status, f3.position_airport, f3.position_unknown) == (U, None, True)
    assert f3.break_reasons == ("excluded_row",) and f3.availability_basis is ASSUMED
    brk = next(b for b in out.chain_breaks if b.flight_id == ID["F3"])
    assert brk == type(brk)(ID["F3"], "20230111-AA0150-ORDLAX", "N101AA", ("excluded_row",), None, None)
    assert not any(d.target_id == f"flight:{ID['F3']}" and d.type == "aircraft_rotation" for d in out.dependencies)
    assert any(d.target_id == f"flight:{ID['F2']}" and d.type == "aircraft_rotation" for d in out.dependencies)  # F1 to F2 stays


def test_the_marker_is_not_an_activity_an_entity_or_a_resource_user() -> None:
    base = build(load(), PARAMS)
    out = build(load(), PARAMS, excluded(Tail_Number="N101AA", sched_dep_utc=zt("17:00")))
    assert len(out.model.activities) == len(base.model.activities) == 15
    assert out.model.unit_resources == base.model.unit_resources and out.model.rate_resources == base.model.rate_resources
    assert out.model.fixed_outcomes == base.model.fixed_outcomes
    assert [e.id for e in out.entities] == [e.id for e in base.entities]
    assert "AA0150" not in json.dumps([e.attrs for e in out.entities] + [d.params for d in out.dependencies])
    changed = [(a.id, a.chain_break_reasons) for a, b in zip(out.model.activities, base.model.activities, strict=True) if a != b]
    assert changed == [(ID["F3"], ("excluded_row",))]  # only the flight after the marker differs
    assert len(out.dependencies) == len(base.dependencies) - 1  # the one rotation link that was cut


def test_the_engine_sees_a_declared_break_and_agrees_with_the_adapter() -> None:
    out = build(load(), PARAMS, excluded(Tail_Number="N101AA", sched_dep_utc=zt("17:00")))
    result = simulate(out.model, [], engine_version="test")
    f3 = next(a for a in result.activities if a.activity_id == ID["F3"])
    assert f3.chain_status is ChainStatus.BROKEN and f3.chain_break_reasons == ("excluded_row",)
    assert POSITION_FOR_CHAIN_STATUS[f3.chain_status] is U and f3.unit_ready == f3.scheduled_start  # assumed at its schedule


def test_excluded_rows_without_a_tail_change_nothing() -> None:
    base = build(load(), PARAMS)
    for tail in (None, "", float("nan"), "  "):
        out = build(load(), PARAMS, excluded(Tail_Number=tail, sched_dep_utc=zt("17:00")))
        assert out == base
    assert build(load(), PARAMS, excluded(Tail_Number=None)) == base
    assert build(load(), PARAMS, None) == build(load(), PARAMS, pd.DataFrame())


def test_a_marker_after_the_last_flight_of_a_tail_changes_no_flight() -> None:
    base = build(load(), PARAMS)
    out = build(load(), PARAMS, excluded(Tail_Number="N101AA", sched_dep_utc=zt("23:00")))
    assert same_apart_from_markers(out, base)
    assert out.quality.excluded_row_markers == 1


def test_a_marker_before_the_first_flight_breaks_the_first_flight() -> None:
    out = build(load(), PARAMS, excluded(Tail_Number="N101AA", sched_dep_utc=zt("10:00")))
    assert (note(out, "F1").position_status, note(out, "F1").break_reasons) == (U, ("excluded_row",))
    assert note(out, "F2").position_status is OBS  # F1 to F2 is still a valid link


def test_a_marker_after_a_removed_flight_gives_excluded_row_not_removed_flight() -> None:
    # N103AA: F6 (cancelled, 13:00Z), then F7 (20:00Z).
    after = build(load(), PARAMS, excluded(Tail_Number="N103AA", sched_dep_utc=zt("14:00")))
    assert note(after, "F7").break_reasons == ("excluded_row",)  # the marker is F7's immediate predecessor
    before = build(load(), PARAMS, excluded(Tail_Number="N103AA", sched_dep_utc=zt("12:00")))
    assert note(before, "F7").break_reasons == ("removed_flight",)  # F6 is still its immediate predecessor


def test_a_marker_is_not_checked_for_overlap_or_mismatch() -> None:
    # F5 (N102AA) breaks with origin_mismatch against F4. A marker between them leaves only excluded_row.
    out = build(load(), PARAMS, excluded(Tail_Number="N102AA", sched_dep_utc=zt("15:30")))
    assert note(out, "F5").break_reasons == ("excluded_row",)
    earlier = build(load(), PARAMS, excluded(Tail_Number="N102AA", sched_dep_utc=zt("12:00")))  # before F4 instead
    assert note(earlier, "F4").break_reasons == ("excluded_row",)
    assert note(earlier, "F5").break_reasons == ("origin_mismatch",)  # F5 still follows F4 directly


def test_a_marker_with_no_scheduled_departure_breaks_every_flight_on_its_tail() -> None:
    out = build(load(), PARAMS, excluded(Tail_Number="N102AA"))
    assert [note(out, s).break_reasons for s in ("F4", "F5")] == [("excluded_row",), ("excluded_row",)]
    assert [note(out, s).position_status for s in ("F4", "F5")] == [U, U]
    assert out.quality.unplaced_excluded_rows == 1 and out.quality.excluded_row_markers == 0
    assert note(out, "F1").position_status is S  # other tails are untouched
    assert all(b.predecessor_id == "20230111-AA0150-ORDLAX" for b in out.chain_breaks if b.tail == "N102AA")


def test_a_marker_on_a_tail_with_no_flights_that_day_is_ignored() -> None:
    base = build(load(), PARAMS)
    out = build(load(), PARAMS, excluded(Tail_Number="N999ZZ", sched_dep_utc=zt("12:00")))
    assert same_apart_from_markers(out, base) and out.quality.excluded_row_markers == 0


def test_equal_times_are_ordered_by_id_so_the_result_is_deterministic() -> None:
    # F4 (id 20230111-AA0201-ORDJFK) departs 13:00Z. A marker at the same instant goes before or after it by id.
    before = build(load(), PARAMS, excluded(Tail_Number="N102AA", sched_dep_utc=zt("13:00"), Flight_Number_Reporting_Airline="100"))
    assert note(before, "F4").break_reasons == ("excluded_row",) and note(before, "F5").break_reasons == ("origin_mismatch",)
    after = build(load(), PARAMS, excluded(Tail_Number="N102AA", sched_dep_utc=zt("13:00"), Flight_Number_Reporting_Airline="900"))
    assert note(after, "F4").break_reasons == () and note(after, "F5").break_reasons == ("excluded_row",)


def test_excluded_row_counts_in_the_data_quality_report() -> None:
    out = build(
        load(), PARAMS,
        excluded(
            {"Tail_Number": "N101AA", "sched_dep_utc": zt("17:00")},
            {"Tail_Number": "N102AA", "sched_dep_utc": zt("15:30"), "Flight_Number_Reporting_Airline": "151"},
            {"Tail_Number": "N104DL"},  # no time: breaks every flight on N104DL
            {"Tail_Number": None, "sched_dep_utc": zt("16:00")},  # no tail: nothing
        ),
    )  # fmt: skip
    q = out.quality
    assert q.chain_breaks_by_reason == {"removed_flight": 3, "schedule_overlap": 0, "origin_mismatch": 0, "excluded_row": 4}
    assert (q.excluded_row_markers, q.unplaced_excluded_rows) == (2, 1)
    # F3 and F5 (marker), F8 and F9 (the unplaced marker). F5 and F9 had other reasons that the marker replaced.
    assert sorted(NAME[b.flight_id] for b in out.chain_breaks if b.reasons == ("excluded_row",)) == ["F3", "F5", "F8", "F9"]
    # Unknown: F7, F11, F15 (after removed flights) and F3, F5, F8, F9 (after excluded rows). F5 and F9 were unknown already.
    assert q.position_unknown_flights == 7


def test_excluded_row_ids_use_placeholders_for_missing_parts() -> None:
    cases = [
        ({"FlightDate": None}, "????????-AA0150-ORDLAX"),
        ({"Reporting_Airline": None}, "20230111-??0150-ORDLAX"),
        ({"Flight_Number_Reporting_Airline": None}, "20230111-AA????-ORDLAX"),
        ({"Origin": None, "Dest": None}, "20230111-AA0150-??????"),
    ]
    for change, expected in cases:
        out = build(load(), PARAMS, excluded(Tail_Number="N101AA", sched_dep_utc=zt("17:00"), **change))
        assert next(b for b in out.chain_breaks if b.flight_id == ID["F3"]).predecessor_id == expected


def test_the_order_of_excluded_rows_does_not_change_the_output() -> None:
    rows = [
        {"Tail_Number": "N101AA", "sched_dep_utc": zt("17:00")},
        {"Tail_Number": "N102AA", "sched_dep_utc": zt("15:30"), "Flight_Number_Reporting_Airline": "151"},
        {"Tail_Number": "N104DL"},
    ]
    assert build(load(), PARAMS, excluded(*rows)) == build(load(), PARAMS, excluded(*reversed(rows)))


def test_excluded_rows_must_have_the_columns_the_adapter_reads() -> None:
    with pytest.raises(AdapterError, match="Tail_Number"):
        build(load(), PARAMS, pd.DataFrame({"sched_dep_utc": [zt("17:00")]}))
    with pytest.raises(AdapterError, match="sched_dep_utc"):
        build(load(), PARAMS, pd.DataFrame({"Tail_Number": ["N101AA"]}))
