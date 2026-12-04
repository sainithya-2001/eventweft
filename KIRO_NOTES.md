# How EVENTWEFT v0.1 was built with Kiro

A factual log for the Kiroween judges. Every statement points to a commit, a file in `.kiro/`, or a document in the
repository. Commit hashes are short hashes on `main`. The history has 46 commits from 2026-11-18 to 2026-12-03.

I went with spec-first because EVENTWEFT deals with a real incident, and I needed to be able to back up every number on the site with a source, a run, or a frozen record. With vibe coding, I would've had to keep reminding myself (and the AI) about rules like labeling every number or never tuning the model on the incident day. I didn't want those safeguards depending on how well I worded each prompt. By putting them into the requirements, steering files, and hooks, Kiro could follow them throughout development, and the tests would check them every time I saved. It also made it easier to handle changes properly. For example, when I realized rerunning new scenarios was outside the scope, I updated requirement 11.6 first and then changed the code to match.

## Setup

### The spec (`.kiro/specs/eventweft-v0-1/`)

- **`requirements.md`**: 14 requirement groups, 91 numbered acceptance criteria.
- **`design.md`**: 12 sections. They cover the generic engine with its five-phase event order (§5.2a), position
  versus availability (§5.2b), the four-part delay identity (§5.2c), calibration (§6), freezing (§7), the exact M, D, E,
  R formulas and cohorts (§8), the API and its label rules (§9), and the testing strategy (§11).
- **`tasks.md`**: 15 task groups with 45 subtasks, each tied to requirement numbers. All of them, and Checkpoint A,
  are done; 15.3 is this file.
- The spec was refined before any code: `98a096d`, merged in PR #1 as `98dcf3d`. Changes during the build went through
  the spec too. For example, `1b4e378` rewrote requirement 11.6 and task 14.5 to match what was built, and deferred new
  scenario launches.

### Steering (`.kiro/steering/`, seven files)

| File | Inclusion | What it enforces |
|---|---|---|
| `product.md` | always | the v0.1 scope and non-goals; every number carries one of six labels; misses shown as prominently as matches |
| `evidence-integrity.md` | always | every claim has a source and a classification; changes only through `set_classification` with an audit row; no causal language |
| `structure.md` | always | `engine/` never imports `domains/`; no replay values in code; `data/frozen/` never edited by hand; `.kiro/` never gitignored |
| `tech.md` | always | the stack; Hypothesis profiles only in `conftest.py`; marker-based test selection; strict mypy on `engine/` and `validation/`; UTC everywhere |
| `simulation-integrity.md` | fileMatch: `engine/`, `domains/`, `runs/`, `validation/`, `backend/tests/` | byte-identical outputs; the exact integer delay identity; the five-phase order; no inferred aircraft movement; rates called a throughput proxy, never capacity |
| `investigation-answers.md` | always | answer incident questions from the `eventweft` MCP tools, not files; cite claim ids and sources; keep every label; no causal language |
| `validation-protocol.md` | fileMatch: `data/config/`, `data/frozen/`, `validation/`, `calibrate.py` | M = S_outage − S_no_outage; D = A_jan11 − control mean; E and R; no Jan 10–12 data in calibration; freeze before looking; no number computed between BTS cause codes and model components |

### Hooks (`.kiro/hooks/eventweft-hooks.json`, five hooks)

| Hook | Trigger | Action | Tests selected |
|---|---|---|---|
| `engine-tests-on-save` | save under `backend/eventweft/(engine\|domains\|runs\|validation)/` | `HYPOTHESIS_PROFILE=fast pytest -m "(engine or adapter or runs or validation or synthetic) and not slow"` | 606 |
| `schema-tests-on-save` | save under `evidence/`, `ingest/`, or `data/seed/evidence.yaml` | `HYPOTHESIS_PROFILE=fast pytest -m "(evidence or ingest) and not slow"` | 186 |
| `frozen-config-check` | save of `data/config/aviation_2023_replay.yaml` | `pytest tests/unit/test_frozen_config.py` (fails if the config hash differs from the frozen record) | 1 file |
| `frozen-config-warning` | save of the same file | agent prompt: a frozen config takes no more edits; any change needs `data/frozen/OVERRIDE.md` and is reported as post-freeze | – |
| `evidence-conflicts-on-save` | save of `data/seed/evidence.yaml` | agent prompt: run the MCP tools `find_conflicts` and `get_ground_stop_candidates`, report new or changed conflicts | – |

