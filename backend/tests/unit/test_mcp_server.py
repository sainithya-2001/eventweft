"""The MCP server itself: read-only tool list, descriptions, error results, no writes, and verify_frozen_run
(eventweft-mcp requirements 1, 7, 9 and 11). Uses the SDK's in-process client; skipped without the `[mcp]` extra.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

from fastapi.testclient import TestClient  # noqa: E402
from mcp import Client  # noqa: E402

from eventweft.api.app import create_app  # noqa: E402
from eventweft.api.context import ApiContext, Paths  # noqa: E402
from eventweft.api.labels import DERIVED_LABELS, LABEL_MEANINGS, LABELS, bare_numbers  # noqa: E402
from eventweft.config import REPO_ROOT  # noqa: E402
from eventweft.evidence.models import CLASSIFICATIONS, SOURCE_TYPES  # noqa: E402
from eventweft.mcp import server as server_module  # noqa: E402
from eventweft.mcp import tools  # noqa: E402
from eventweft.mcp.context import ReadOnlyContext  # noqa: E402
from eventweft.mcp.server import TOOL_NAMES, ContextHolder, build_server  # noqa: E402
from eventweft.runs.records import Base as RunsBase  # noqa: E402

pytestmark = pytest.mark.runs

FROZEN = REPO_ROOT / "data" / "frozen"
HAVE_FROZEN = (FROZEN / "baseline_2023.json").exists()
HAVE_RUNS = (FROZEN / "runs" / "runs.sqlite").exists()
ALLOWED = LABELS + DERIVED_LABELS
WRITE_VERBS = ("create", "run_", "add", "set", "update", "delete", "edit", "write", "freeze", "execute", "post", "save", "remove")
CAUSAL = re.compile(r"\b(caus\w*|because|due to|led to|lead to|resulted in|results? from|blam\w*|responsible for|triggered)\b", re.IGNORECASE)


def fresh_paths(root: Path) -> Paths:
    frozen = root / "frozen"
    frozen.mkdir(parents=True, exist_ok=True)
    if HAVE_FROZEN:
        shutil.copy(FROZEN / "baseline_2023.json", frozen / "baseline_2023.json")
    return Paths(frozen_dir=frozen, validation_dir=root / "no-validation", runtime_dir=root / "runtime", database_url=None)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


async def listed_tools(holder: ContextHolder) -> list[Any]:
    server, _ = build_server(holder)
    async with Client(server) as client:
        return list((await client.list_tools()).tools)


async def call(holder: ContextHolder, name: str, arguments: dict[str, Any]) -> Any:
    server, _ = build_server(holder)
    async with Client(server) as client:
        return await client.call_tool(name, arguments)


@pytest.fixture(scope="module")
def holder(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ContextHolder]:
    root = tmp_path_factory.mktemp("mcp-server")
    h = ContextHolder(lambda: ReadOnlyContext(fresh_paths(root)))
    yield h
    h.close()


# --- the tool list ---------------------------------------------------------------------------------------------------------

def test_the_server_exposes_exactly_the_read_only_tools(holder: ContextHolder) -> None:
    listed = run(listed_tools(holder))
    assert sorted(t.name for t in listed) == sorted(TOOL_NAMES)
    assert len(TOOL_NAMES) == 11
    for t in listed:
        assert t.annotations is not None, t.name
        assert t.annotations.read_only_hint is True and t.annotations.destructive_hint is False, t.name
        assert not t.name.startswith(WRITE_VERBS), t.name
        assert t.description and len(t.description) > 80, t.name


def test_descriptions_and_fixed_text_use_no_causal_wording(holder: ContextHolder) -> None:
    for t in run(listed_tools(holder)):
        assert not CAUSAL.search(t.description or ""), (t.name, CAUSAL.search(t.description or ""))
        assert not CAUSAL.search(json.dumps(t.input_schema)), t.name
    assert not CAUSAL.search(server_module.INSTRUCTIONS)
    for label in (*LABELS, *DERIVED_LABELS):
        assert not CAUSAL.search(json.dumps(tools.explain_label(label))), label


def test_closed_value_sets_are_enums_in_the_input_schema(holder: ContextHolder) -> None:
    schemas = {t.name: t.input_schema for t in run(listed_tools(holder))}

    def enum(schema: dict[str, Any]) -> list[str]:
        options = schema.get("anyOf", [schema])
        return next(o["enum"] for o in options if "enum" in o)

    assert enum(schemas["list_claims"]["properties"]["classification"]) == list(CLASSIFICATIONS)
    assert enum(schemas["list_claims"]["properties"]["source_type"]) == list(SOURCE_TYPES)
    assert enum(schemas["get_validation_summary"]["properties"]["position_unknown"]) == ["included", "excluded"]
    assert enum(schemas["explain_label"]["properties"]["label"]) == [*LABELS, *DERIVED_LABELS]
    assert set(LABEL_MEANINGS) == set(LABELS)


# --- results and errors through the protocol --------------------------------------------------------------------------

def test_a_tool_result_is_structured_and_labelled(holder: ContextHolder) -> None:
    result = run(call(holder, "find_conflicts", {}))
    assert result.is_error is False
    assert result.structured_content["conflicts"][0]["gap"]["label"] == "modelled"
    assert bare_numbers(result.structured_content, allowed=ALLOWED) == []


@pytest.mark.parametrize(
    ("name", "arguments", "expected"),
    [
        ("get_claim", {"claim_id": "C99"}, "valid claim ids: C01"),
        ("get_airport", {"iata": "XXX"}, "unknown airport 'XXX'"),
        ("get_tail", {"tail": "N0NOPE"}, "unknown tail 'N0NOPE'"),
        ("get_validation_summary", {"variant": "best"}, "valid values: baseline"),
        ("verify_frozen_run", {"run_id": "nope"}, "unknown run_id 'nope'; valid values: "),
    ],
)
def test_unknown_ids_return_an_error_result_not_an_exception(holder: ContextHolder, name: str, arguments: dict[str, Any], expected: str) -> None:
    if name in ("get_validation_summary", "verify_frozen_run", "get_airport") and not HAVE_FROZEN:
        pytest.skip("needs the frozen record and bundle")
    result = run(call(holder, name, arguments))
    assert result.is_error is False
    assert set(result.structured_content) == {"error"} and expected in result.structured_content["error"]


def test_an_out_of_range_enum_is_rejected_with_the_allowed_values(holder: ContextHolder) -> None:
    result = run(call(holder, "explain_label", {"label": "certain"}))
    assert result.is_error is True
    assert "'observed'" in result.content[0].text and "'residual'" in result.content[0].text


# --- nothing is written ----------------------------------------------------------------------------------------------

def stamps(*roots: Path) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for root in roots:
        for path in root.rglob("*"):
            if path.is_file():
                st = path.stat()
                out[str(path)] = (st.st_size, st.st_mtime_ns)
    return out


def every_fast_tool(holder: ContextHolder) -> None:
    calls: list[tuple[str, dict[str, Any]]] = [
        ("list_claims", {}), ("get_claim", {"claim_id": "C02"}), ("find_conflicts", {}), ("get_timeline", {}),
        ("get_ground_stop_candidates", {}), ("get_validation_summary", {}), ("compare_response_variants", {}),
        ("get_airport", {"iata": "AUS"}), ("get_tail", {"tail": "N216NN"}), ("verify_frozen_run", {"run_id": "nope"}),
        ("explain_label", {"label": "observed"}),
    ]  # fmt: skip
    for name, arguments in calls:
        result = run(call(holder, name, arguments))
        assert result.is_error is False, (name, result.content)


@pytest.mark.skipif(not HAVE_FROZEN, reason="needs the frozen record and bundle")
def test_no_tool_writes_to_data_results_or_the_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With DATABASE_URL set to a SQLite file that has the runs tables (read-only) and to one without them."""
    with_tables = tmp_path / "with_tables.sqlite"
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite:///{with_tables.as_posix()}")
    RunsBase.metadata.create_all(engine)
    engine.dispose()
    empty = tmp_path / "empty.sqlite"
    sqlite3.connect(empty).close()
    for database in (with_tables, empty):
        before_db = database.read_bytes()
        before = stamps(REPO_ROOT / "data", REPO_ROOT / "results")
        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database.as_posix()}")
        holder = ContextHolder(lambda: ReadOnlyContext(Paths(runtime_dir=tmp_path / "unused")))
        every_fast_tool(holder)
        ctx = holder.get()
        temp = ctx.temp_dir
        assert ctx.paths.database_url == f"sqlite:///{database.as_posix()}"
        holder.close()
        assert not temp.exists()  # the temporary runtime directory is deleted
        assert database.read_bytes() == before_db
        assert stamps(REPO_ROOT / "data", REPO_ROOT / "results") == before
        assert not (tmp_path / "unused").exists()  # the API's runtime directory is never created
    tables = sqlite3.connect(empty).execute("select name from sqlite_master").fetchall()
    assert tables == []
    monkeypatch.delenv("DATABASE_URL")


