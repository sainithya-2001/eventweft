# EVENTWEFT

Evidence-grounded incident investigation and cascading consequence simulation.

**Status: v0.1 complete. The frozen model reproduces 80% of the observed excess departure delay after the January 11, 2023 FAA ground stop, and the backtest rebuilds hash-identical from a fresh clone. See Live demo and Reproduce the backtest below.**

The first incident is the January 11, 2023 FAA NOTAM outage and nationwide ground stop. The product description is in `docs/product-spec.md`; requirements, design, and tasks are in `.kiro/specs/eventweft-v0-1/`.

## Live demo

**URL:** https://eventweft.vercel.app

This is the static snapshot of the frozen v0.1 backtest. The live re-run needs the local API; see "Reproduce the backtest" below.

The demo is a static snapshot. `scripts/export_static_snapshot.py` writes every API response the frontend uses to `frontend/public/snapshot/`: 8,221 gzip-compressed JSON files, 15.78 MB with the manifest. `manifest.json` lists the SHA-256 of every stored file and the frozen config hash (`954b296d…`). With `EVENTWEFT_DATA_MODE=snapshot` the frontend reads those files and makes no API call. In the demo, the run records show each run's stored result hash and whether it matches the frozen record; a live re-run needs the local API (see "Reproduce the backtest", and Backend and Frontend below, or Docker). Deployment steps: `deploy/vercel/DEPLOY.md`.

## Reproduce the backtest

From `backend/`, with its virtual environment (see Backend):

```
python -m eventweft.runs.regenerate
```

This rebuilds `data/frozen/runs/` (10 runs) and `data/validation/` (6 validation records) from `data/frozen/baseline_2023.json`. It exits non-zero unless every run result matches the record's SHA-256 and every validation results file matches `results/validation_2023/manifest.json`. It never writes `data/config/` or the frozen record. Verified hash-identical on a fresh Linux clone (about 2 minutes) and on Windows (about 6 minutes).

## Layout

```
backend/        Python package (engine, domains/aviation, ingest, evidence, runs, validation, api) and tests
frontend/       Next.js + React + TypeScript app
data/           config/ (the frozen replay YAML), frozen/ (baseline_2023.json), normalized/, seed/; raw/, frozen/runs/ and validation/ are gitignored
results/        validation_2023/: the committed validation results bundle and its manifest
scripts/        check_test_selection.py, record_frontend_fixtures.py, export_static_snapshot.py
docs/           data.md, methodology.md, limitations.md, product-spec.md
deploy/         vercel/ (static snapshot, the primary deployment), huggingface/ (Docker Space)
.kiro/          specs, steering, hooks (never gitignored)
```

## Backend

Requires Python 3.12.

```
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Start the API:

```
uvicorn eventweft.api.app:app --reload
```
It serves every view from committed files: the evidence seed, `data/normalized/` with the adapter, `data/frozen/baseline_2023.json`, and `results/validation_2023/`. Every number in a response is `{"value", "label"}` (observed, modelled, attributed_model, attributed_data, not_attributed, residual). Two regenerable directories are optional. When `data/frozen/runs/` is missing, the tail-chain and resource-state views answer 404 with `run artifacts not present; regenerate with python -m eventweft.runs.regenerate`. When `data/validation/` is missing, the validation views serve the bundle and say how to regenerate the rest (`python -m eventweft.validation.run`). Runs and validation records made through the API go to `DATABASE_URL` (PostgreSQL in docker-compose, with triggers that reject UPDATE and DELETE; a local SQLite file otherwise) and `EVENTWEFT_RUNTIME_DIR`.

## Ask the investigation from Kiro (MCP)

`backend/eventweft/mcp/` is an MCP server that gives Kiro, or any MCP client, the investigation as 11 read-only tools: `list_claims`, `get_claim`, `find_conflicts`, `get_timeline`, `get_ground_stop_candidates`, `get_validation_summary`, `compare_response_variants`, `get_airport`, `get_tail`, `verify_frozen_run` and `explain_label`. It reads the committed files in-process through the same functions as the API, so its values equal the API's. It needs no running API server. Every number keeps its label, and every claim comes with its source, quote and locator. No tool creates runs or records or edits a file. The server writes only to a temporary directory, which it deletes when it exits.

1. Install the optional `[mcp]` group in the backend virtual environment:
   ```
   cd backend
   pip install -e ".[dev,mcp]"
   ```
2. Register the server in `.kiro/settings/mcp.json`. The command below is for Windows, run from the repository root:
   ```json
   {
     "mcpServers": {
       "eventweft": {
         "command": "backend\\.venv\\Scripts\\python.exe",
         "args": ["-m", "eventweft.mcp"],
         "env": {},
         "disabled": false,
         "autoApprove": ["list_claims", "get_claim", "find_conflicts", "get_timeline", "get_ground_stop_candidates",
                         "get_validation_summary", "compare_response_variants", "get_airport", "get_tail",
                         "verify_frozen_run", "explain_label"]
       }
     }
   }
   ```
   - **macOS or Linux:** set `"command"` to `"backend/.venv/bin/python"`.
   - **If Kiro does not start the server:** use the absolute path to that Python. Kiro's documentation does not say which directory a relative command is resolved from. The package is installed in editable mode, so the Python process itself can start in any directory.
   - **Check it by hand:** `backend/.venv/bin/python -m eventweft.mcp` (or the Windows path) waits for MCP messages on stdin. Stop it with Ctrl+C.
3. Save the file. Kiro reconnects and lists the tools under the `eventweft` server in the MCP panel.

Example questions for a Kiro chat:

- "Which sources disagree about when the ground stop ended, and what does each say?"
- "How much of the extra delay does the model reproduce, and where is it furthest off?"
- "What if the stop had been lifted 17 minutes earlier?"

The steering file `.kiro/steering/investigation-answers.md` tells the agent to answer such questions from these tools, cite claim ids and sources, keep every label and use no causal language. The hook `evidence-conflicts-on-save` asks the agent to run `find_conflicts` and `get_ground_stop_candidates` when `data/seed/evidence.yaml` is saved. The server reloads the saved file on the next call. Kiro runs file-save hooks for edits the agent makes, not for manual saves in the editor.

## Keeping the evidence current (Evidence Desk)

The [Evidence Desk](https://github.com/sainithya-2001/eventweft-evidence-desk) is a separate repository: a [Kiro Crew](https://kiro.dev/docs/crew/apps/) app that keeps this investigation's evidence current. It reads `data/seed/evidence.yaml` and never writes to this repository.

1. A daily scout (06:00 local time, or on demand) reads the Desk's watch list, which is seeded with the 7 sources in `evidence.yaml`. It uses this repository's MCP tools read-only (`list_claims`, `get_claim`, `get_ground_stop_candidates`, `find_conflicts`) to compare each draft with the existing claims and the ground-stop candidates, then queues it as a proposal in `evidence.yaml`'s claim format.
2. A person approves, edits or rejects each proposal. A rejection needs a reason.
3. Approved claims export as `evidence.patch`. You check it with `git apply --check` and apply it to `data/seed/evidence.yaml`.

The Desk's backend refuses these automatically, whatever the scout drafts:

- a quote that was already proposed, including a longer or shorter cut of it (one contains the other, 25 characters or more): `already_proposed:<id>`;
- a quote already in `evidence.yaml` from the same source: `already_in_evidence`;
- a page whose content hash equals the one the last finished run read: `page_unchanged`.

Applying an export does not change the frozen record or the config hash (`954b296d…`). The record holds the config hash, the BTS dataset hashes, the engine version and the run results, and `data/seed/evidence.yaml` is not an input to any of them. `evidence.yaml` now holds 16 claims. C01 to C12 are the original seed. C13, C14 and C15 came through the Desk from proposals P-0004, P-0007 and P-0009, and C16 from P-0019, as the `# from proposal` comments in the file record.