`scripts/check_test_selection.py` runs each hook's `-m` filter with `--collect-only` and fails if one selects zero
tests. The `and not slow` clauses were added in `69a1e7f`, when the freeze tests became slow.

### Property tests (Hypothesis)

- **Profiles:** `fast` (25 examples, derandomized) and `full` (500 examples, not derandomized). They are registered only
  in `backend/tests/conftest.py`, selected by `HYPOTHESIS_PROFILE`, and an unknown name stops the run. The hooks use
  `fast`; checkpoints and the release check use `full`.
- **Markers:** every test carries an area marker from `backend/pytest.ini` (`engine`, `adapter`, `runs`, `validation`,
  `synthetic`, `evidence`, `ingest`, `config`), plus `slow` for multi-minute tests. Unmarked tests fail the run.
- **Counts:** 969 backend tests, 43 of them property tests under `tests/properties/` and 29 marked `slow`. The frontend
  has 138 Vitest tests in 7 files.

### Before the first Kiro task

- `0f5760f` and `dfffcb5` uploaded the initial scaffold, and then the Kiro spec, steering and hooks, through the GitHub
  web UI.
- `c2ece6c` added the task 1 scaffold; its tests were run and task 1 marked complete in `dae4687`.

## How the spec drove the work

1. **Scaffolding.** Backend and frontend skeletons, strict pytest config with area markers, the two Hypothesis
   profiles, `check_test_selection.py`, docker-compose (`c2ece6c`; dependency pins in `ed48986`; merged `0308cbd`;
   first run and marked complete in `dae4687`).
2. **Replay configuration schema.** Pydantic model of the replay YAML, canonical SHA-256 hashing, template/frozen
   state, and freeze preconditions that refuse any `TODO` (`dae4687`).
3. **Generic engine.** Integer-second dataclasses, one SimPy coordinator with the five-phase order, half-open shocks,
   chain status and availability basis, resource states, the four-part delay decomposition, deterministic event ids,
   and a test that `engine/` never imports `domains/` (`1e78b7e`).
4. **Synthetic scenarios.** Hand-computed scenarios, including the design's worked vector, and a non-aviation model
   run with `domains` blocked (`9b9092f`).
5. **Engine property tests.** Hypothesis properties for the delay identity, determinism and queue order (`2aea79e`,
   `f61f142`, `238f009`).
6. **Aviation adapter.** A hand-built 3-airport BTS fixture; flights, tails and airports mapped to engine concepts;
   rotation continuity rules with structured break reasons (`5796012`).
7. **Runs and reproducibility.** Immutable Scenario, RunRecord and ModelParameter storage; re-running from a stored
   record must give identical bytes (`f6219fe`; `d9c145c` pinned the T0 departure boundary and added task 13.3).
8. **Evidence layer.** Sources, claims, audits, timeline; the seed evidence with every ground-stop candidate's
   original wording (`10e1bbb`).
9. **BTS ingestion.** Per-day Parquet with a hashed manifest and a data-quality report, the PBI time-zone override, and
   excluded rows that break a tail's chain (`ff299bd`, `6df9745`).
10. **Calibration.** p95 active-hour departure throughput as the rate proxy, p90/p99/peak variants, carrier
    turnarounds, written into the config's `calibrated` block (`fdc37ca`).
11. **Freeze checkpoint.** Config frozen to `data/frozen/baseline_2023.json` with 10 runs for 6 variants, before any
    validation result was opened (`072a9ea`; artifact cleanup in `5957cf5`).
12. **Validation.** M, D, E, R per airport-hour, summary metrics, both position-unknown treatments, separate observed
    and modelled cause panels, and the committed results bundle `results/validation_2023/` with a SHA-256 manifest
    (`2e1211f`).
