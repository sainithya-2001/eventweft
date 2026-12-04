# Design Document — EVENTWEFT MCP server
## 1. Overview
The server is a thin, read-only layer over the API's own data functions. Each tool is a plain Python function that takes an `ApiContext` and returns a dict (`eventweft/mcp/tools.py`). It has no MCP import, so it is tested directly. A second module (`eventweft/mcp/server.py`) registers those functions with the MCP SDK, adds the descriptions, the typed parameters and the read-only annotations, and turns expected failures into error results.

```
Kiro ──stdio──> python -m eventweft.mcp
                  server.py   MCPServer("eventweft"), 10 tools, readOnlyHint, error results
                  tools.py    one function per tool: (ReadOnlyContext, args) -> dict
                  whatif.py   Python port of frontend/lib/whatif.ts
                  context.py  ReadOnlyContext(ApiContext): temporary runtime dir, no schema writes
                      │
                      ▼
                api/context.py, api/incident_service.py (new), api/validation_service.py,
                api/network_service.py, api/runs_service.py, api/labels.py
```

**SDK.** The official `mcp` package, version 2.x. In 2.x the class formerly named `FastMCP` is `MCPServer` (`mcp.server.mcpserver`), with the same decorators and the same stdio transport. The dependency is `mcp>=2.3,<3` in the optional group `[mcp]`.

**Same functions as the API (requirement 2.1).** The tools call `ApiContext` and the `api/*_service.py` functions. The incident, claims, sources and timeline responses are built inline in `api/app.py` today. They move into `api/incident_service.py`, and the routes call the new functions (§3).
## 2. Read-only context (`mcp/context.py`)
`ReadOnlyContext` subclasses `ApiContext`.

| Concern | Behaviour |
|---|---|
| Runtime directory | `tempfile.mkdtemp(prefix="eventweft-mcp-")`, passed as `Paths.runtime_dir`. `close()` deletes it; the server calls `close()` when the stdio session ends and from an `atexit` hook. |
| No `DATABASE_URL` | The runtime engine is SQLite in the temporary directory. Its tables are created there (allowed: that directory is the only writable place). It holds no rows. |
| `DATABASE_URL` set | The engine opens that URL. `engine` does not call `create_all` or `install_triggers`. If `sqlalchemy.inspect` finds none of the runs tables, the context uses the empty SQLite engine in the temporary directory instead, so the database is treated as holding no live records (requirement 1.5). |
| Live run results | With `DATABASE_URL` set, `runtime_store` reads from `EVENTWEFT_RUNTIME_DIR` (or `backend/.runtime`), where the API wrote them. `ArtifactStore.read` is the only call made on it. |
| Evidence | The in-memory SQLite database that `ApiContext` already builds from `data/seed/evidence.yaml`. |
| Writes | No method that writes is called: `ensure_live_scenarios`, `execute_live` and `create_record` are not reachable from any tool. |

**Reloading.** The server is long-running and `ApiContext` caches the evidence database, config and results for its lifetime. Before each tool call, `refresh()` compares the SHA-256 of the seed, the replay config, the frozen record and the bundle manifest with the previous call's (`_file_sha` recomputes a hash only when the size or modification time changes). A changed seed drops only the evidence caches. Any other change drops every cache. This makes the evidence-save hook (§7) see the saved file.

`verify_run` (runs_service) opens `ctx.session()` to look up a live run; on this context that is a read. The re-run happens in memory. `rerun` reads the stored initial conditions and returns a result; nothing is stored.
## 3. Moving the inline API code
New module `api/incident_service.py` with `incident_summary(ctx)`, `sources_json(ctx)`, `claims_json(ctx, incident_id)` and `timeline_json(ctx, incident_id)`. The code is moved unchanged, including key order, so the JSON bytes are unchanged. The routes in `app.py` keep their paths, status codes and the `known_incident` check, and return what these functions return.

**Byte check.** Before the move, `scripts/record_frontend_fixtures.py` and `scripts/export_static_snapshot.py` were run on the unchanged code: both reproduced the committed files. After the move, both run again, and `git status` must show no change under `frontend/test/fixtures/api/` or `frontend/public/snapshot/`. This runs before the `mcp` package is installed, so a difference can only come from the move. Any difference stops the work.
## 4. Labels (`api/labels.py`)
`LABEL_MEANINGS: Mapping[Label, LabelMeaning]`, a frozen dataclass with `meaning`, `carried_by` (the kinds of numbers), `say` (wording to use) and `avoid` (wording not to use). The module docstring points to it instead of repeating the table (requirement 8.2). `explain_label` returns one entry.

`DERIVED_LABEL_MEANINGS` holds the one derived label, `m_over_d` (M ÷ D), which the interface already uses (`frontend/lib/labels.ts`). `bare_numbers` and `is_labelled` take an `allowed` tuple, defaulting to the six labels, so API checks are unchanged; the MCP checks pass the six plus `m_over_d`.

