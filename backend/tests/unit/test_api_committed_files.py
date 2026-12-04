"""The API on a fresh clone: committed files only (task 13.1).

`data/frozen/runs/` and `data/validation/` are regenerable and not committed, so these tests hide them: the frozen dir
holds only the committed record, and there is no validation dir. Every view must still be served. The tests that use the
full artifacts when they are present are marked `slow` and skip when the artifacts are absent.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from eventweft.api.app import create_app
from eventweft.api.context import REGENERATE_RUNS, REGENERATE_VALIDATION, ApiContext, Paths
from eventweft.api.labels import LABELS, bare_numbers
from eventweft.config import REPO_ROOT
from eventweft.validation.summary import NOT_RECOVERED

INCIDENT = "faa-notam-2023-01-11"
BUNDLE = REPO_ROOT / "results" / "validation_2023"
FROZEN = REPO_ROOT / "data" / "frozen"
VARIANTS = ["baseline", "ground_stop_S2", "rate_p90", "rate_p99", "rate_peak", "staggered_ewr_atl"]
HAVE_BUNDLE = (BUNDLE / "manifest.json").exists() and (FROZEN / "baseline_2023.json").exists()
pytestmark = [pytest.mark.validation, pytest.mark.skipif(not HAVE_BUNDLE, reason="needs the committed bundle and frozen record")]


def fresh_paths(root: Path) -> Paths:
    frozen = root / "frozen"
    frozen.mkdir(parents=True, exist_ok=True)
    shutil.copy(FROZEN / "baseline_2023.json", frozen / "baseline_2023.json")  # the only committed file of that dir
    return Paths(frozen_dir=frozen, validation_dir=root / "no-validation", runtime_dir=root / "runtime", database_url=None)


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    return TestClient(create_app(ApiContext(fresh_paths(tmp_path_factory.mktemp("fresh")))))


def ok(client: TestClient, url: str) -> Any:
    response = client.get(url)
    assert response.status_code == 200, (url, response.text[:300])
    assert bare_numbers(response.json()) == [], url
    return response.json()


def frozen_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = json.loads((FROZEN / "baseline_2023.json").read_text(encoding="utf-8"))["runs"]
    return entries


# --- everything is served -------------------------------------------------------------------------------------------

def test_every_view_is_served_from_committed_files(client: TestClient) -> None:
    (incident,) = ok(client, "/incidents")
    assert incident["id"] == INCIDENT and incident["config_state"] == "frozen"
    assert incident["ground_stop"]["selected"]["start_utc"] == "2023-01-11T12:15:00Z"
    assert incident["summary_window_utc"] == {"start": "2023-01-11T12:00:00Z", "end": "2023-01-12T04:00:00Z"}
    assert {"C01", "C02", "C04"} <= set(incident["ground_stop"]["claim_ids"])
    claims = ok(client, f"/incidents/{INCIDENT}/claims")
    assert len(claims) == 12 and all(c["sources"] and c["classification"] for c in claims)
    assert len(ok(client, f"/incidents/{INCIDENT}/timeline")) == 7
    assert len(ok(client, f"/incidents/{INCIDENT}/sources")) == 7
    net = ok(client, f"/incidents/{INCIDENT}/network?level=airport")
    assert net["counts"]["airports"]["label"] == "observed" and net["counts"]["flights"]["value"] > 15000
    jfk = ok(client, f"/incidents/{INCIDENT}/network/airport/JFK")
    assert jfk["departures"] and jfk["dependencies"]
    assert {s["source"] for s in ok(client, "/scenarios")} == {"frozen", "live"}
    ok(client, "/validation")


def test_flight_delay_causes_are_the_bts_row_with_the_mechanism_panels_labels(client: TestClient) -> None:
    """Each flight of an airport carries its five BTS delay-cause minutes, equal to its row in the normalized file."""
    import pandas as pd

    from eventweft.api.labels import CAUSE_LABELS
    from eventweft.domains.aviation.adapter import flight_id
    from eventweft.validation.causes import CAUSE_FIELDS

    frame = pd.read_parquet(REPO_ROOT / "data" / "normalized" / "2023-01-11.parquet")
    rows = {
        flight_id(r["FlightDate"], str(r["Reporting_Airline"]).strip(), int(float(r["Flight_Number_Reporting_Airline"])), str(r["Origin"]).strip(), str(r["Dest"]).strip()): r
        for r in frame.to_dict("records")
    }
    jfk = ok(client, f"/incidents/{INCIDENT}/network/airport/JFK")
    flights = jfk["departures"] + jfk["arrivals"]
    filled = 0
    for f in flights:
        causes = f["delay_causes"]
        assert list(causes) == list(CAUSE_FIELDS)
        for name in CAUSE_FIELDS:
            raw = rows[f["flight_id"]][name]
            expected = None if raw is None or float(raw) != float(raw) else round(float(raw))
            assert causes[name] == {"value": expected, "label": CAUSE_LABELS[name], "unit": "minutes"}, (f["flight_id"], name)
            filled += expected is not None
    assert {CAUSE_LABELS[n] for n in CAUSE_FIELDS} == {"not_attributed", "attributed_data"}
    assert filled > 0  # some flights arrived 15 or more minutes late, so BTS filled their cause minutes


def test_a_frozen_run_record_comes_from_the_committed_record(client: TestClient) -> None:
    entry = frozen_entries()[0]
    run = ok(client, f"/runs/{entry['outage']['run_id']}")
    assert run["source"] == "frozen" and run["variant"] == "baseline" and run["role"] == "outage"
    assert run["results"] == {"path": entry["outage"]["results_path"], "sha256": entry["outage"]["result_sha256"], "present": False}
    assert run["artifacts_note"] == REGENERATE_RUNS and run["engine_version"] and run["seed"] is None
    scenario = next(s for s in ok(client, "/scenarios") if s["id"] == entry["outage"]["scenario_id"])
    assert scenario["name"] == "S_outage" and scenario["variant"] == "baseline" and scenario["run_ids"] == [entry["outage"]["run_id"]]


# --- what needs an artifact says how to regenerate it -----------------------------------------------------------

def test_requests_that_need_run_artifacts_get_a_clear_404(client: TestClient) -> None:
    tail = ok(client, f"/incidents/{INCIDENT}/network/airport/JFK")["departures"][0]["tail"]
    entry = frozen_entries()[0]
    for response in (
        client.post(f"/runs/{entry['outage']['run_id']}/verify"),
        client.get(f"/incidents/{INCIDENT}/network/tail/{tail}"),
        client.get(f"/runs/{entry['outage']['run_id']}/states"),
        client.post("/validation", json={"outage_run_id": entry["outage"]["run_id"], "no_outage_run_id": entry["no_outage"]["run_id"]}),
    ):
        assert response.status_code == 404
        assert response.json() == {"detail": "run artifacts not present; regenerate with python -m eventweft.runs.regenerate", "artifacts_missing": True}


def test_requests_that_need_full_validation_results_get_a_clear_404(client: TestClient) -> None:
    record = ok(client, "/validation")["records"][0]
    panels = client.get(f"/validation/{record['record_id']}/panels?airport=ATL")
    assert panels.status_code == 404 and panels.json()["detail"] == REGENERATE_VALIDATION
    response = client.get(f"/validation/{record['record_id']}/airport-hours?airport=JFK")
    assert response.status_code == 404 and response.json()["detail"] == REGENERATE_VALIDATION
    detail = ok(client, f"/validation/{record['record_id']}")
    assert detail["detail"] == "bundle"
    for part in ("observed_delay_cause_diagnostic", "modelled_delay_components", "airport_hours"):
        assert detail[part] == {"available": False, "reason": REGENERATE_VALIDATION}


# --- validation: every variant, misses as prominent as matches -----------------------------------------------------

def test_every_variant_is_returned_in_a_fixed_order(client: TestClient) -> None:
    listing = ok(client, "/validation")
    assert [r["variant"] for r in listing["records"]] == VARIANTS
    assert "not ranked" in listing["ordering"]
    manifest = json.loads((BUNDLE / "manifest.json").read_text(encoding="utf-8"))
    assert [(r["record_id"], r["results_sha256"]) for r in listing["records"]] == [
        (e["validation_record_id"], e["results_sha256"]) for e in manifest["records"]
    ]  # fmt: skip
    assert all(r["detail"] == "bundle" and r["origin"] == "committed_bundle" for r in listing["records"])


def test_there_is_no_way_to_ask_for_only_the_best_variant(client: TestClient) -> None:
    listing = ok(client, "/validation")
    for query in ("?best=true", "?limit=1", "?sort=best", "?variant=baseline", "?top=1"):
        assert client.get("/validation" + query).json() == listing  # unknown query parameters change nothing
    paths = {route.path for route in client.app.routes}  # type: ignore[attr-defined]
    assert not [p for p in paths if any(word in p.lower() for word in ("best", "rank", "top", "winner", "closest"))]
    text = json.dumps(listing)
    assert '"best"' not in text and '"rank"' not in text


def test_each_record_shows_d_m_e_and_r_together_for_both_position_treatments(client: TestClient) -> None:
    for record in ok(client, "/validation")["records"]:
        for pv in ("included", "excluded"):
            for name in ("total_excess_departure_delay_minutes", "excess_departure_delay_minutes_per_scheduled_departure"):
                h = record["positions"][pv]["headline"][name]
                assert {k: h[k]["label"] for k in ("observed", "D", "M", "E", "R", "percentage_error")} == {
                    "observed": "observed", "D": "attributed_data", "M": "attributed_model", "E": "residual", "R": "residual", "percentage_error": "residual",
                }  # fmt: skip
                assert h["D"]["value"] is not None and h["M"]["value"] is not None
                assert abs(h["R"]["value"] + h["E"]["value"]) < 1e-6  # R = D - M and E = M - D


def test_the_largest_and_the_smallest_airport_residuals_are_both_listed(client: TestClient) -> None:
    record = ok(client, "/validation")["records"][0]
    detail = ok(client, f"/validation/{record['record_id']}")
    residuals = detail["positions"]["included"]["airport_residuals"]
    largest, smallest = residuals["largest"], residuals["smallest"]
    assert len(largest) == len(smallest) == 5
    size = lambda a: abs(a["total_excess_departure_delay_minutes"]["R"]["value"])  # noqa: E731
    assert size(largest[0]) >= size(largest[-1]) >= size(smallest[-1]) >= size(smallest[0])
    airports = detail["positions"]["included"]["airports_over_window"]
    assert max(size(a) for a in airports) == size(largest[0]) and min(size(a) for a in airports) == size(smallest[0])


def test_recovery_is_never_shown_as_null(client: TestClient) -> None:
    for record in ok(client, "/validation")["records"]:
        for pv in ("included", "excluded"):
            values = record["positions"][pv]["recovery_hour_utc"].values()
            assert all(v == NOT_RECOVERED or (isinstance(v, str) and v.endswith("Z")) for v in values)
    detail = ok(client, f"/validation/{ok(client, '/validation')['records'][0]['record_id']}")
    assert detail["not_recovered_text"] == NOT_RECOVERED == "not recovered within summary window"
    assert NOT_RECOVERED in json.dumps(detail["positions"]["included"]["recovery_hour_utc"])


def test_a_record_carries_control_day_decisions_and_limitations(client: TestClient) -> None:
    detail = ok(client, f"/validation/{ok(client, '/validation')['records'][0]['record_id']}")
    decisions = {d["day"]: d["decision"] for d in detail["control_days"]["decisions"]}
    assert decisions == {"2023-01-04": "excluded", "2023-01-18": "retained", "2023-01-25": "flagged",
                         "2023-02-01": "excluded", "2023-02-08": "retained", "2023-02-15": "retained"}  # fmt: skip
    assert detail["control_days"]["used"] == ["2023-01-18", "2023-01-25", "2023-02-08", "2023-02-15"]
    kinds = {}
    for item in detail["limitations"]:
        kinds.setdefault(item["kind"], []).append(item["text"])
    assert len(kinds["excluded_control_day"]) == 2 and any("2023-01-04" in t for t in kinds["excluded_control_day"])
    assert any("2023-01-25" in t for t in kinds["flagged_control_day"])
    assert any("assumed" in t.lower() for t in kinds["assumed_rule"])
    assert detail["metric_names"] == ["total excess departure delay minutes", "excess departure delay minutes per scheduled departure"]


def test_the_cohort_counts_sit_beside_every_value(client: TestClient) -> None:
    detail = ok(client, f"/validation/{ok(client, '/validation')['records'][0]['record_id']}")
    totals = detail["positions"]["included"]["network_window_totals"]
    names = ["scheduled", "cancelled", "operated", "diverted", "missing", "eligible"]
    assert list(totals["counts"]["incident"]) == names
    assert set(totals["counts"]["controls"]) == set(detail["control_days"]["used"])
    c = {k: v["value"] for k, v in totals["counts"]["incident"].items()}
    assert c["scheduled"] == c["cancelled"] + c["operated"] and c["operated"] == c["diverted"] + c["missing"] + c["eligible"]
    for hour in detail["positions"]["included"]["hourly_network"]:
        assert list(hour["counts"]["incident"]) == names
    for airport in detail["positions"]["included"]["airports_over_window"]:
        assert list(airport["counts"]["incident"]) == names
    assert all(h["label"] == "observed" for h in totals["counts"]["incident"].values())


def test_the_hourly_series_includes_the_hours_before_the_window(client: TestClient) -> None:
    hours = ok(client, f"/validation/{ok(client, '/validation')['records'][0]['record_id']}")["positions"]["included"]["hourly_network"]
    assert any(not h["in_window"] and h["hour_utc"] < "2023-01-11T12:00:00Z" for h in hours)
    in_window = [h for h in hours if h["in_window"]]
    assert len(in_window) == 16 and in_window[0]["hour_utc"] == "2023-01-11T12:00:00Z"


def test_the_numbers_are_the_bundles_numbers(client: TestClient) -> None:
    for record in ok(client, "/validation")["records"]:
        bundle = json.loads((BUNDLE / record["variant"] / "window_totals.json").read_text(encoding="utf-8"))
        want = bundle["position_unknown_included"]["network_window_totals"]["total_excess_departure_delay_minutes"]
        got = record["positions"]["included"]["headline"]["total_excess_departure_delay_minutes"]
        assert (got["M"]["value"], got["D"]["value"]) == (want["M"], want["D"])


# --- labels of M, D, E, R, observed and the control mean (requirement 10.1, design 9) ---------------------------------

PINNED = {
    "observed": "observed", "control_mean": "observed", "D": "attributed_data", "M": "attributed_model",
    "E": "residual", "R": "residual", "percentage_error": "residual",
}  # fmt: skip
METRICS = ("total_excess_departure_delay_minutes", "excess_departure_delay_minutes_per_scheduled_departure")


def pinned_labels(group: dict[str, Any]) -> dict[str, str]:
    return {k: group[k]["label"] for k in PINNED}


def test_the_labels_of_m_d_e_r_observed_and_control_mean_are_pinned_in_the_list_and_the_detail(client: TestClient) -> None:
    listing = ok(client, "/validation")
    for record in listing["records"]:
        for pv in ("included", "excluded"):
            for name in METRICS:
                assert pinned_labels(record["positions"][pv]["headline"][name]) == PINNED, (record["variant"], pv, name)
    detail = ok(client, f"/validation/{listing['records'][0]['record_id']}")
    for pv in ("included", "excluded"):
        block = detail["positions"][pv]
        groups = [block["network_window_totals"], block["reporting_airports"]["window_total"],
                  *block["hourly_network"], *block["airports_over_window"],
                  *block["airport_residuals"]["largest"], *block["airport_residuals"]["smallest"]]  # fmt: skip
        for g in groups:
            for name in METRICS:
                assert pinned_labels(g[name]) == PINNED
        totals = block["network_window_totals"][METRICS[0]]
        assert {v["label"] for v in totals["control_values"].values()} == {"observed"}
        assert totals["control_min"]["label"] == totals["control_max"]["label"] == "observed"


def test_m_and_d_never_carry_the_old_labels(client: TestClient) -> None:
    detail = ok(client, f"/validation/{ok(client, '/validation')['records'][0]['record_id']}")

    def walk(node: Any) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("M", "D") and isinstance(v, dict) and "label" in v:
                    found.append((k, v["label"]))
                found += walk(v)
        elif isinstance(node, list):
            for v in node:
                found += walk(v)
        return found

    pairs = set(walk(detail)) | set(walk(ok(client, "/validation")))
    assert pairs == {("M", "attributed_model"), ("D", "attributed_data")}


# --- integrity ------------------------------------------------------------------------------------------------------

def test_a_bundle_file_that_differs_from_the_manifest_is_refused(tmp_path: Path) -> None:
    shutil.copytree(BUNDLE, tmp_path / "bundle")
    target = tmp_path / "bundle" / "baseline" / "hourly_network.csv"
    target.write_bytes(target.read_bytes() + b"\n")
    paths = fresh_paths(tmp_path)
    app_client = TestClient(create_app(ApiContext(Paths(**{**paths.__dict__, "bundle_dir": tmp_path / "bundle"}))))
    response = app_client.get("/validation")
    assert response.status_code == 500 and "differs from the manifest" in response.json()["detail"]


def test_without_a_bundle_validation_says_so(tmp_path: Path) -> None:
    paths = fresh_paths(tmp_path)
    app_client = TestClient(create_app(ApiContext(Paths(**{**paths.__dict__, "bundle_dir": tmp_path / "nothing"}))))
    response = app_client.get("/validation")
    assert response.status_code == 404 and "regenerate" in response.json()["detail"]
    ok(app_client, "/incidents")  # the other views do not depend on it


def test_only_the_defined_labels_appear(client: TestClient) -> None:
    def labels(node: Any) -> set[str]:
        if isinstance(node, dict):
            own = {node["label"]} if "value" in node and node.get("label") in LABELS else set()
            return own.union(*(labels(v) for v in node.values())) if node else own
        if isinstance(node, list):
            return set().union(*(labels(v) for v in node)) if node else set()
        return set()

    detail = ok(client, f"/validation/{ok(client, '/validation')['records'][0]['record_id']}")
    assert labels(detail) == {"observed", "modelled", "attributed_model", "attributed_data", "residual"}


# --- with the optional artifacts present ---------------------------------------------------------------------------

HAVE_RUNS = (FROZEN / "runs" / "runs.sqlite").exists()
HAVE_VALIDATION = (REPO_ROOT / "data" / "validation" / "validation.sqlite").exists()


@pytest.fixture(scope="module")
def full_client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    return TestClient(create_app(ApiContext(Paths(runtime_dir=tmp_path_factory.mktemp("full"), database_url=None))))


@pytest.mark.slow
@pytest.mark.skipif(not HAVE_RUNS, reason="data/frozen/runs/ is not present")
def test_with_the_run_artifacts_the_tail_and_state_views_are_served(full_client: TestClient) -> None:
    jfk = ok(full_client, f"/incidents/{INCIDENT}/network/airport/JFK")
    tail = next(f["tail"] for f in jfk["departures"] if f["tail"] and f["fate"] == "simulated")
    chain = ok(full_client, f"/incidents/{INCIDENT}/network/tail/{tail}")["chain"]
    assert chain and all(set(f["simulated"]) == {"no_outage", "outage"} for f in chain)
    simulated = [f for f in chain if f["simulated"]["outage"] is not None]
    assert simulated and all(f["simulated"]["outage"]["departure_delay"]["label"] == "modelled" for f in simulated)
    run = frozen_entries()[0]["outage"]["run_id"]
    assert ok(full_client, f"/runs/{run}")["results"]["present"] is True
    states = ok(full_client, f"/runs/{run}/states?airport=JFK")["airports"][0]
    assert states["samples"] and states["samples"][0]["queue_length"]["label"] == "modelled"


@pytest.mark.slow
@pytest.mark.skipif(not HAVE_VALIDATION, reason="data/validation/ is not present")
def test_with_full_validation_results_the_panels_and_airport_hours_are_served(full_client: TestClient) -> None:
    record = ok(full_client, "/validation")["records"][0]
    detail = ok(full_client, f"/validation/{record['record_id']}")
    assert detail["detail"] == "full" and detail["observed_delay_cause_diagnostic"]["label"] == "observed"
    assert "not causal proof" in detail["observed_delay_cause_diagnostic"]["title"]
    seen = {}
    for row in detail["observed_delay_cause_diagnostic"]["rows"]:
        for name, value in row["causes"].items():
            seen[name] = value["incident"]["label"]
    assert seen == {"CarrierDelay": "not_attributed", "WeatherDelay": "not_attributed", "SecurityDelay": "not_attributed",
                    "NASDelay": "attributed_data", "LateAircraftDelay": "attributed_data"}  # fmt: skip
    row = detail["modelled_delay_components"]["rows"][0]
    assert detail["modelled_delay_components"]["label"] == "modelled"
    assert {v["label"] for part in ("baseline", "outage", "m") for v in row[part].values()} == {"attributed_model"}
    hours = ok(full_client, f"/validation/{record['record_id']}/airport-hours?airport=jfk")
    assert hours["airport"] == "JFK" and hours["positions"]["included"][0]["k"]["label"] == "observed"
    for pv in ("included", "excluded"):
        for row in hours["positions"][pv]:
            for name in METRICS:
                assert pinned_labels(row[name]) == PINNED
    assert ok(full_client, f"/validation/{record['record_id']}?panels=false")["observed_delay_cause_diagnostic"]["available"] is False
    panels = ok(full_client, f"/validation/{record['record_id']}/panels?airport=atl")
    assert panels["title"] == "Approximate mechanism comparison \u2014 not causal proof" and panels["airport"] == "ATL"
    assert {r["airport"] for r in panels["observed"]["rows"]} == {"ATL"} and {r["airport"] for r in panels["modelled"]["rows"]} == {"ATL"}
    assert set(panels) == {"record_id", "variant", "airport", "summary_window_utc", "title", "note", "observed", "modelled"}  # nothing computed between them
    totals = panels["observed"]["network_window_totals"]
    assert totals["WeatherDelay"]["difference"]["label"] == "not_attributed" and totals["NASDelay"]["difference"]["label"] == "attributed_data"
    m = panels["modelled"]["network_window_totals"]
    assert {v["m"]["label"] for v in m.values()} == {"attributed_model"}
    detail_rows = ok(full_client, f"/validation/{record['record_id']}")["modelled_delay_components"]["rows"]
    window = panels["summary_window_utc"]
    expected = sum(r["m"]["outage_hold"]["value"] for r in detail_rows if window["start"] <= r["hour_utc"] < window["end"])
    assert m["outage_hold"]["m"]["value"] == expected


@pytest.mark.slow
@pytest.mark.skipif(not HAVE_RUNS, reason="data/frozen/runs/ is not present")
def test_a_frozen_run_re_runs_byte_identically(full_client: TestClient) -> None:
    entry = frozen_entries()[0]
    body = ok(full_client, f"/runs/{entry['no_outage']['run_id']}") and full_client.post(f"/runs/{entry['no_outage']['run_id']}/verify").json()
    assert body["byte_identical"] is True and body["source"] == "frozen"
    assert body["stored_result_sha256"] == body["rerun_result_sha256"] == entry["no_outage"]["result_sha256"]
    assert body["matches_frozen_record"] is True


@pytest.mark.slow
def test_live_runs_reproduce_the_frozen_baseline_and_make_a_record(tmp_path: Path) -> None:
    app_client = TestClient(create_app(ApiContext(Paths(runtime_dir=tmp_path / "rt", database_url=None))))
    base = app_client.post("/scenarios/live-s-no-outage/runs").json()["id"]
    outage = app_client.post("/scenarios/live-s-outage/runs").json()["id"]
    created = app_client.post("/validation", json={"outage_run_id": outage, "no_outage_run_id": base})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["origin"] == "live" and body["variant"] == "live" and bare_numbers(body) == []
    committed = ok(app_client, "/validation")["records"][0]
    assert committed["variant"] == "baseline"
    m_live = body["positions"]["included"]["headline"]["total_excess_departure_delay_minutes"]
    m_committed = committed["positions"]["included"]["headline"]["total_excess_departure_delay_minutes"]
    assert (m_live["M"]["value"], m_live["D"]["value"]) == (m_committed["M"]["value"], m_committed["D"]["value"])
    detail = ok(app_client, f"/validation/{body['record_id']}")
    assert detail["detail"] == "full" and detail["origin"] == "live"
    again = app_client.post("/validation", json={"outage_run_id": outage, "no_outage_run_id": base})
    assert again.json()["record_id"] == body["record_id"]  # the same runs and results give the same record
    assert app_client.post("/validation", json={"outage_run_id": base, "no_outage_run_id": outage}).status_code == 409
    assert app_client.post("/validation", json={"outage_run_id": "x", "no_outage_run_id": "y"}).status_code == 404
