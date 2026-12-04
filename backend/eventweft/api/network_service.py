"""The dependency network for the API (design 6 and 9): airport nodes, aggregated aircraft-flow edges, an airport's flights
and dependencies, and one tail's rotation chain, observed against simulated.

The structure comes from the adapter run on the normalized incident day. A tail chain also needs stored run results; when
they are not in this checkout the request is answered with the regeneration message instead.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any

import pandas as pd

from eventweft.api.context import REGENERATE_RUNS, ApiContext, ArtifactsMissing
from eventweft.api.labels import CAUSE_LABELS, MODELLED_COMPONENTS, num
from eventweft.api.runs_service import default_pair
from eventweft.domains.aviation import Dependency, Entity
from eventweft.domains.aviation.adapter import AIRCRAFT_ROTATION, AIRPORT_DEPARTURE_CAPACITY, flight_id
from eventweft.ingest.timezones import airport_location, airport_location_source
from eventweft.validation.causes import CAUSE_FIELDS
from eventweft.validation.flights import delay_seconds, modelled_delay

DATASET_NOTE = "BTS Reporting Carrier On-Time Performance, normalized"


def _clean(value: object) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NaT:
        return None
    return str(value)


def _iso(value: object) -> str | None:
    if value is None or value is pd.NaT or (isinstance(value, float) and math.isnan(value)):
        return None
    return pd.Timestamp(str(value) if isinstance(value, str) else value).strftime("%Y-%m-%dT%H:%M:%SZ")  # type: ignore[arg-type]


def _dataset_evidence(ctx: ApiContext) -> list[dict[str, Any]]:
    data = ctx.incident
    day = str(data.incident_date)
    return [{"kind": "dataset", "description": f"{DATASET_NOTE}, {day}", "sha256": h}
            for name, h in sorted(data.dataset_sha256s.items()) if name.endswith(f"{day}.parquet")]  # fmt: skip


def _cause_minutes(value: object) -> int | None:
    """BTS delay-cause minutes of one flight, or None when BTS left the field empty. A missing value is never read as 0."""
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    try:
        number = float(str(value))
    except ValueError:
        return None
    return None if number != number else round(number)


def observed_index(ctx: ApiContext) -> dict[str, dict[str, Any]]:
    """Flight id to its observed row: times, delay, cancelled, diverted. Built once."""

    def make() -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for row in ctx.incident.frame.to_dict("records"):
            fid = flight_id(row["FlightDate"], str(row["Reporting_Airline"]).strip(),
                            int(float(row["Flight_Number_Reporting_Airline"])), str(row["Origin"]).strip(), str(row["Dest"]).strip())  # fmt: skip
            cancelled, diverted = float(str(row["Cancelled"])) == 1.0, float(str(row["Diverted"])) == 1.0
            out[fid] = {
                "sched_dep_utc": _iso(row["sched_dep_utc"]), "actual_dep_utc": _iso(row["actual_dep_utc"]),
                "sched_arr_utc": _iso(row["sched_arr_utc"]), "actual_arr_utc": _iso(row["actual_arr_utc"]),
                "delay_s": None if cancelled or diverted else delay_seconds(row["DepDelayMinutes"]),
                "cancelled": cancelled, "diverted": diverted,
                "causes": {name: _cause_minutes(row.get(name)) for name in CAUSE_FIELDS},
            }  # fmt: skip
        return out

    result: dict[str, dict[str, Any]] = ctx._once("observed_index", make)
    return result


def _entities(ctx: ApiContext) -> dict[str, list[Entity]]:
    def make() -> dict[str, list[Entity]]:
        by_type: dict[str, list[Entity]] = {}
        for e in ctx.network.entities:
            by_type.setdefault(e.type, []).append(e)
        return by_type

    result: dict[str, list[Entity]] = ctx._once("entities_by_type", make)
    return result


def _location(iata: str) -> dict[str, Any]:
    """Where the airport is, for drawing the network: airportsdata, else the documented override table."""
    found = airport_location(iata)
    source = airport_location_source(iata)
    if found is None or source is None:
        return {"lat": None, "lon": None, "source": None, "note": "not listed in airportsdata or the override table; not placed"}
    lat, lon = found
    out: dict[str, Any] = {"lat": num(lat, "observed", "degrees latitude"), "lon": num(lon, "observed", "degrees longitude"), "source": source[0]}
    if source[1]:
        out["note"] = source[1]
    return out


def network_json(ctx: ApiContext) -> dict[str, Any]:
    def make() -> dict[str, Any]:
        out = ctx.network
        flights = {e.attrs["flight_id"]: e.attrs for e in _entities(ctx)["flight"]}
        departures: Counter[str] = Counter()
        arrivals: Counter[str] = Counter()
        cancelled: Counter[str] = Counter()
        diverted: Counter[str] = Counter()
        unknown: Counter[str] = Counter()
        flows: Counter[tuple[str, str]] = Counter()
        for a in flights.values():
            departures[a["origin"]] += 1
            arrivals[a["dest"]] += 1
            flows[(a["origin"], a["dest"])] += 1
            if a["fate"] == "cancelled":
                cancelled[a["origin"]] += 1
            if a["fate"] == "diverted":
                diverted[a["origin"]] += 1
            if a["position_unknown"]:
                unknown[a["origin"]] += 1
        links: Counter[tuple[str, str]] = Counter()
        for d in out.dependencies:
            if d.type == AIRCRAFT_ROTATION:
                pred = flights[d.source_id.removeprefix("flight:")]
                links[(pred["origin"], pred["dest"])] += 1
        rates = ctx.incident.params.departure_rate_per_hour
        classification = ctx.incident.params.rate_classification
        assumed = set(ctx.config.calibrated.assumed_departure_rate_airports)
        evidence = _dataset_evidence(ctx)
        nodes = [
            {
                "id": f"airport:{a}", "iata": a, "type": "airport", "location": _location(a),
                "scheduled_departures": num(departures[a], "observed", "flights"),
                "scheduled_arrivals": num(arrivals[a], "observed", "flights"),
                "cancelled_departures": num(cancelled[a], "observed", "flights"),
                "diverted_departures": num(diverted[a], "observed", "flights"),
                "position_unknown_departures": num(unknown[a], "modelled", "flights"),
                "departure_capacity_dependency": {
                    "type": AIRPORT_DEPARTURE_CAPACITY,
                    "classification": "assumed" if a in assumed else classification,
                    "parameters": {"departure_rate_per_hour": num(rates.get(a), "modelled", "departures per hour")},
                    "evidence": [{"kind": "calibration", "days": [str(d) for d in ctx.config.days.calibration],
                                  "note": "a throughput proxy from the calibration days, not capacity"}],  # fmt: skip
                },
            }
            for a in sorted({e.attrs["iata"] for e in _entities(ctx)["airport"]})
        ]
        edges = [
            {
                "id": f"flow:{o}>{d}", "type": "aircraft_flow", "source": f"airport:{o}", "target": f"airport:{d}",
                "classification": "reported",
                "parameters": {
                    "scheduled_flights": num(n, "observed", "flights"),
                    "rotation_links": num(links[(o, d)], "modelled", "links"),
                },
                "evidence": evidence,
            }
            for (o, d), n in sorted(flows.items())
        ]  # fmt: skip
        quality = out.quality
        return {
            "incident_id": ctx.incident.incident_id,
            "level": "airport",
            "nodes": nodes,
            "edges": edges,
            "counts": {"airports": num(len(nodes), "observed", "airports"), "edges": num(len(edges), "observed", "edges"),
                       "flights": num(len(flights), "observed", "flights")},  # fmt: skip
            "data_quality": {
                "position_unknown_flights": num(quality.position_unknown_flights, "modelled", "flights"),
                "position_status_counts": {k: num(v, "modelled", "flights") for k, v in quality.position_status_counts.items()},
                "chain_breaks_by_reason": {k: num(v, "modelled", "flights") for k, v in quality.chain_breaks_by_reason.items()},
                "removed_flights": {k: num(v, "observed", "flights") for k, v in quality.removed_flights.items()},
            },
        }

    result: dict[str, Any] = ctx._once("network_json", make)
    return result


def _flight_json(ctx: ApiContext, attrs: dict[str, Any]) -> dict[str, Any]:
    obs = observed_index(ctx)[attrs["flight_id"]]
    return {
        "flight_id": attrs["flight_id"], "airline": attrs["airline"], "flight_number": str(attrs["flight_number"]),
        "tail": attrs["tail"], "origin": attrs["origin"], "dest": attrs["dest"],
        "sched_dep_utc": attrs["sched_dep_utc"], "sched_arr_utc": attrs["sched_arr_utc"],
        "actual_dep_utc": obs["actual_dep_utc"], "actual_arr_utc": obs["actual_arr_utc"],
        "observed_departure_delay": num(None if obs["delay_s"] is None else obs["delay_s"] / 60, "observed", "minutes"),
        "fate": attrs["fate"], "position_status": attrs["position_status"], "position_airport": attrs["position_airport"],
        "availability_basis": attrs["availability_basis"], "position_unknown": attrs["position_unknown"],
        "break_reasons": attrs["break_reasons"],
        # BTS delay-cause minutes (arrival side; BTS fills them only for flights arriving 15 or more minutes late). Weather, carrier and
        # security are not_attributed; NAS and late aircraft are attributed_data, as in the Mechanism panel. Empty in BTS: value null.
        "delay_causes": {name: num(obs["causes"][name], CAUSE_LABELS[name], "minutes") for name in CAUSE_FIELDS},
    }  # fmt: skip


def _dependency_json(d: Dependency) -> dict[str, Any]:
    params = {k: (num(v, "modelled", "seconds" if k.endswith("_s") else "departures per hour") if isinstance(v, (int, float)) and not isinstance(v, bool) else v)
              for k, v in d.params.items()}  # fmt: skip
    evidence = [{"kind": "claim", "claim_id": c} for c in d.evidence_claim_ids]  # the dataset evidence is listed once per response
    return {"id": d.id, "type": d.type, "source": d.source_id, "target": d.target_id, "parameters": params,
            "classification": d.classification, "evidence": evidence}  # fmt: skip


def airport_json(ctx: ApiContext, iata: str, runs: tuple[str, str] | None = None) -> dict[str, Any]:
    """An airport's flights and dependencies. With a run pair (outage, no outage) every flight also carries its simulated
    departure and delay components; without one, the response says how to regenerate the run artifacts."""
    iata = iata.upper()
    flights = [e.attrs for e in _entities(ctx)["flight"]]
    deps = [f for f in flights if f["origin"] == iata]
    arrs = [f for f in flights if f["dest"] == iata]
    if not deps and not arrs:
        raise LookupError(f"unknown airport {iata!r}")
    ids = {f"flight:{f['flight_id']}" for f in deps + arrs}
    dependencies = [
        d for d in ctx.network.dependencies
        if (d.type == AIRPORT_DEPARTURE_CAPACITY and d.target_id == f"airport:{iata}")
        or (d.type == AIRCRAFT_ROTATION and (d.source_id in ids or d.target_id in ids))
    ]  # fmt: skip
    outage = base = None
    if runs is not None:
        outage = {a["activity_id"]: a for a in ctx.run_result(runs[0])["activities"]}
        base = {a["activity_id"]: a for a in ctx.run_result(runs[1])["activities"]}

    def flight(a: dict[str, Any]) -> dict[str, Any]:
        entry = _flight_json(ctx, a)
        if outage is not None and base is not None:
            fid, delay = a["flight_id"], observed_index(ctx)[a["flight_id"]]["delay_s"]
            entry["simulated"] = {
                "no_outage": _simulated(base[fid], delay) if fid in base else None,
                "outage": _simulated(outage[fid], delay) if fid in outage else None,
            }
        return entry

    unknown = sum(1 for f in deps if f["position_unknown"])
    return {
        "incident_id": ctx.incident.incident_id, "airport": iata,
        "counts": {
            "departures": num(len(deps), "observed", "flights"), "arrivals": num(len(arrs), "observed", "flights"),
            "position_unknown_departures": num(unknown, "modelled", "flights"),
        },
        "runs": None if runs is None else {"outage": runs[0], "no_outage": runs[1]},
        "simulated_note": None if runs is not None else REGENERATE_RUNS,
        "departures": [flight(f) for f in deps],
        "arrivals": [flight(f) for f in arrs],
        "dependencies": [_dependency_json(d) for d in dependencies],
        "dataset_evidence": _dataset_evidence(ctx),
    }  # fmt: skip


def _simulated(act: dict[str, Any], observed_delay_s: int | None) -> dict[str, Any]:
    delay, parts = modelled_delay(act, observed_delay_s or 0)
    return {
        "sim_start_utc": pd.Timestamp(act["sim_start"], unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sim_end_utc": pd.Timestamp(act["sim_end"], unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fixed_at_observed": bool(act["fixed"]),
        "departure_delay": num(delay / 60, "modelled", "minutes"),
        "components": {n: num(p / 60, "attributed_model", "minutes") for n, p in zip(MODELLED_COMPONENTS, parts, strict=True)},
        "chain_status": act["chain_status"], "availability_basis": act["availability_basis"],
        "chain_break_reasons": list(act["chain_break_reasons"]),
    }  # fmt: skip


def tail_json(ctx: ApiContext, tail: str, outage_run_id: str | None, no_outage_run_id: str | None) -> dict[str, Any]:
    tail = tail.upper()
    chain = sorted((e.attrs for e in _entities(ctx)["flight"] if e.attrs["tail"] == tail),
                   key=lambda a: (a["sched_dep_epoch"], a["flight_id"]))  # fmt: skip
    if not chain:
        raise LookupError(f"unknown tail {tail!r}")
    if outage_run_id is None or no_outage_run_id is None:
        outage_run_id, no_outage_run_id = default_pair(ctx)  # raises ArtifactsMissing when no run results are here
    outage = {a["activity_id"]: a for a in ctx.run_result(outage_run_id)["activities"]}
    base = {a["activity_id"]: a for a in ctx.run_result(no_outage_run_id)["activities"]}
    ids = {f"flight:{a['flight_id']}" for a in chain}
    links = [_dependency_json(d) for d in ctx.network.dependencies if d.type == AIRCRAFT_ROTATION and d.source_id in ids and d.target_id in ids]
    flights = []
    for a in chain:
        obs = observed_index(ctx)[a["flight_id"]]
        fid = a["flight_id"]
        entry = _flight_json(ctx, a)
        entry["simulated"] = {
            "no_outage": _simulated(base[fid], obs["delay_s"]) if fid in base else None,
            "outage": _simulated(outage[fid], obs["delay_s"]) if fid in outage else None,
        }
        flights.append(entry)
    return {
        "incident_id": ctx.incident.incident_id, "tail": tail, "runs": {"outage": outage_run_id, "no_outage": no_outage_run_id},
        "chain": flights, "links": links, "dataset_evidence": _dataset_evidence(ctx),
        "note": "observed times are BTS; simulated times are modelled. A flight not in a run (cancelled or diverted) has no simulated entry.",
    }  # fmt: skip


__all__ = ["ArtifactsMissing", "airport_json", "network_json", "tail_json"]
