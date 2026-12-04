"""MCP validation and network tools: the validation summary, the What-if comparison, an airport and a tail
(eventweft-mcp requirements 2, 5 and 6).

The summary and the airport run on committed files only, as on a fresh clone. The tail needs the regenerable run
artifacts and skips without them. The What-if port is checked against the expected-values file the frontend test also uses.
"""
from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, ArtifactsMissing, Paths
from eventweft.api.labels import DERIVED_LABELS, LABELS, bare_numbers
from eventweft.config import REPO_ROOT
from eventweft.mcp import tools
from eventweft.mcp.context import ReadOnlyContext
from eventweft.mcp.tools import ToolInputError
from eventweft.mcp.whatif import as_frontend, js_round, what_if
from eventweft.validation.cohorts import COHORT_NAMES

INCIDENT = "faa-notam-2023-01-11"
FROZEN = REPO_ROOT / "data" / "frozen"
BUNDLE = REPO_ROOT / "results" / "validation_2023"
FIXTURES = REPO_ROOT / "frontend" / "test" / "fixtures"
HAVE_BUNDLE = (BUNDLE / "manifest.json").exists() and (FROZEN / "baseline_2023.json").exists()
HAVE_RUNS = (FROZEN / "runs" / "runs.sqlite").exists()
ALLOWED = LABELS + DERIVED_LABELS
VARIANTS = ["baseline", "ground_stop_S2", "rate_p90", "rate_p99", "rate_peak", "staggered_ewr_atl"]

pytestmark = [pytest.mark.validation, pytest.mark.skipif(not HAVE_BUNDLE, reason="needs the committed bundle and frozen record")]


def fresh_paths(root: Path) -> Paths:
    frozen = root / "frozen"
    frozen.mkdir(parents=True, exist_ok=True)
    shutil.copy(FROZEN / "baseline_2023.json", frozen / "baseline_2023.json")
    return Paths(frozen_dir=frozen, validation_dir=root / "no-validation", runtime_dir=root / "runtime", database_url=None)


@pytest.fixture(scope="module")
def ctx(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ReadOnlyContext]:
    context = ReadOnlyContext(fresh_paths(tmp_path_factory.mktemp("mcp-validation")))
    yield context
    context.close()


