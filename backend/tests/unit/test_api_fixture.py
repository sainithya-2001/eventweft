"""API integration test on the hand-built aviation fixture (task 13.2).

The fixture is the 15-flight, 3-airport day of `test_runs_fixture.py`, with a ground stop from 12:30Z to 15:00Z. The app is
built with an in-memory runtime database and no frozen record, no `data/frozen/runs/` and no `data/validation/`, so this also
shows that the views work on a fresh clone. Expected values are the hand-computed ones of the fixture:

    AA102 (ORD to LAX, tail N101AA)  scheduled 15:00Z  no ground stop 15:00Z   ground stop 15:05Z
    AA103 (LAX to JFK, tail N101AA)  scheduled 20:00Z  no ground stop 20:15Z   ground stop 20:20Z
    AA201 (ORD to JFK, tail N102AA)  scheduled 13:00Z  no ground stop 13:00Z   ground stop 15:00Z
    AA101 (JFK to ORD, tail N101AA)  left at 11:10Z, before T0 (12:30Z), so both runs keep the observed time
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from eventweft.api.app import create_app
from eventweft.api.context import REGENERATE_RUNS, ApiContext, IncidentData, Paths
from eventweft.api.labels import LABELS, bare_numbers
from eventweft.domains.aviation import AdapterParams

pytestmark = pytest.mark.runs

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "aviation" / "bts_day_fixture_normalized.csv"
INCIDENT = "faa-notam-2023-01-11"
STOP_START, STOP_END = 1673440200, 1673449200  # 12:30Z and 15:00Z
PARAMS = AdapterParams(
    t0_utc=datetime(2023, 1, 11, 12, 30, tzinfo=UTC),
    departure_rate_per_hour={"JFK": 12, "ORD": 12, "LAX": 6},
    min_turnaround_s={"AA": 2700, "DL": 2400},
    rate_classification="assumed",
)


def fixture_frame() -> pd.DataFrame:
    df = pd.read_csv(FIXTURE, dtype=str, keep_default_na=False)
    for c in ("sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc"):
        df[c] = pd.to_datetime(df[c].replace("", pd.NA), utc=True)
    df["Tail_Number"] = df["Tail_Number"].replace("", pd.NA)
    return df


def fixture_incident() -> IncidentData:
    return IncidentData(
        incident_id=INCIDENT, title="fixture", incident_date=date(2023, 1, 11), frame=fixture_frame(),
        excluded=pd.DataFrame(), params=PARAMS, stop_start=STOP_START, stop_end=STOP_END, summary_window=None,
        config_sha256="f" * 64, dataset_sha256s={"normalized/2023-01-11.parquet": "e" * 64},
    )  # fmt: skip


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    paths = Paths(frozen_dir=tmp_path / "no-frozen", validation_dir=tmp_path / "no-validation",
                  bundle_dir=tmp_path / "no-bundle", runtime_dir=tmp_path / "runtime", database_url=None)  # fmt: skip
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    return TestClient(create_app(ApiContext(paths, incident_loader=fixture_incident, engine=engine)))


def ok(client: TestClient, url: str) -> Any:
    response = client.get(url)
    assert response.status_code == 200, (url, response.text)
    assert bare_numbers(response.json()) == [], url  # every number is labelled
    return response.json()


def at(hhmm: str) -> str:
    return f"2023-01-11T{hhmm}:00Z"


# --- views that need no runs ----------------------------------------------------------------------------------------

def test_health_and_the_incident(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"
    (incident,) = ok(client, "/incidents")
    assert incident["id"] == INCIDENT and incident["ground_stop"]["selected"]["classification"] == "assumed"
    assert [c["label"] for c in incident["ground_stop"]["candidates"]] == ["S1 Nolen testimony", "S2 FAA statements"]
    assert ok(client, f"/incidents/{INCIDENT}")["id"] == INCIDENT
    assert client.get("/incidents/nope").status_code == 404


def test_the_network_nodes_and_edges_by_hand(client: TestClient) -> None:
    net = ok(client, f"/incidents/{INCIDENT}/network?level=airport")
    nodes = {n["iata"]: n for n in net["nodes"]}
    assert sorted(nodes) == ["JFK", "LAX", "ORD"]
    dep = {k: n["scheduled_departures"]["value"] for k, n in nodes.items()}
    arr = {k: n["scheduled_arrivals"]["value"] for k, n in nodes.items()}
    assert dep == {"JFK": 6, "ORD": 6, "LAX": 3} and arr == {"JFK": 6, "ORD": 5, "LAX": 4}
    assert nodes["JFK"]["cancelled_departures"] == {"value": 1, "label": "observed", "unit": "flights"}  # AA301
    assert nodes["JFK"]["diverted_departures"]["value"] == 1 and nodes["ORD"]["cancelled_departures"]["value"] == 1  # DL701, DL501
    rate = nodes["LAX"]["departure_capacity_dependency"]
    assert rate["parameters"]["departure_rate_per_hour"] == {"value": 6, "label": "modelled", "unit": "departures per hour"}
    assert rate["classification"] == "assumed" and rate["type"] == "airport_departure_capacity"
    assert net["counts"]["flights"]["value"] == 15 and net["counts"]["airports"]["value"] == 3
    edges = {e["id"]: e for e in net["edges"]}
    assert edges["flow:JFK>ORD"]["parameters"]["scheduled_flights"]["value"] == 3  # AA101, DL601, DL701
    assert edges["flow:JFK>ORD"]["type"] == "aircraft_flow" and edges["flow:JFK>ORD"]["parameters"]["rotation_links"]["label"] == "modelled"
    assert client.get(f"/incidents/{INCIDENT}/network?level=flight").status_code == 422  # only the airport level exists


def test_an_airports_flights_and_dependencies(client: TestClient) -> None:
    lax = ok(client, f"/incidents/{INCIDENT}/network/airport/lax")
    assert lax["airport"] == "LAX"
    assert sorted(f["flight_id"] for f in lax["departures"]) == ["20230111-AA0103-LAXJFK", "20230111-AA0202-LAXORD", "20230111-DL0401-LAXORD"]
    assert lax["counts"]["departures"]["value"] == 3 and lax["counts"]["arrivals"]["value"] == 4
    types = {d["type"] for d in lax["dependencies"]}
    assert types == {"airport_departure_capacity", "aircraft_rotation"}
    capacity = next(d for d in lax["dependencies"] if d["type"] == "airport_departure_capacity")
    assert capacity["parameters"]["departure_rate_per_hour"] == {"value": 6, "label": "modelled", "unit": "departures per hour"}
    assert capacity["classification"] == "assumed" and lax["dataset_evidence"]
    assert client.get(f"/incidents/{INCIDENT}/network/airport/XXX").status_code == 404


def test_evidence_views_are_served_from_the_seed(client: TestClient) -> None:
    claims = ok(client, f"/incidents/{INCIDENT}/claims")
    assert [c["id"] for c in claims][:2] == ["C01", "C02"] and all(c["sources"] for c in claims)
    assert claims[0]["classification"] == "reported" and claims[0]["sources"][0]["excerpt"]
    assert len(ok(client, f"/incidents/{INCIDENT}/sources")) == 7
    timeline = ok(client, f"/incidents/{INCIDENT}/timeline")
    assert [e["time_utc"] for e in timeline] == sorted(e["time_utc"] for e in timeline)
    assert timeline[0]["original_tz"] and timeline[0]["original_time_text"]


def test_airports_carry_their_airportsdata_location(client: TestClient) -> None:
    nodes = {n["iata"]: n for n in ok(client, f"/incidents/{INCIDENT}/network?level=airport")["nodes"]}
    jfk = nodes["JFK"]["location"]
    assert jfk["source"] == "airportsdata"
    assert jfk["lat"]["label"] == jfk["lon"]["label"] == "observed"
    assert round(jfk["lat"]["value"], 2) == 40.64 and round(jfk["lon"]["value"], 2) == -73.78
    assert nodes["LAX"]["location"]["lon"]["value"] < nodes["ORD"]["location"]["lon"]["value"] < jfk["lon"]["value"]


def test_without_runs_the_airport_drill_down_says_how_to_get_simulated_values(client: TestClient) -> None:
    jfk = ok(client, f"/incidents/{INCIDENT}/network/airport/JFK")
    assert jfk["runs"] is None and jfk["simulated_note"] == REGENERATE_RUNS
    assert all("simulated" not in f for f in jfk["departures"])
    assert jfk["counts"]["position_unknown_departures"] == {"value": sum(f["position_unknown"] for f in jfk["departures"]), "label": "modelled", "unit": "flights"}


# --- no run results yet ----------------------------------------------------------------------------------------------

def test_without_run_results_the_tail_and_state_endpoints_say_how_to_regenerate(client: TestClient) -> None:
    response = client.get(f"/incidents/{INCIDENT}/network/tail/N101AA")
    assert response.status_code == 404 and response.json()["detail"] == REGENERATE_RUNS
    assert response.json()["artifacts_missing"] is True
    assert REGENERATE_RUNS == "run artifacts not present; regenerate with python -m eventweft.runs.regenerate"
    assert client.get("/runs/nope/states").status_code == 404
    assert client.get(f"/incidents/{INCIDENT}/network/tail/NOPE").status_code == 404  # an unknown tail is a different 404


def test_scenarios_start_with_the_two_live_ones(client: TestClient) -> None:
    scenarios = ok(client, "/scenarios")
    assert [(s["id"], s["source"], s["parent_id"]) for s in scenarios] == [
        ("live-s-no-outage", "live", None), ("live-s-outage", "live", "live-s-no-outage"),
    ]  # fmt: skip
    window = scenarios[1]["ground_stop"]["windows"][0]
    assert (window["start_utc"], window["end_utc"]) == (at("12:30"), at("15:00"))
    assert window["airports"] == {"value": 3, "label": "modelled", "unit": "airports"}
    assert scenarios[0]["ground_stop"]["windows"] == []


# --- running ------------------------------------------------------------------------------------------------------------

@pytest.fixture
def runs(client: TestClient) -> dict[str, str]:
    base = client.post("/scenarios/live-s-no-outage/runs")
    outage = client.post("/scenarios/live-s-outage/runs")
    assert base.status_code == 201 and outage.status_code == 201, (base.text, outage.text)
    return {"base": base.json()["id"], "outage": outage.json()["id"]}


def test_a_run_returns_its_record(client: TestClient, runs: dict[str, str]) -> None:
    record = ok(client, f"/runs/{runs['outage']}")
    assert record["scenario"] == {"id": "live-s-outage", "name": "S_outage (live)"} and record["source"] == "live"
    assert record["engine_version"] and record["seed"] is None and record["results"]["present"] is True
    assert record["parameters"]["rate_resources"] == {"value": 3, "label": "modelled", "unit": "airports"}
    assert record["parameters"]["shock_windows"][0]["start_utc"] == at("12:30")
    assert record["config_sha256"] == "f" * 64
    assert ok(client, "/scenarios")[1]["run_ids"] == [runs["outage"]]
    assert client.get("/runs/nope").status_code == 404


def test_the_frozen_scenarios_are_not_listed_or_run_without_a_record(client: TestClient) -> None:
    assert client.post("/scenarios/nope/runs").status_code == 404


def test_a_tail_chain_observed_against_simulated(client: TestClient, runs: dict[str, str]) -> None:
    chain = ok(client, f"/incidents/{INCIDENT}/network/tail/n101aa")["chain"]
    assert [f["flight_id"] for f in chain] == ["20230111-AA0101-JFKORD", "20230111-AA0102-ORDLAX", "20230111-AA0103-LAXJFK"]
    first, second, third = chain
    assert first["actual_dep_utc"] == at("11:10") and first["observed_departure_delay"]["value"] == 10
    for flight in (first,):  # departed before T0: both runs keep the observed time
        assert flight["simulated"]["no_outage"]["sim_start_utc"] == at("11:10") == flight["simulated"]["outage"]["sim_start_utc"]
        assert flight["simulated"]["outage"]["fixed_at_observed"] is True
    assert second["sched_dep_utc"] == at("15:00")
    assert (second["simulated"]["no_outage"]["sim_start_utc"], second["simulated"]["outage"]["sim_start_utc"]) == (at("15:00"), at("15:05"))
    assert (third["simulated"]["no_outage"]["sim_start_utc"], third["simulated"]["outage"]["sim_start_utc"]) == (at("20:15"), at("20:20"))
    outage_delay = second["simulated"]["outage"]["departure_delay"]
    assert outage_delay == {"value": 5.0, "label": "modelled", "unit": "minutes"}
    parts = second["simulated"]["outage"]["components"]
    assert set(parts) == {"pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue"}
    assert all(p["label"] == "attributed_model" for p in parts.values())
    assert sum(p["value"] for p in parts.values()) == 5.0  # the components add up to the modelled delay
    n102 = ok(client, f"/incidents/{INCIDENT}/network/tail/N102AA")["chain"]
    assert (n102[0]["simulated"]["no_outage"]["sim_start_utc"], n102[0]["simulated"]["outage"]["sim_start_utc"]) == (at("13:00"), at("15:00"))
    assert ok(client, f"/incidents/{INCIDENT}/network/tail/N101AA?outage_run_id={runs['outage']}&no_outage_run_id={runs['base']}")["chain"] == chain


def test_a_diverted_flight_has_no_simulated_entry(client: TestClient, runs: dict[str, str]) -> None:
    chain = ok(client, f"/incidents/{INCIDENT}/network/tail/N106DL")["chain"]  # DL701 is diverted, DL702 follows it
    assert chain[0]["fate"] == "diverted" and chain[0]["simulated"] == {"no_outage": None, "outage": None}
    assert chain[1]["simulated"]["outage"] is not None


def test_with_runs_the_airport_drill_down_carries_simulated_departures(client: TestClient, runs: dict[str, str]) -> None:
    ord_ = ok(client, f"/incidents/{INCIDENT}/network/airport/ORD")
    assert ord_["runs"] == {"outage": runs["outage"], "no_outage": runs["base"]} and ord_["simulated_note"] is None
    aa102 = next(f for f in ord_["departures"] if f["flight_id"] == "20230111-AA0102-ORDLAX")
    assert aa102["simulated"]["no_outage"]["sim_start_utc"] == at("15:00")
    assert aa102["simulated"]["outage"]["sim_start_utc"] == at("15:05")
    assert aa102["simulated"]["outage"]["departure_delay"] == {"value": 5.0, "label": "modelled", "unit": "minutes"}
    assert {p["label"] for p in aa102["simulated"]["outage"]["components"].values()} == {"attributed_model"}
    dl501 = next(f for f in ord_["departures"] if f["flight_id"] == "20230111-DL0501-ORDJFK")  # cancelled: not in the runs
    assert dl501["simulated"] == {"no_outage": None, "outage": None}


def test_a_live_run_re_runs_byte_identically(client: TestClient, runs: dict[str, str]) -> None:
    body = client.post(f"/runs/{runs['outage']}/verify").json()
    assert body["byte_identical"] is True and body["source"] == "live" and body["problem"] is None
    assert body["rerun_result_sha256"] == body["stored_result_sha256"] and len(body["stored_result_sha256"]) == 64
    assert body["recorded_result_sha256"] is None and body["matches_frozen_record"] is None
    assert bare_numbers(body) == []
    assert client.post("/runs/nope/verify").status_code == 404


def test_the_limitations_document_is_served(client: TestClient) -> None:
    doc = client.get("/docs/limitations").json()
    assert doc["path"] == "docs/limitations.md" and doc["markdown"].startswith("# Limitations")
    assert len(doc["sha256"]) == 64


def test_resource_states_with_queue_lengths(client: TestClient, runs: dict[str, str]) -> None:
    body = ok(client, f"/runs/{runs['outage']}/states?airport=ORD")
    assert body["t0_utc"] == at("12:30") and [a["airport"] for a in body["airports"]] == ["ORD"]
    ord_ = body["airports"][0]
    assert ord_["label"] == "modelled" and ord_["samples"][0]["time_utc"] == at("12:30")
    assert all(s["queue_length"]["label"] == "modelled" and s["queue_length"]["unit"] == "flights" for s in ord_["samples"])
    times = [s["time_utc"] for s in ord_["samples"]]
    assert times == sorted(times)
    assert {s["state"] for s in ord_["samples"]} >= {"disrupted"}  # the stop is on from the first sample
    baseline = ok(client, f"/runs/{runs['base']}/states?airport=ORD")["airports"][0]
    assert {s["state"] for s in baseline["samples"]} == {"operational"}
    assert len(ok(client, f"/runs/{runs['outage']}/states")["airports"]) == 3
    assert client.get(f"/runs/{runs['outage']}/states?airport=ZZZ").status_code == 404


def test_running_again_makes_a_new_record_and_leaves_the_first(client: TestClient, runs: dict[str, str]) -> None:
    first = ok(client, f"/runs/{runs['outage']}")
    again = client.post("/scenarios/live-s-outage/runs")
    assert again.status_code == 201 and again.json()["id"] != runs["outage"]
    assert ok(client, f"/runs/{runs['outage']}") == first  # the first run record is unchanged
    assert sorted(ok(client, "/scenarios")[1]["run_ids"]) == sorted([runs["outage"], again.json()["id"]])


def test_the_only_labels_are_the_six_defined_ones(client: TestClient, runs: dict[str, str]) -> None:
    def labels(node: Any) -> set[str]:
        if isinstance(node, dict):
            found = {node["label"]} if "value" in node and "label" in node else set()
            return found.union(*(labels(v) for v in node.values())) if node else found
        if isinstance(node, list):
            return set().union(*(labels(v) for v in node)) if node else set()
        return set()

    seen: set[str] = set()
    for url in (f"/incidents/{INCIDENT}/network?level=airport", f"/incidents/{INCIDENT}/network/tail/N101AA",
                f"/runs/{runs['outage']}", f"/runs/{runs['outage']}/states?airport=JFK", "/scenarios"):  # fmt: skip
        seen |= labels(ok(client, url))
    assert seen <= set(LABELS) and {"observed", "modelled", "attributed_model"} <= seen


def test_validation_is_unavailable_without_a_bundle(client: TestClient) -> None:
    response = client.get("/validation")
    assert response.status_code == 404 and "regenerate" in response.json()["detail"]
    assert client.get("/validation/nope").status_code == 404