`labels_used(result)` collects the labels a result uses and adds `"labels": {label: meaning}` to every tool result that has numbers (requirement 2.6). The helper walks the result the way `bare_numbers` does.
## 5. Tools (`mcp/tools.py`)
Each function returns a dict. Expected failures raise `ToolInputError` (a `ValueError`) or the API's own `LookupError` / `ArtifactsMissing`; `server.py` turns those into `{"error": message}`.

| Tool | Built from | Returns |
|---|---|---|
| `list_claims(classification?, source_type?)` | `incident_service.claims_json` | `{"incident_id", "claims": [...]}`, filtered; claim shape as the API |
| `get_claim(claim_id)` | same | `{"claim": {...}, "timeline_event_ids": [...]}` |
| `get_timeline()` | `incident_service.timeline_json` | `{"incident_id", "events": [...]}` |
| `get_ground_stop_candidates()` | `incident_service.incident_summary` | `{"incident_id", "config_state", "summary_window_utc", "ground_stop": {...}}`, the API's `ground_stop` object unchanged |
| `find_conflicts()` | config candidates + `claims_json` + `sources_json` | §5.1 |
| `get_validation_summary(variant, position_unknown)` | `validation_service.record_index`, `record_json(panels=False)` | §5.2 |
| `compare_response_variants()` | `summary_item` for each record, `incident_summary` | §5.3 |
| `get_airport(iata)` | `network_service.network_json`, `airport_json(runs=None)`, `load_results` + `labelled_metrics` | §5.4 |
| `get_tail(tail)` | `network_service.tail_json` | the API's tail response unchanged |
| `verify_frozen_run(run_id)` | `runs_service.verify_run` | the API's verify response unchanged |
| `explain_label(label)` | `LABEL_MEANINGS` | `{"label", "meaning", "carried_by", "say", "avoid"}` |
### 5.1 `find_conflicts`
For `boundary in ("start", "end")`: collect `(candidate, candidate.<boundary>)` for every candidate in `config.ground_stop.candidates` with that boundary set. Group by `model_reading_utc`.

- **One group:** the boundary goes in `agreeing`, with its reading, sources and claims.
- **More than one group:** it goes in `conflicts`, with:
  - each reading: `candidate_label`, `source` (id, title, publisher, source type, URL), `wording`, `precision`, `note`, `model_reading_utc` and `claims`;
  - `gap`: the latest reading minus the earliest, `num(minutes, "modelled", "minutes")`;
  - `selected`: the selected reading for that boundary, with its classification and rationale.

A reading's `claims` are the claims with a source link to `candidate.source_id` whose `valid_time` parses to `model_reading_utc` (requirement 4.3). Nothing names a claim, source or time in code. Today this gives one conflict, the end time: C02 at 14:07Z (Nolen testimony) against C04 at 13:50Z (FAA statements), 17 minutes apart. The start time agrees (C01, C05 at 12:15Z).
### 5.2 `get_validation_summary`
The record is the first in `record_index` with that variant; the allowed variants are the variants in the index. From `record_json(ctx, item, panels=False)` it returns these keys unchanged:
- `record_id`, `variant`, `description`, `origin`, `detail`, `results_sha256`;
- `ground_stop`, `rate_table`, `t0_utc`, `summary_window_utc`, `thresholds`, `control_days`, `position_unknown_flights`, `limitations`.

It also returns `position_unknown` and, from `positions[pv]`:
- `network_window_totals` (D, M, E, R, the percentage error, observed and control mean, control values and cohort counts);
- `peak_hour_utc` and `recovery_hour_utc`;
- `reporting_airports`;
- `airport_residuals`.

It leaves out `hourly_network` and `airports_over_window`, which are hundreds of rows. It names `GET /validation/{record_id}` for them.
### 5.3 `compare_response_variants` (`mcp/whatif.py`)
`what_if(records, incident) -> WhatIf | None` is a line-for-line port of `whatIfOf`. The inputs are the `GET /validation` records (`summary_item`) and the `GET /incidents/{id}` object.

Rounding uses `js_round(x) = math.floor(x + 0.5)`, because `Math.round` rounds halves up and Python's `round` rounds them to even. Times are parsed as UTC milliseconds, as `Date.getTime` does. Sorting is stable, as `Array.prototype.sort` is.

The result is serialised with the frontend's field meanings in snake_case:
- per card: `variant`, `kind`, `title`, `body_before`, `minutes`, `body_after`, `time`, `time_note`, `M`, `difference`, `difference_share`, `per_minute`;
- for the whole comparison: `share`.