13. **API.** FastAPI serving committed data with labelled numbers, plus PostgreSQL triggers that reject UPDATE and
    DELETE (`056d7c9`; fixes in `e2a65e2` and `4301f6b`).
14. **Frontend.** App shell, label colours and Overview, together with Evidence & Timeline (`1b6d65b`, which also covers
    14.1 and 14.2). Dependency Network (`8e43727`, `edd252a`). Simulation & Validation with re-run-and-verify
    (`7a1e79d`). Chart and canvas fixes (`fcb8bb0`, `99f9f35`, `00d7b46`, `55b1b18`). Beyond the task list: the
    hash-verified `eventweft.runs.regenerate` and a Hugging Face Docker deployment (`923d1ac`), and the static
    snapshot mode for Vercel (`4fd0c3a`).
15. **Documentation and release check.** `docs/methodology.md`, the Model section of `docs/limitations.md`, and the
    `.gitattributes` fix (`b6a1575`); the fresh-clone release check and the ingest line-end fix (`a0f5ac2`).

> The decision I'm happiest with was freezing the configuration before I looked at the validation results. When the results came in, the p90 departure rates actually matched January 11 better than the p95 baseline, with errors of −10.6% versus −19.6%. It would've been tempting to switch to p90 because the numbers looked better. But that would mean choosing the parameter based on how well it explained the very incident I was trying to analyze. At that point, the 80% figure wouldn't really mean what it was supposed to mean anymore. So I stuck with p95 and showed the different variants side by side. It doesn't make the results look quite as impressive, but I think it's the more honest approach. Having the frozen hash also gives me proof that the configuration wasn't changed after seeing the results.

## Where the guardrails caught real problems

**Checkpoint A (tasks 1–7).** The engine was validated against the design's hand-computed vectors and the Hypothesis
properties, with no engine changes needed after those tests were added: the commits that added them (`9b9092f`,
`2aea79e`, `f61f142`) and the follow-up `d9c145c` change only tests and `tasks.md`. What they pin:
- `test_worked_vector_from_design_5_2a` and the same-instant rules: shock end and request at one instant, a zero-gap
  release competing at once, equal keys broken by id (`9b9092f`);
- a non-aviation model run with `domains` unimportable, plus a vocabulary scan with a planted-term self-check
  (`9b9092f`);
- the engine properties: byte-identical results under shuffled input, the delay parts tiling the delay interval, no
  rate resource above its rate in any 60-minute window, and grants to the lowest queue key (`2aea79e`, `f61f142`);
- the adapter's chain rules (`5796012`), and re-runs from stored records (`f6219fe`);
- the T0 boundary in `d9c145c`. A flight departing exactly at T0 is simulated, queued at T0 and held by the stop, with
  1,800 s of `pre_t0_backlog` and 1,800 s of `outage_hold`. A flight departing one second earlier is a fixed outcome.

Writing the engine itself (`1e78b7e`) corrected two spec rules: the grant key now starts with the resource id, and
`operational` allows a non-empty queue (requirement 6.10). Checkpoint A's conditions (tasks 1–7 under
`HYPOTHESIS_PROFILE=full`, and the engine hook's selection check) are confirmed by the 15.2 full-profile runs
(`a0f5ac2`).

**Percentile collapse in the first calibration rule.** Kiro caught a percentile-collapse bug in the first version of
the departure-rate rule during task 10, before it was committed. The corrected rule landed in `fdc37ca`:
- design §6 now counts only hours with at least one departure, and states "There is no peak floor on the percentile
  rates";
- `test_departure_rate_is_the_rounded_percentile_floored_with_no_peak_floor` and
  `test_the_peak_variant_is_never_below_a_percentile_rate` pin it;
- the property test `test_a_departure_rate_is_the_rounded_percentile_floored_and_never_above_the_peak_variant` covers
  random inputs.