![The Evidence Desk's run list: run 9 read 5 pages, all unchanged, recorded 2 pages that returned HTTP 403 as failed, and queued 0 proposals](docs/images/evidence-desk-run.png)

![An Evidence Desk proposal card, P-0019, exported as C16: its quote, source and locator, the duplicate and source checks, the scout's assessment, the saved EVENTWEFT tool output, and the audit trail from page fetch to approval](docs/images/evidence-desk-proposal.png)

## Tests

```
cd backend
pytest                              # `fast` Hypothesis profile (default)
HYPOTHESIS_PROFILE=full pytest      # `full` profile, used at checkpoints and release
```

- Profiles `fast` (25 examples, derandomized) and `full` (500 examples) are registered in `backend/tests/conftest.py`. `HYPOTHESIS_PROFILE` is the only selector; an unknown name stops the run, and `--hypothesis-profile` is rejected.
- Run without `-q` at checkpoints: pytest hides the report header, which names the active profile, when `-q` is given.
- Every test needs an area marker (`engine`, `adapter`, `runs`, `validation`, `synthetic`, `evidence`, `ingest`, `config`). Select with `-m`, for example `pytest -m engine`. Unregistered markers and unmarked tests fail the run.
- `python scripts/check_test_selection.py` runs each hook's `-m` filter with `--collect-only` and fails if one selects zero tests.

## Frontend

```
cd frontend
npm ci
npm run dev        # http://localhost:3000; start the API on port 8000 first
npm test           # Vitest: the four views from recorded API responses, and the pages in API and snapshot mode
npm run lint
npm run typecheck
```
Pages fetch from the API on the server, using `EVENTWEFT_API_URL`, else `NEXT_PUBLIC_API_URL`, else `http://localhost:8000`. When the API reports a missing regenerable artifact (`artifacts_missing`), the page shows the regenerate command in place of that section. The test fixtures in `frontend/test/fixtures/api/` are recorded by `scripts/record_frontend_fixtures.py` (run from `backend/`), from an API serving committed files only and, for the simulated views, one with `data/frozen/runs/` present. Large responses are stored gzip-compressed. With `EVENTWEFT_DATA_MODE=snapshot` the pages read `frontend/public/snapshot/` instead of the API (see Live demo).

## Docker

```
cp .env.example .env     # then set POSTGRES_PASSWORD
docker compose up --build
```

Starts PostgreSQL, the API on port 8000, and the frontend on port 3000. The database is bound to localhost only.

## Data

BTS on-time performance files are not included, and `data/raw/` is never committed. Download the two monthly files (January and February 2023) and save them under `data/raw/` as described in [`docs/data.md`](docs/data.md), which also lists the nine days used and the file hashes.

## Known limits

See [`docs/limitations.md`](docs/limitations.md), which the Simulation & Validation view also shows, and Requirement 14 in `.kiro/specs/eventweft-v0-1/requirements.md`.

## License

MIT. See `LICENSE`.
