# Requirements Document — EVENTWEFT MCP server
## Introduction
The EVENTWEFT MCP server exposes the v0.1 investigation of the **January 11, 2023 FAA NOTAM outage and nationwide ground stop** to Kiro, and to any other Model Context Protocol client, as read-only tools. An agent can then answer questions about the incident from the same evidence, frozen runs and validation results that the API and the interface show. Every number keeps its label, and every claim keeps its source.

The server runs in-process over stdio. It reads committed files through the functions the FastAPI app already uses, so its answers equal the API's answers. It needs no running API server.

**Success criterion:** In a Kiro chat, an agent answers "Which sources disagree about when the ground stop ended?", "How much of the extra delay does the model reproduce?" and "What if the stop had been lifted 17 minutes earlier?" from the server's tools alone. Each answer cites claim ids and sources, keeps every number's label, and uses no causal language.
### Glossary
The v0.1 glossary (`.kiro/specs/eventweft-v0-1/requirements.md`) applies. Additional terms:

| Term | Meaning |
|---|---|
| MCP | Model Context Protocol: a client (Kiro) lists a server's tools and calls them with typed arguments. |
| Tool | A named, described operation the server exposes. Kiro shows the description to the agent. |
| Labelled number | `{"value": ..., "label": ...}`, with an optional `unit`, exactly as `backend/eventweft/api/labels.py` defines it. The label is one of `observed`, `modelled`, `attributed_model`, `attributed_data`, `not_attributed`, `residual`. |
| Corresponding endpoint | The API route that serves the same data as a tool, for example `get_timeline` and `GET /incidents/{id}/timeline`. |
| Error result | A normal tool result `{"error": "<message>"}` that says what was not found and what is valid. It is not a raised exception and not a protocol error. |
| Conflict | Two or more ground-stop candidates in the replay configuration whose readings of the same boundary (start or end) differ. |
| Response variant | A frozen variant with the baseline's rate table and different ground-stop windows (today `ground_stop_S2` and `staggered_ewr_atl`). The rate variants change calibration, not the response, and are not response variants. |
| Temporary runtime directory | A directory the server creates under the system temp directory at start and deletes at exit. It is the only place the server may write. |
---
## Requirement 1 — Read-only server
**User story:** As a project owner, I want the server to be unable to change the investigation, so that an agent can use it freely without altering evidence, configuration or frozen results.
#### Acceptance criteria
1. THE MCP SERVER SHALL expose only the tools named in Requirements 3 to 8.
2. THE MCP SERVER SHALL NOT expose any tool that creates scenarios, runs or validation records, or that edits evidence, the replay configuration, the frozen record or any file under `data/` or `results/`.
3. THE MCP SERVER SHALL mark every tool as read-only in its MCP tool annotations (`readOnlyHint: true`, `destructiveHint: false`).
4. THE MCP SERVER SHALL write only inside the temporary runtime directory, and SHALL delete that directory when it exits.
5. WHEN `DATABASE_URL` is set THEN THE MCP SERVER SHALL read live runs and validation records from that database, and SHALL NOT create tables, triggers or rows in it. IF the database has no EVENTWEFT tables THEN THE MCP SERVER SHALL treat it as holding no live records.
6. WHEN `DATABASE_URL` is not set THEN THE MCP SERVER SHALL use no database server and no database file outside the temporary runtime directory. The evidence database is the in-memory SQLite database that the API also uses.
## Requirement 2 — Same data and same labels as the API
**User story:** As an agent, I want every value a tool returns to match what the API and the interface show, so that answers from Kiro and the web pages never disagree.
#### Acceptance criteria
1. THE MCP SERVER SHALL read committed data in-process, and SHALL reload cached evidence or configuration when its file changes on disk, so a saved `data/seed/evidence.yaml` is seen by the next tool call. It SHALL read committed data through the same functions the FastAPI app uses (`ApiContext` and the `api/*_service.py` modules). It SHALL NOT need a running API server.
2. WHERE an API route builds its response inline in `api/app.py` (incident, claims, timeline), THE SYSTEM SHALL move that code into a shared function that both the route and the tool call. The route's response SHALL be unchanged.
3. THE MCP SERVER SHALL return every number as a labelled number, with the same label and unit as the corresponding endpoint. A tool result SHALL contain no bare number (checked with `labels.bare_numbers`). One derived quantity is the exception to the six labels: the baseline share M ÷ D, which the API does not return and the interface shows with its own chip. It SHALL carry the interface's derived label `m_over_d`, defined in `api/labels.py` beside the six, and SHALL be returned with its M and D inputs and their labels.
4. THE MCP SERVER SHALL return every claim with its id, text, classification, confidence, valid time and uncertainty note, and, for each source reference, the source id, title, publisher, URL, source type, locator and quote (the stored excerpt).
5. WHEN a value does not exist THEN THE MCP SERVER SHALL return `null` with its label, never 0, as the API does.
6. THE MCP SERVER SHALL include, in every tool result that carries numbers, a `labels` note that names the label meanings used or points to `explain_label`.
## Requirement 3 — Evidence tools
**User story:** As an agent, I want to list and read the evidence claims with their sources, so that I can cite what each statement rests on.
#### Acceptance criteria
1. THE MCP SERVER SHALL provide `list_claims(classification?, source_type?)`, returning every claim of the incident ordered by claim id, filtered by claim classification and by the source type (`primary`, `secondary`) of at least one of its sources when those are given.
2. THE MCP SERVER SHALL provide `get_claim(claim_id)`, returning one claim in the same shape as `list_claims`.
3. THE MCP SERVER SHALL provide `get_timeline()`, returning the timeline events in chronological UTC order with ties broken by event id, each with its UTC time, original time text, original time zone, entity ids and supporting claim id, as `GET /incidents/{id}/timeline` returns them.
4. IF `claim_id` is unknown, or a filter value is not one of the allowed values, THEN THE MCP SERVER SHALL return an error result that lists the valid values.
## Requirement 4 — Conflicting sources and ground-stop candidates
**User story:** As an incident researcher, I want to see where the sources disagree and which reading the model uses, so that the selected ground-stop times are never presented as facts.
#### Acceptance criteria
1. THE MCP SERVER SHALL provide `get_ground_stop_candidates()`, returning every candidate from the replay configuration (label, source id, and for start and end: original wording, precision, model reading in UTC, approximation note), the selected start and end with their `assumed` classification and rationale, and the ground-stop claim ids, as `GET /incidents/{id}` returns them.
2. THE MCP SERVER SHALL provide `find_conflicts()`. For each ground-stop boundary (start, end) whose candidate readings differ, it SHALL return each reading with its candidate label, source (id, title, publisher, source type), original wording, precision, note and model reading in UTC, the claims that state it, the gap between the readings as a labelled number (`modelled`, minutes), and the reading the model selected with its rationale.
3. THE MCP SERVER SHALL link a reading to a claim only when the claim has a source reference to the candidate's source and its valid time equals the candidate's model reading.
4. THE MCP SERVER SHALL derive conflicts from the configuration and evidence alone. It SHALL NOT hard-code any claim id, source id or time.
5. WHEN all candidates agree on a boundary THEN THE MCP SERVER SHALL list that boundary as agreeing, with its reading and sources, and not as a conflict.
## Requirement 5 — Validation tools
**User story:** As an agent, I want the model's agreement with the observed data and its biggest misses, so that I can say how much of the extra delay the model reproduces and where it is furthest off.
#### Acceptance criteria
1. THE MCP SERVER SHALL provide `get_validation_summary(variant="baseline", position_unknown="included")`, returning for that variant and position treatment: D, M, E, R and the percentage error for both metrics, the observed and control-mean values, the peak and recovery hours, the incident-day cohort counts, the airports with the largest and smallest |R|, the summary window, the record id and its results SHA-256, and the limitations, with the same values as `GET /validation/{record_id}?panels=false`.
2. THE MCP SERVER SHALL provide `compare_response_variants()`, returning for each response variant, in the records' fixed order: its title, its description, the shift in minutes (`modelled`), the UTC time it names, its M (`attributed_model`), the difference baseline M minus variant M (`modelled`), that difference as a share of baseline M (`modelled`), and, for an earlier lift, the difference per minute of earlier release rounded to the nearest 100 (`modelled`); and the baseline share M ÷ D.
3. THE `compare_response_variants` logic SHALL be a Python port of `frontend/lib/whatif.ts` and SHALL give the same values from the same records. A test SHALL check both implementations against one shared expected-values file.
4. THE MCP SERVER SHALL return every variant it has a record for, in the fixed order of `GET /validation` (baseline first, then by name). It SHALL NOT rank variants or pick a best one.
5. IF `variant` or `position_unknown` is unknown THEN THE MCP SERVER SHALL return an error result that lists the valid values.
## Requirement 6 — Network tools
**User story:** As an agent, I want an airport's and an aircraft's view of the day, so that I can answer questions about one place or one tail.
#### Acceptance criteria
1. THE MCP SERVER SHALL provide `get_airport(iata)`, returning: scheduled departures and arrivals (`observed`), cancelled and diverted departures (`observed`), the position-unknown departure count (`modelled`), the departure rate per hour (`modelled`) with its classification (`inferred` or `assumed`) and the note that it is a throughput proxy, not capacity, and D, M and R per scheduled departure and in total over the summary window for the baseline record (with position-unknown flights included), with the same values as `GET /incidents/{id}/network`, `GET /incidents/{id}/network/airport/{iata}` and `GET /validation/{record_id}`.
2. THE `get_airport` result SHALL NOT include the per-flight lists. It SHALL name the endpoint that serves them.
3. THE MCP SERVER SHALL provide `get_tail(tail)`, returning the aircraft's rotation chain in scheduled order, each flight with its observed times and delay and its simulated departure, delay and delay components in the no-outage and outage runs, as `GET /incidents/{id}/network/tail/{tail}` returns them.
4. THE MCP SERVER SHALL accept airport and tail codes in any letter case.
5. IF the airport or tail is unknown THEN THE MCP SERVER SHALL return an error result. IF the run artifacts needed for simulated values are not present THEN it SHALL return an error result with the regeneration command.
## Requirement 7 — Verify a frozen run
**User story:** As a reviewer, I want to check from Kiro that a frozen run reproduces byte for byte, so that I can trust the numbers without rebuilding anything.
#### Acceptance criteria
1. THE MCP SERVER SHALL provide `verify_frozen_run(run_id)`, which re-runs one frozen run from its stored record and stored initial conditions and reports whether the new result is byte-identical to the stored result, with the stored, re-run and recorded SHA-256 values and whether the stored result matches the frozen record, as `POST /runs/{run_id}/verify` reports it.
2. THE `verify_frozen_run` tool SHALL write nothing outside the temporary runtime directory.
3. THE `verify_frozen_run` tool SHALL accept only run ids in `data/frozen/baseline_2023.json`. IF the id is unknown THEN it SHALL return an error result that lists the frozen run ids.
4. IF `data/frozen/runs/` is not present THEN THE `verify_frozen_run` tool SHALL return an error result with the regeneration command.
## Requirement 8 — Explain a label
**User story:** As an agent, I want the meaning of each label, so that I describe every number correctly.
#### Acceptance criteria
1. THE MCP SERVER SHALL provide `explain_label(label)`, returning the label's meaning, what kinds of numbers carry it, and the wording to use and to avoid when describing such a number.
2. THE label meanings SHALL come from one definition in `api/labels.py` that the module's documentation also describes. The tool SHALL NOT keep a second copy.
3. IF the label is unknown THEN THE MCP SERVER SHALL return an error result that lists the six labels. The derived label `m_over_d` SHALL also be explained.
## Requirement 9 — Tool descriptions and errors
**User story:** As an agent in Kiro, I want each tool to say what it returns and when to use it, so that I pick the right tool and read its result correctly.
#### Acceptance criteria
1. THE MCP SERVER SHALL give every tool a description that says what it returns, what each parameter means and which values it accepts, which labels its numbers carry, and which claims or sources to cite.
2. THE MCP SERVER SHALL give every parameter a type, and a closed set of allowed values (an enum) where one exists.
3. THE MCP SERVER SHALL return an error result for every expected failure (unknown id, unknown filter value, missing optional artifact) and SHALL NOT let such a failure raise to the client.
4. THE MCP SERVER SHALL use no causal wording ("caused", "due to", "led to", "because of") in any tool description or fixed text it returns.
## Requirement 10 — Packaging and Kiro wiring
**User story:** As a developer, I want to install and register the server with one step each, so that Kiro can use it from a fresh clone.
#### Acceptance criteria
1. THE SYSTEM SHALL add the MCP SDK (`mcp` package) as an optional dependency group `[mcp]` in `backend/pyproject.toml`, with a one-line justification. The API and the test suite without that group SHALL work as before.
2. THE MCP SERVER SHALL start with `python -m eventweft.mcp` over stdio.
3. THE SYSTEM SHALL register the server as `eventweft` in `.kiro/settings/mcp.json`, using the backend virtual environment's Python on Windows, with every tool in `autoApprove`.
4. THE SYSTEM SHALL add `.kiro/steering/investigation-answers.md` (`inclusion: always`): when answering a question about the incident, use the eventweft MCP tools rather than reading files, cite claim ids and sources, keep every number's label, and use no causal language.
5. THE SYSTEM SHALL add a hook to `.kiro/hooks/eventweft-hooks.json`: WHEN `data/seed/evidence.yaml` is saved THEN THE agent SHALL be asked to run `find_conflicts` and `get_ground_stop_candidates` and to report any new or changed conflict.
6. THE README SHALL have a section "Ask the investigation from Kiro (MCP)" with the setup steps, how to change the command on macOS and Linux, and three example questions.
7. `KIRO_NOTES.md` SHALL have a section "MCP: the investigation as Kiro tools" covering what the server exposes, why it is read-only, the steering file and the hook.
## Requirement 11 — Tests
**User story:** As a maintainer, I want tests that tie the server to the API, so that the two cannot drift apart.
#### Acceptance criteria
1. THE SYSTEM SHALL test that each tool returns the same values as its corresponding endpoint.
2. THE SYSTEM SHALL test that no tool result contains a bare number.
3. THE SYSTEM SHALL test that unknown ids and filter values return error results.
4. THE SYSTEM SHALL test that the server's tool list is exactly the tools in Requirements 3 to 8, each marked read-only, and that it has no tool whose name or description suggests a write.
5. THE SYSTEM SHALL test that `compare_response_variants` gives 135,579 minutes for `ground_stop_S2` and 41,369 minutes for `staggered_ewr_atl`, and that the frontend What-if and the Python port agree on the shared expected-values file.
6. THE SYSTEM SHALL test that a tool run, including `verify_frozen_run`, leaves `data/`, `results/` and the database at `DATABASE_URL` unchanged.
7. Tests SHALL use the existing area markers: `evidence` for the claim and conflict tools, `validation` for the summary and variant tools, `runs` for `verify_frozen_run`. Tests that need the MCP SDK SHALL be skipped when it is not installed. `scripts/check_test_selection.py` SHALL still pass.
8. `eventweft/mcp/` SHALL pass `mypy --strict`.