**Run artifacts committed.** `072a9ea` (the freeze) committed 12 files under `data/frozen/runs/`, which can be
regenerated. The next commit, `5957cf5`, removed the same 12 and added `data/frozen/runs/` to `.gitignore`. It was
caught in review and removed in the very next commit. The fix kept the frozen record, which holds every result's
SHA-256, and later `923d1ac` added a command that rebuilds the runs and verifies them against those hashes.

**PostgreSQL tests hanging.** `056d7c9` added the PostgreSQL trigger tests. Without a reachable server they waited on
connection timeouts. `e2a65e2` probes the server once per session with `connect_timeout` = 2 s and skips the module when
it is unreachable. It also gave the API's own connections a 5 s timeout.

**M and D carrying the wrong labels.** Before `4301f6b`, `labels.py` labelled D `observed` and M `modelled`. The
product steering requires "attributed (model)" and "attributed (data)" for exactly these numbers. `4301f6b` moved M to
`attributed_model` and D to `attributed_data`, updated the label rules in design §9, and added `test_api_labels.py`.

**The hero chart's index-based time axis.** The first Simulation & Validation chart (`7a1e79d`) placed hours by their
position in the series. Hours with no rows (2023-01-11 00Z–03Z) therefore had no width, and the windows were drawn on a
different scale from the data. `fcb8bb0` moved everything onto one continuous UTC scale, with missing hours drawn as a
gap, never as zero. It added the tests "puts every hour, the windows and the ground stops on one continuous UTC axis"
and "has no two text labels in the chart overlapping". No test covered the axis before that commit.

**The network canvas clipping.** `7a1e79d` set `MIN_DISPLAY_WIDTH = { main: 800, zoom: 320 }` to keep airport codes at
least 11 px tall. Inside a narrower container the canvas then scrolled, and airports east of about 85°W were out of
view. `00d7b46` removed the minimum width and sizes the label font from the measured width instead. It added three
tests:
- no fixed or minimum pixel width anywhere;
- codes stay at least 11 CSS px from 1024 to 1920 px;
- every node and label lies inside the viewBox.

The last of these also found two captions that ran off the canvas, which the commit fixed.

**CRLF hash failures and the `.gitattributes` fix.** Several committed files are hashed byte for byte. Git for Windows'
`core.autocrlf` changes their line ends on checkout.
- `923d1ac`: `regenerate` accepts a JSON input whose line-end-normalized bytes match the frozen record, and prints a
  note, because the record hashed `data/normalized/manifest.json` as checked out on Windows.
- `b6a1575`: a root `.gitattributes` marks every hashed or byte-compared path `-text`: normalized and frozen JSON, the
  config and seed YAML, `results/**`, `docs/limitations.md`, the snapshot and the test fixtures. The regenerate test now
  expects a note for each file whose bytes actually differ, and the fixture recorder writes LF on every OS.
- `a0f5ac2`: ingestion now writes `manifest.json` with `newline="\n"`. The byte-for-byte re-ingest test had exposed the
  Windows text-mode write.

**The frozen-config hook on the header edit.** `b6a1575` replaced the config's stale "TEMPLATE, NOT FROZEN" header
with a frozen notice. Saving the file triggers `frozen-config-check` and `frozen-config-warning`. The change touched
comment lines only. `config_hash()` drops comments, so the hash stayed
`954b296d4aa3762a1755e380d4d450d119a17d122097063d1fe46c1783d3f26a` (commit message), `test_frozen_config.py` passed,
and no `OVERRIDE.md` was needed.

**Run 7 queued a shorter cut of a quote rejected in run 4.** P-0016 was a shorter cut of P-0001, and the Evidence Desk's first duplicate check compared quotes for equality, so it did not match. Desk commit `42d2d2c` added overlap matching: when one normalized quote contains the other and both are at least 25 characters, the proposal is refused as `already_proposed:<id> (<status>)`. `tests/test_already_proposed.py` in the Desk repo covers a shorter and a longer cut, an earlier proposal that was rejected, approved or exported, the same quote on another URL (not refused) and a short shared fragment (not refused). The duplicate flag and the refusal call one function, `excerpts_overlap`, so the two rules use the same test.

