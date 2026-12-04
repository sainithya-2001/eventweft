"""MCP evidence tools: claims, timeline, ground-stop candidates and conflicts (eventweft-mcp requirements 2 to 4).

Each tool must return what the corresponding API endpoint returns, keep every claim's source, quote and locator, and
derive conflicts from the config and evidence alone. The tool functions need no MCP SDK.
"""
from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.api.labels import DERIVED_LABELS, LABELS, bare_numbers
from eventweft.config import CONFIG_PATH, REPO_ROOT
from eventweft.evidence.seed import SEED_PATH
from eventweft.mcp import tools
from eventweft.mcp.context import ReadOnlyContext
from eventweft.mcp.tools import ToolInputError

pytestmark = pytest.mark.evidence

INCIDENT = "faa-notam-2023-01-11"
FROZEN = REPO_ROOT / "data" / "frozen" / "baseline_2023.json"
ALLOWED = LABELS + DERIVED_LABELS


def fresh_paths(root: Path, **changes: Any) -> Paths:
    frozen = root / "frozen"
    frozen.mkdir(parents=True, exist_ok=True)
    if FROZEN.is_file():
        shutil.copy(FROZEN, frozen / "baseline_2023.json")
    return Paths(frozen_dir=frozen, validation_dir=root / "no-validation", runtime_dir=root / "runtime", database_url=None, **changes)


@pytest.fixture(scope="module")
def ctx(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ReadOnlyContext]:
    context = ReadOnlyContext(fresh_paths(tmp_path_factory.mktemp("mcp-evidence")))
    yield context
    context.close()