@pytest.fixture(scope="module")
def api(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    return TestClient(create_app(ApiContext(fresh_paths(tmp_path_factory.mktemp("api-validation")))))


def get(api: TestClient, url: str) -> Any:
    response = api.get(url)
    assert response.status_code == 200, (url, response.text[:300])
    return response.json()


def record_id(api: TestClient, variant: str) -> str:
    return str(next(r["record_id"] for r in get(api, "/validation")["records"] if r["variant"] == variant))


# --- validation summary --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("position", ["included", "excluded"])
def test_validation_summary_equals_the_record_endpoint_for_every_variant(ctx: ReadOnlyContext, api: TestClient, position: str) -> None:
    assert tools.validation_variants(ctx) == VARIANTS
    for variant in VARIANTS:
        result = tools.get_validation_summary(ctx, variant, position)
        detail = get(api, f"/validation/{record_id(api, variant)}?panels=false")
        assert bare_numbers(result, allowed=ALLOWED) == []
        for key in tools.SUMMARY_KEYS:
            assert result[key] == detail[key], (variant, key)
        for key in tools.POSITION_KEYS:
            assert result[key] == detail["positions"][position][key], (variant, position, key)
        totals = result["network_window_totals"]["total_excess_departure_delay_minutes"]
        assert {f: totals[f]["label"] for f in ("observed", "D", "M", "E", "R", "percentage_error")} == {
            "observed": "observed", "D": "attributed_data", "M": "attributed_model", "E": "residual", "R": "residual", "percentage_error": "residual",
        }  # fmt: skip
        counts = result["network_window_totals"]["counts"]["incident"]
        assert list(counts) == list(COHORT_NAMES) and {c["label"] for c in counts.values()} == {"observed"}
        assert set(result["labels"]) >= {"observed", "attributed_data", "attributed_model", "residual"}


def test_validation_summary_errors(ctx: ReadOnlyContext) -> None:
    with pytest.raises(ToolInputError, match="valid values: baseline, ground_stop_S2"):
        tools.get_validation_summary(ctx, "best")
    with pytest.raises(ToolInputError, match="valid values: included, excluded"):
        tools.get_validation_summary(ctx, "baseline", "both")


# --- What-if --------------------------------------------------------------------------------------------------------------

def test_compare_response_variants_gives_the_what_if_numbers(ctx: ReadOnlyContext, api: TestClient) -> None:
    result = tools.compare_response_variants(ctx)
    assert bare_numbers(result, allowed=ALLOWED) == []
    cards = {c["variant"]: c for c in result["cards"]}
    assert list(cards) == ["ground_stop_S2", "staggered_ewr_atl"]  # rate variants left out, the records' fixed order
    assert js_round(cards["ground_stop_S2"]["difference_from_baseline"]["value"]) == 135_579
    assert js_round(cards["staggered_ewr_atl"]["difference_from_baseline"]["value"]) == 41_369
    assert cards["ground_stop_S2"]["shift"]["minutes"] == {"value": 17, "label": "modelled", "unit": "minutes"}
    assert cards["staggered_ewr_atl"]["shift"]["minutes"] == {"value": 52, "label": "modelled", "unit": "minutes"}
    assert cards["ground_stop_S2"]["per_minute_of_earlier_release"] == {"value": 8000, "label": "modelled", "unit": "minutes"}
    listing = {r["variant"]: r for r in get(api, "/validation")["records"]}
    for variant, card in cards.items():
        assert card["M"] == listing[variant]["positions"]["included"]["headline"]["total_excess_departure_delay_minutes"]["M"]
        assert card["M"]["label"] == "attributed_model" and card["difference_from_baseline"]["label"] == "modelled"
    share = result["baseline_share_reproduced"]
    assert share["label"] == "m_over_d" and share["value"] == share["of"]["M"]["value"] / share["of"]["D"]["value"]
    assert share["of"]["M"]["label"] == "attributed_model" and share["of"]["D"]["label"] == "attributed_data"


def test_the_python_what_if_agrees_with_the_frontend_on_the_shared_expected_values() -> None:
    """frontend/test/what-if.test.tsx checks lib/whatif.ts against the same file."""
    listing = json.loads((FIXTURES / "api" / "validation.json").read_text(encoding="utf-8"))["body"]
    incident = json.loads((FIXTURES / "api" / "incident.json").read_text(encoding="utf-8"))["body"]
    expected = json.loads((FIXTURES / "what-if-expected.json").read_text(encoding="utf-8"))
    result = what_if(listing["records"], incident)
    assert result is not None
    assert as_frontend(result) == {"cards": expected["cards"], "share": expected["share"]}


def test_the_tool_uses_the_same_records_as_the_recorded_api(ctx: ReadOnlyContext, api: TestClient) -> None:
    live = what_if(get(api, "/validation")["records"], get(api, f"/incidents/{INCIDENT}"))
    result = tools.compare_response_variants(ctx)
    assert live is not None
    for card, tool_card in zip(live.cards, result["cards"], strict=True):
        assert (tool_card["variant"], tool_card["M"], tool_card["difference_from_baseline"], tool_card["shift"]["minutes"]) == (
            card.variant, card.M, card.difference, card.minutes,
        )  # fmt: skip


def test_js_round_rounds_halves_up_as_math_round() -> None:
    assert [js_round(x) for x in (0.5, 1.5, 2.5, -0.5, -1.5, 79.75, 79.25)] == [1, 2, 3, 0, -1, 80, 79]


# --- airport and tail ------------------------------------------------------------------------------------------------

def test_get_airport_equals_the_network_and_validation_endpoints(ctx: ReadOnlyContext, api: TestClient) -> None:
    result = tools.get_airport(ctx, "atl")
    assert bare_numbers(result, allowed=ALLOWED) == []
    assert "departures" not in result and "arrivals" not in result  # per-flight lists are left out
    airport = get(api, f"/incidents/{INCIDENT}/network/airport/ATL")
    node = next(n for n in get(api, f"/incidents/{INCIDENT}/network?level=airport")["nodes"] if n["iata"] == "ATL")
    for key, value in airport["counts"].items():
        assert result["counts"][key] == value
    assert result["counts"]["cancelled_departures"] == node["cancelled_departures"]
    assert result["counts"]["diverted_departures"] == node["diverted_departures"]
    assert result["departure_capacity_dependency"] == node["departure_capacity_dependency"]
    rate = result["departure_capacity_dependency"]["parameters"]["departure_rate_per_hour"]
    assert rate["label"] == "modelled" and rate["value"] > 0
    detail = get(api, f"/validation/{record_id(api, 'baseline')}?panels=false")
    entry = next(a for a in detail["positions"]["included"]["airports_over_window"] if a["airport"] == "ATL")
    validation = result["validation"]
    assert validation is not None
    for key, value in entry.items():
        if key != "airport":
            assert validation[key] == value, key
    per_departure = validation["excess_departure_delay_minutes_per_scheduled_departure"]
    assert (per_departure["D"]["label"], per_departure["M"]["label"], per_departure["R"]["label"]) == ("attributed_data", "attributed_model", "residual")


def test_airport_and_tail_errors(ctx: ReadOnlyContext) -> None:
    with pytest.raises(ToolInputError, match="unknown airport 'XXX'"):
        tools.get_airport(ctx, "XXX")
    with pytest.raises(ToolInputError, match="unknown tail 'N0NOPE'"):
        tools.get_tail(ctx, "N0NOPE")


def test_get_tail_without_run_artifacts_says_how_to_regenerate(ctx: ReadOnlyContext) -> None:
    with pytest.raises(ArtifactsMissing, match="python -m eventweft.runs.regenerate"):
        tools.get_tail(ctx, "N216NN")


@pytest.mark.skipif(not HAVE_RUNS, reason="data/frozen/runs/ is not present")
def test_get_tail_equals_the_tail_endpoint(tmp_path: Path) -> None:
    paths = Paths(runtime_dir=tmp_path / "rt", database_url=None)
    context = ReadOnlyContext(paths)
    try:
        result = tools.get_tail(context, "n216nn")
        api = TestClient(create_app(ApiContext(paths)))
        expected = get(api, f"/incidents/{INCIDENT}/network/tail/N216NN")
        assert {k: v for k, v in result.items() if k != "labels"} == expected
        assert bare_numbers(result, allowed=ALLOWED) == []
        with pytest.raises(ToolInputError, match="unknown tail"):
            tools.get_tail(context, "N0NOPE")
    finally:
        context.close()