**Run 6 flagged P-0015 as a duplicate of C01 because both quotes sit in one paragraph.** The only rule that matched was a shared locator on the same source, and the two quotes differed. Desk commit `0ffd843` made a shared locator count only next to a match on the statement or the quote (`text_equal`, `excerpt_equal` or `excerpt_overlap`); by itself it is not a flag. The tests `test_a_shared_locator_alone_is_not_a_duplicate` and `test_end_quote_is_not_flagged_against_the_start_claim_for_sharing_a_paragraph` pin it.

**Run 8 queued six drafts from pages unchanged since run 6.** The five pages that were fetched had the same content hash in runs 4, 6, 7 and 8, and the scout drafted from them again (P-0017 to P-0022). Desk commit `70ef50e` compares each page's content hash with the one the last finished run read. `fetch_page` then answers `unchanged: true` with no text, and `submit_proposal` refuses anything for that page as `page_unchanged:<short hash>`. The "Re-read all pages" option turns the check off for one run and the run records it. `tests/test_unchanged_pages.py` covers a changed page, a page that failed last time, a page no finished run read, and a run that did not finish (not a baseline). Run 9 read the same five pages, marked all five unchanged and queued 0.

## Engineering challenges and how they were solved

- **Long full-profile runs.** The freeze and regenerate tests take minutes each. `69a1e7f` added the `slow` marker and
  the `and not slow` clause to the hook filters, so a save runs only the fast tests (606 and 186), and the full suite
  runs at checkpoints. The `full` suite in the 15.2 fresh clones took 900 s and 1,867 s, with the same tests.
- **Windows line endings.** Byte-for-byte hashes broke when Git for Windows converted line ends on checkout; before
  `b6a1575`, a fresh clone on Windows checked `data/normalized/data_quality.json` out with CRLF, and its manifest hash
  no longer matched. It was solved at the root in three commits (`923d1ac`, `b6a1575`, `a0f5ac2`): `.gitattributes`
  keeps every hashed file byte-exact, and the writers emit LF on every OS. The backtest now rebuilds hash-identical on
  Linux and on Windows.
- **PostgreSQL.** The immutability triggers were verified against a running PostgreSQL 16 server on a Linux clone:
  all 26 tests in `backend/tests/unit/test_pg_triggers.py` pass. The 24 that need a database are skipped unless
  `TEST_DATABASE_URL` is set; to reproduce, start PostgreSQL (for example with `docker compose up -d db`) and run
  `TEST_DATABASE_URL=postgresql+psycopg://<user>@<host>:<port>/<db> pytest tests/unit/test_pg_triggers.py`.

> If I were starting over, I'd add `.gitattributes` right from the beginning. Windows line endings caused my byte-for-byte hash checks to fail three different times before I finally fixed the issue at the root. I'd also have set up PostgreSQL locally from day one instead of verifying the immutability triggers at the end. One other thing I'd change is to break down the residuals by carrier in v0.1. I noticed the model over-predicting at several Delta-heavy airports, but I left that as a hypothesis instead of digging into it. Looking back, that would've been worth investigating before calling the first version complete.

## MCP: the investigation as Kiro tools

The spec is `.kiro/specs/eventweft-mcp/`: 11 requirements in EARS form, a design and a task list. The requirements were approved before any code. The server is `backend/eventweft/mcp/`, run with `python -m eventweft.mcp` over stdio, using the official `mcp` SDK 2.x (`MCPServer`, the class formerly named `FastMCP`), from the optional `[mcp]` group.

- **What it exposes.** 11 tools:
  - `list_claims`, `get_claim` and `get_timeline` for the evidence;
  - `find_conflicts` and `get_ground_stop_candidates` for the disputed times;
  - `get_validation_summary` and `compare_response_variants` for the model against the data;
  - `get_airport` and `get_tail` for one place or one aircraft;
  - `verify_frozen_run`, which re-runs a frozen run in memory and compares the bytes;
  - `explain_label`.

  Each tool calls the same functions as the API. The incident, claims, sources and timeline code moved out of the route handlers into `api/incident_service.py` so both could share it. After the move, the recorded frontend fixtures and all 8,222 static-snapshot files were regenerated byte-identical. Tests compare every tool with its endpoint and check that no result has a bare number.
