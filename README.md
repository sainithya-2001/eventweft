# EVENTWEFT

Evidence-grounded incident investigation and cascading consequence simulation.

**Status: v0.1 in progress. Only the project scaffold exists.** The engine, data ingestion, evidence layer, validation, API routes, and interface views are built in the later tasks of `.kiro/specs/eventweft-v0-1/tasks.md`. Nothing here yet replays the incident.

The first incident is the January 11, 2023 FAA NOTAM outage and nationwide ground stop. The product description is in `docs/product-spec.md`; requirements, design, and tasks are in `.kiro/specs/eventweft-v0-1/`.

## Layout

```
backend/        Python package (engine, domains/aviation, ingest, evidence, runs, validation, api) and tests
frontend/       Next.js + React + TypeScript app
data/           config/ (replay YAML template), normalized/, seed/; raw/ is gitignored
results/        run outputs and run records
scripts/        check_test_selection.py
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

## Tests

```
cd backend
pytest                              # `fast` Hypothesis profile (default)
HYPOTHESIS_PROFILE=full pytest      # `full` profile, used at checkpoints and release
```

- Profiles `fast` (25 examples, derandomized) and `full` (500 examples) are registered in `backend/tests/conftest.py`. `HYPOTHESIS_PROFILE` is the only selector; an unknown name stops the run, and `--hypothesis-profile` is rejected.
- Run without `-q` at checkpoints: pytest hides the report header, which names the active profile, when `-q` is given.
- Every test needs an area marker (`engine`, `adapter`, `runs`, `validation`, `synthetic`, `evidence`, `ingest`, `config`). Select with `-m`, for example `pytest -m engine`. Unregistered markers and unmarked tests fail the run.
- `python scripts/check_test_selection.py` runs each hook's `-m` filter with `--collect-only` and fails if one selects zero tests. It is expected to fail until each area has tests (engine tests arrive in Task 3, evidence and ingest tests in Tasks 8 and 9).

## Frontend

```
cd frontend
npm ci
npm run dev        # http://localhost:3000; start the API on port 8000 first
npm test           # Vitest: the label component and the Overview from recorded API responses
npm run lint
npm run typecheck
```
Pages fetch from the API on the server, using `EVENTWEFT_API_URL`, else `NEXT_PUBLIC_API_URL`, else `http://localhost:8000`. When the API reports a missing regenerable artifact (`artifacts_missing`), the page shows the regenerate command in place of that section. The test fixtures in `frontend/test/fixtures/api/` are recorded by `scripts/record_frontend_fixtures.py` (run from `backend/`), from an API serving committed files only and, for the simulated views, one with `data/frozen/runs/` present. Large responses are stored gzip-compressed.

## Docker

```
cp .env.example .env     # then set POSTGRES_PASSWORD
docker compose up --build
```

Starts PostgreSQL, the API on port 8000, and the frontend on port 3000. The database is bound to localhost only.

## Data

BTS on-time performance files are not included, and `data/raw/` is never committed. Download the two monthly files (January and February 2023) and save them under `data/raw/` as described in [`docs/data.md`](docs/data.md), which also lists the nine days used and the file hashes.

## Known limits

See Requirement 14 in `.kiro/specs/eventweft-v0-1/requirements.md`. `docs/limitations.md` is written in Task 15.

## License

MIT. See `LICENSE`.