@pytest.fixture(scope="module")
def api(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    return TestClient(create_app(ApiContext(fresh_paths(tmp_path_factory.mktemp("api-evidence")))))


def get(api: TestClient, url: str) -> Any:
    response = api.get(url)
    assert response.status_code == 200, (url, response.text[:300])
    return response.json()


# --- same values as the API --------------------------------------------------------------------------------------------

def test_list_claims_equals_the_claims_endpoint_with_source_quote_and_locator(ctx: ReadOnlyContext, api: TestClient) -> None:
    result = tools.list_claims(ctx)
    assert result["claims"] == get(api, f"/incidents/{INCIDENT}/claims")
    for claim in result["claims"]:
        assert claim["id"] and claim["text"] and claim["classification"] and claim["sources"]
        for source in claim["sources"]:
            assert source["source_id"] and source["title"] and source["publisher"] and source["url"] and source["source_type"]
            assert source["locator"] and (source["excerpt"] or source["dataset_ref"])
    assert bare_numbers(result, allowed=ALLOWED) == []


def test_list_claims_filters(ctx: ReadOnlyContext) -> None:
    reported = tools.list_claims(ctx, classification="reported")["claims"]
    assert reported and all(c["classification"] == "reported" for c in reported)
    assert tools.list_claims(ctx, classification="confirmed")["claims"] == []  # nothing in the seed is confirmed
    primary = tools.list_claims(ctx, source_type="primary")["claims"]
    secondary = tools.list_claims(ctx, source_type="secondary")["claims"]
    assert primary and all(any(s["source_type"] == "primary" for s in c["sources"]) for c in primary)
    assert {c["id"] for c in primary} | {c["id"] for c in secondary} == {c["id"] for c in tools.list_claims(ctx)["claims"]}


def test_get_claim_equals_the_endpoint_entry_and_names_its_timeline_events(ctx: ReadOnlyContext, api: TestClient) -> None:
    claims = {c["id"]: c for c in get(api, f"/incidents/{INCIDENT}/claims")}
    timeline = get(api, f"/incidents/{INCIDENT}/timeline")
    for claim_id, claim in claims.items():
        result = tools.get_claim(ctx, claim_id.lower())
        assert result["claim"] == claim
        assert result["timeline_event_ids"] == [e["id"] for e in timeline if e["claim_id"] == claim_id]


def test_get_timeline_equals_the_timeline_endpoint(ctx: ReadOnlyContext, api: TestClient) -> None:
    events = tools.get_timeline(ctx)["events"]
    assert events == get(api, f"/incidents/{INCIDENT}/timeline")
    assert [(e["time_utc"], e["id"]) for e in events] == sorted((e["time_utc"], e["id"]) for e in events)


def test_ground_stop_candidates_equal_the_incident_endpoint(ctx: ReadOnlyContext, api: TestClient) -> None:
    result = tools.get_ground_stop_candidates(ctx)
    incident = get(api, f"/incidents/{INCIDENT}")
    assert result["ground_stop"] == incident["ground_stop"]
    assert result["summary_window_utc"] == incident["summary_window_utc"]
    assert result["config_state"] == incident["config_state"]
    assert result["ground_stop"]["selected"]["classification"] == "assumed" and result["ground_stop"]["selected"]["rationale"]


# --- conflicts ------------------------------------------------------------------------------------------------------------

def test_find_conflicts_gives_both_end_readings_with_their_claims_and_sources(ctx: ReadOnlyContext, api: TestClient) -> None:
    result = tools.find_conflicts(ctx)
    assert bare_numbers(result, allowed=ALLOWED) == []
    incident = get(api, f"/incidents/{INCIDENT}")
    claims = {c["id"]: c for c in get(api, f"/incidents/{INCIDENT}/claims")}
    sources = {s["id"]: s for s in get(api, f"/incidents/{INCIDENT}/sources")}
    (conflict,) = result["conflicts"]
    assert conflict["boundary"] == "end"
    readings = {r["model_reading_utc"]: r for r in conflict["readings"]}
    assert set(readings) == {c["end"]["model_reading_utc"] for c in incident["ground_stop"]["candidates"]}
    for candidate in incident["ground_stop"]["candidates"]:
        reading = readings[candidate["end"]["model_reading_utc"]]
        assert reading["candidate_label"] == candidate["label"]
        assert reading["wording"] == candidate["end"]["wording"] and reading["precision"] == candidate["end"]["precision"]
        assert reading["source"]["id"] == candidate["source_id"] and reading["source"]["title"] == sources[candidate["source_id"]]["title"]
        for claim in reading["claims"]:
            assert claim == claims[claim["id"]]
            assert any(s["source_id"] == candidate["source_id"] for s in claim["sources"])
    assert {c["id"] for r in conflict["readings"] for c in r["claims"]} == {"C02", "C04"}
    assert conflict["gap"] == {"value": 17, "label": "modelled", "unit": "minutes", "note": conflict["gap"]["note"]}
    assert conflict["selected"]["model_reading_utc"] == incident["ground_stop"]["selected"]["end_utc"]
    assert conflict["selected"]["classification"] == "assumed"
    (start,) = result["agreeing"]
    assert start["boundary"] == "start" and {c["id"] for r in start["readings"] for c in r["claims"]} == {"C01", "C05"}


def test_find_conflicts_follows_the_config_not_hard_coded_values(tmp_path: Path) -> None:
    """With the second candidate's end reading moved to the first's, there is no conflict left."""
    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    first, second = config["ground_stop"]["candidates"][:2]
    second["end"]["model_reading_utc"] = first["end"]["model_reading_utc"]
    changed = tmp_path / "replay.yaml"
    changed.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    context = ReadOnlyContext(fresh_paths(tmp_path, config_path=changed))
    try:
        result = tools.find_conflicts(context)
        assert result["conflicts"] == []
        assert {a["boundary"] for a in result["agreeing"]} == {"start", "end"}
    finally:
        context.close()


def test_a_saved_seed_is_seen_by_the_next_call(tmp_path: Path) -> None:
    """The server is long-running: the evidence-save hook needs the new file, not the cached one."""
    from eventweft.mcp.server import ContextHolder

    seed = tmp_path / "evidence.yaml"
    shutil.copy(SEED_PATH, seed)
    holder = ContextHolder(lambda: ReadOnlyContext(fresh_paths(tmp_path, seed_path=seed)))
    try:
        before = holder.call(lambda c: tools.get_claim(c, "C02"), "get_claim:C02")["claim"]["text"]  # cached, as the server does
        data = yaml.safe_load(seed.read_text(encoding="utf-8"))
        next(c for c in data["claims"] if c["id"] == "C02")["text"] = before + " (edited)"
        seed.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        assert holder.call(lambda c: tools.get_claim(c, "C02"), "get_claim:C02")["claim"]["text"] == before + " (edited)"
    finally:
        holder.close()


# --- errors --------------------------------------------------------------------------------------------------------------

def test_unknown_ids_and_filter_values_are_errors_that_list_the_valid_values(ctx: ReadOnlyContext) -> None:
    with pytest.raises(ToolInputError, match="valid claim ids: C01, C02"):
        tools.get_claim(ctx, "C99")
    with pytest.raises(ToolInputError, match="valid values: confirmed, reported, inferred, assumed, hypothetical"):
        tools.list_claims(ctx, classification="likely")
    with pytest.raises(ToolInputError, match="valid values: primary, secondary"):
        tools.list_claims(ctx, source_type="blog")
