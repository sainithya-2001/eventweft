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

Start the API skeleton (only `GET /health` exists so far):

```
uvicorn eventweft.api.app:app --reload
```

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
npm install
npm run dev
```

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