- **Why read-only.** An agent should be able to ask anything without being able to change what the answers rest on. No tool creates scenarios, runs or validation records, or edits evidence, configuration or frozen files.
  - Every tool carries `readOnlyHint: true` and `destructiveHint: false`.
  - The server writes only to a temporary directory and deletes it at exit.
  - With `DATABASE_URL` set, it opens the database without creating tables (a SQLite file read-only).
  - A test stamps every file under `data/` and `results/` and the database file before and after calling every tool, including `verify_frozen_run`, and finds them unchanged.
- **Conflicts come from the data.** `find_conflicts` compares the ground-stop candidates in the replay config. It links a reading to the claims that cite the candidate's source and state the same time. It finds the end-time conflict, C02 (Nolen testimony, 14:07Z) against C04 (FAA statement, 13:50Z), with a 17-minute gap labelled `modelled`. A test moves one candidate's reading in a copy of the config and the conflict disappears.
- **What-if in two languages.** `compare_response_variants` is a Python port of `frontend/lib/whatif.ts`. Both are tested against one expected-values file, `frontend/test/fixtures/what-if-expected.json`. The two agree exactly: 135,579 and 41,369 modelled minutes for the earlier lift and the staggered release. One value is not one of the six labels: the baseline share M ÷ D. It keeps the interface's derived label `m_over_d`, now defined in `api/labels.py`, and comes with its M and D.
- **Steering.** `.kiro/steering/investigation-answers.md` (`inclusion: always`) tells the agent to answer incident questions from these tools rather than files, cite claim ids and sources, keep every number's label, and use no causal language.
- **Hook.** `evidence-conflicts-on-save` is an agent hook on `data/seed/evidence.yaml`. It asks the agent to run `find_conflicts` and `get_ground_stop_candidates` and report any new or changed conflict. The server is long-running and caches the evidence, so it reloads any committed file whose hash changed before each call. A test edits a seed and sees the change on the next call.

## Kiro Crew: the Evidence Desk

The Evidence Desk, https://github.com/sainithya-2001/eventweft-evidence-desk, is a separate repository: a Kiro Crew app that keeps this investigation's evidence current. Its own spec came first, in `.kiro/specs/evidence-desk/` (14 requirements in EARS form, a design and a task list), and its steering file holds the guardrails below.

- **Crew features it uses.**
  - The app manifest, `app.json`, declares the agent, the skill, the cron job, a Python backend with a UI page, and the permissions it needs (network, storage, cron).
  - The agent, `agents/evidence-scout.json`, lists its tools. It has no file-write or shell tool and no tool to approve, reject, edit or export.
  - The skill, `skills/evidence-scout/SKILL.md`, gives it the procedure and the guardrails at run time.
  - The cron job `evidence-scout-daily` (`0 6 * * *`) runs the scout every day. "Run scout now" starts a run on demand.
  - Its own MCP server, `backend/mcp_server.py`, has five tools: `start_run`, `list_watchlist`, `fetch_page`, `submit_proposal` and `finish_run`.
  - This repository's MCP server is a read-only tool source. The agent allows four of its 11 tools: `list_claims`, `get_claim`, `get_ground_stop_candidates` and `find_conflicts`.