def test_no_database_file_is_made_without_database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The runs database is an empty SQLite file inside the temporary directory, never in the API's runtime directory."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    ctx = ReadOnlyContext(fresh_paths(tmp_path))
    try:
        tools.get_claim(ctx, "C01")
        with ctx.session():
            pass
        assert list(tmp_path.rglob("*.sqlite")) == []
        assert [p.name for p in ctx.temp_dir.rglob("*.sqlite")] == ["runtime.sqlite"]
    finally:
        ctx.close()
    assert not ctx.temp_dir.exists()


# --- verify_frozen_run -----------------------------------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.skipif(not HAVE_RUNS, reason="data/frozen/runs/ is not present")
def test_verify_frozen_run_equals_the_api_and_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    entry = json.loads((FROZEN / "baseline_2023.json").read_text(encoding="utf-8"))["runs"][0]["no_outage"]
    before = stamps(REPO_ROOT / "data", REPO_ROOT / "results")
    holder = ContextHolder(lambda: ReadOnlyContext(Paths(runtime_dir=tmp_path / "unused")))
    try:
        result = run(call(holder, "verify_frozen_run", {"run_id": entry["run_id"]}))
    finally:
        holder.close()
    body = result.structured_content
    assert body["byte_identical"] is True and body["matches_frozen_record"] is True and body["source"] == "frozen"
    assert body["stored_result_sha256"] == body["rerun_result_sha256"] == entry["result_sha256"]
    assert stamps(REPO_ROOT / "data", REPO_ROOT / "results") == before
    assert not (tmp_path / "unused").exists()
    api = TestClient(create_app(ApiContext(Paths(runtime_dir=tmp_path / "api-rt", database_url=None))))
    assert api.post(f"/runs/{entry['run_id']}/verify").json() == body


def test_frozen_run_ids_come_from_the_frozen_record(holder: ContextHolder) -> None:
    if not HAVE_FROZEN:
        pytest.skip("needs the frozen record")
    record = json.loads((FROZEN / "baseline_2023.json").read_text(encoding="utf-8"))
    expected = [e[s]["run_id"] for e in record["runs"] for s in ("outage", "no_outage")]
    assert tools.frozen_run_ids(holder.get()) == expected


def test_python_dash_m_serves_the_tools_over_stdio() -> None:
    """What Kiro does: start `python -m eventweft.mcp` as a subprocess and list its tools over stdio."""
    import sys

    from mcp import StdioServerParameters

    async def go() -> list[str]:
        params = StdioServerParameters(command=sys.executable, args=["-m", "eventweft.mcp"], cwd=str(REPO_ROOT))
        async with Client(params) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            label = await client.call_tool("explain_label", {"label": "modelled"})
            assert label.structured_content["label"] == "modelled"
            return names

    assert sorted(run(go())) == sorted(TOOL_NAMES)