The tool adds `description` (the record's), `record_id` and the baseline's `M` and `record_id`.

**Agreement test.** `frontend/test/fixtures/what-if-expected.json` holds the expected cards and share, in the frontend's camelCase. It is computed from the recorded fixtures `validation.json` and `incident.json`.
- `frontend/test/what-if.test.tsx` checks `whatIfOf(recorded)` against it.
- `backend/tests/unit/test_mcp_validation.py` checks `what_if(recorded)` against it, and checks that the tool's live result equals `what_if(recorded)`.

If either port changes, its test fails. The file is written once from the Python port and then checked by both sides. It is never regenerated by a test.
### 5.4 `get_airport`
- **Counts:** `counts` from `airport_json(ctx, code, None)`, giving departures, arrivals and position-unknown departures.
- **Network node:** from `network_json` it takes `cancelled_departures`, `diverted_departures`, `location` and `departure_capacity_dependency`. That holds the rate with its classification and the calibration evidence note "a throughput proxy from the calibration days, not capacity".
- **Validation:** `validation` comes from the baseline record, position-unknown flights included. It is the airport's entry in `airports_over_window`, formatted with `labelled_metrics`, with these fields:
  - for both metrics: observed, control mean, D, M, E, R and percentage error;
  - the incident cohort counts.

  It is `null` with a note when the airport is not in the record.
- **Per-flight lists:** `flights_url` names the API endpoint for them.
## 6. Server (`mcp/server.py`, `mcp/__main__.py`)
- `build_server(ctx_factory) -> MCPServer`. It registers each tool with `@server.tool(name=..., description=..., annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False))`.
- Parameters are typed. Closed sets use `Literal`, so the input schema has an `enum`:
  - classification: the five claim classifications;
  - source type: `primary`, `secondary`;
  - `position_unknown`: `included`, `excluded`;
  - the six labels.
- Variants and run ids are `str`: their allowed values come from the data and are listed in the description and in the error result.
- A shared wrapper calls the tool function. It returns `{"error": str(e)}` for `ToolInputError`, `LookupError` (which includes `ArtifactsMissing`) and `DataIntegrityError`. Any other exception propagates; the SDK then reports it as an error.
- The context is created lazily on the first call, so `initialize` and `tools/list` answer at once. The first data call loads the evidence and config (about a second). The network and validation inputs load on the first tool that needs them.
- `python -m eventweft.mcp` runs `server.run()` (stdio), then `ctx.close()`.

Tool descriptions say what the tool returns, the allowed values, the labels its numbers carry and what to cite. The wording rules are the same as the steering: no causal words. A test scans every description for them.
## 7. Kiro wiring
- **`.kiro/settings/mcp.json`:** `mcpServers.eventweft` has `command` `backend\.venv\Scripts\python.exe`, `args` `["-m", "eventweft.mcp"]`, `disabled: false`, and `autoApprove` set to the eleven tool names. The package is installed editable in the venv, so the Python process's working directory does not matter. Kiro's docs do not say how a relative `command` resolves. If Kiro cannot start it, the fallback is the absolute path, and the README explains both.
- **`.kiro/steering/investigation-answers.md`:** `inclusion: always`.
- **`.kiro/hooks/eventweft-hooks.json`:** a new hook `evidence-conflicts-on-save`, with `PostFileSave`, matcher `data/seed/evidence\.yaml$` and an `agent` action. Kiro fires file hooks only for changes the agent makes, not manual editor saves; the README says so. `check_test_selection.py` lists agent hooks as skipped, so it is unaffected.
## 8. Testing
New test modules use the existing area markers. Each one calls `pytest.importorskip("mcp")` where it needs the SDK:
- `tests/unit/test_mcp_evidence.py` (`evidence`): the claim, timeline, candidate and conflict tools;
- `tests/unit/test_mcp_validation.py` (`validation`): the summary, variant, airport and tail tools, and the What-if agreement;
- `tests/unit/test_mcp_server.py` (`runs`): the tool list, annotations, descriptions, error results, `verify_frozen_run` and no writes.

| Test | How |
|---|---|
| Same values as the API | A `TestClient` on `create_app` with the same `Paths` as the tool context. For each tool, compare the tool's fields with the endpoint's JSON. |
| No bare numbers | `bare_numbers(result) == []` for every tool, called with valid arguments. |
| Error results | Unknown claim, airport, tail, run, variant, filter value and label each return `{"error": ...}` naming the valid values. |
| Tool list | Through the SDK's in-memory client: the names are exactly the eleven tools, each has `readOnlyHint: true` and `destructiveHint: false`, no name starts with a write verb (`create`, `run_`, `add`, `set`, `update`, `delete`, `edit`, `write`, `freeze`, `execute`), and no description has a causal word. |
| What-if numbers | `ground_stop_S2` difference 135,579, `staggered_ewr_atl` 41,369; the agreement file (§5.3). |
| No writes | Hash every file under `data/` and `results/` before and after calling every tool, including `verify_frozen_run`, with `DATABASE_URL` set to a SQLite file. The file is unchanged and has no tables afterwards. The temporary runtime directory is gone after `close()`. |

`verify_frozen_run` re-runs a full-day simulation, so its tests are marked `slow` as well as `runs`, as the existing API verify test is. They skip when `data/frozen/runs/` is absent. The fast suite still covers the unknown-run and missing-artifacts errors.

`mypy --strict` gains `eventweft.mcp` and `eventweft.mcp.*`.