- **How the two repos connect.**
  - The Desk reads `data/seed/evidence.yaml` and starts `python -m eventweft.mcp` through `backend/eventweft_mcp_launcher.py`, from one setting (`eventweft_path`).
  - The scout compares each draft with the existing claims and the ground-stop candidates through those tools, and queues it in the seed's claim format.
  - The Desk checks every export by loading the merged file through `eventweft.evidence.seed.read_seed`. That function forbids extra keys, so each exported claim names its proposal in a `# from proposal P-000N` comment.
  - A person approves each proposal. The export is `evidence.patch`, and a person applies it here with `git apply --check` and `git apply`. A test in the Desk repo checks that an export leaves this repository's files unchanged.
  - The frozen record and the config hash (`954b296d4aa3762a1755e380d4d450d119a17d122097063d1fe46c1783d3f26a`) do not change when an export is applied, because `data/seed/evidence.yaml` is not an input to either. With C13 to C16 applied, the hashes of both files are the same as before, and `python -m eventweft.runs.regenerate` still verified all 10 runs and 6 validation records.
  - Claims through the Desk: C13 from P-0004, C14 from P-0007, C15 from P-0009 and C16 from P-0019.
- **Guardrails, enforced by the Desk's backend and not by the prompt.**
  - A quote must appear verbatim in the fetched page text. A proposal needs a locator, uses no causal language, and is classified `reported` only.
  - A near duplicate is flagged and queued. A quote already proposed is refused as `already_proposed:<id> (<status>)`, including a longer or shorter cut of it. A quote already in `evidence.yaml` from the same source is refused as `already_in_evidence`. A page whose content hash equals the one the last finished run read is refused as `page_unchanged`.
  - Pages that return 401, 403, 429 or 451 are recorded as failed and are not fetched another way.
- **Per-run counters.** The Desk counts from its own run log, not from the scout, and stores them on the run row: pages read, pages unchanged, pages failed (with the HTTP status codes), proposals queued, refusals as already proposed, as already in evidence and as page unchanged, and proposals rejected by guardrails. The "Re-read all pages" option is recorded on the run too. `finish_run` returns a summary that quotes these numbers, and each accepted proposal is logged as `queued P-xxxx`. In run 9 the counters read: pages read 5, unchanged 5, failed 2 (HTTP 403 twice), queued 0.

## Numbers

| What | Value | Source |
|---|---|---|
| Backend tests | 969 (43 property tests, 29 `slow`) | `pytest --collect-only` |
| Tests selected by the on-save hooks (`fast` profile) | 606 (engine group), 186 (schema group) | `scripts/check_test_selection.py` |
| Full suite, fresh clone, `HYPOTHESIS_PROFILE=full` | 930 passed, 39 skipped | `a0f5ac2` |
| Frontend tests | 219 in 10 files | `npx vitest run` in `frontend/` |
| Evidence claims | 16 (C01 to C12 the original seed, C13 to C16 through the Evidence Desk), with 7 sources and 9 timeline events | `data/seed/evidence.yaml`, loaded with `eventweft.evidence.seed.read_seed` |
| Evidence Desk tests | 140 passed | `pytest tests` in the Desk repo, run with this repository's interpreter |
| Full-suite duration, fresh Windows clones | 900 s and 1,867 s | task 15.2 runs |
| PostgreSQL trigger tests | 26 passed against PostgreSQL 16 | Linux clone, `test_pg_triggers.py` with `TEST_DATABASE_URL` |
| `python -m eventweft.runs.regenerate` | about 2 minutes on a fresh Linux clone, about 6 minutes on Windows | `README.md` |
| Rebuild result | all 10 runs and 6 validation records hash-identical | `README.md`, `a0f5ac2` |
| Static snapshot | 8,221 gzip-compressed JSON files, 15.78 MB (15,784,781 bytes) with the manifest | sum of the file sizes under `frontend/public/snapshot/` (8,222 files including `manifest.json`), in decimal MB |
| Backtest, baseline | M 620,697 vs D 771,688 total excess departure delay minutes: 80% reproduced, percentage error −19.6% | `docs/methodology.md`, `results/validation_2023/baseline/window_totals.json` |
| Backtest, position-unknown excluded | percentage error −14.4% | same |
| Sensitivity variants (6) | percentage error −10.6% (`rate_p90`) to −37.1% (`ground_stop_S2`); every variant under-predicts | `docs/methodology.md` §7 |
| Frozen config hash | `954b296d4aa3762a1755e380d4d450d119a17d122097063d1fe46c1783d3f26a` | `data/frozen/baseline_2023.json` |
