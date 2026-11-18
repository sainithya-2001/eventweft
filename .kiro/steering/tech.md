---
inclusion: always
---

# Tech stack

- Backend: Python 3.12, FastAPI, SimPy, NetworkX, pandas + pyarrow (Parquet), SQLAlchemy, pydantic v2.
- Database: PostgreSQL via docker-compose; SQLite is allowed in tests only.
- Time zones: `airportsdata` for airport → IANA zone; `zoneinfo` for conversion.
- Frontend: Next.js (App Router), React, TypeScript (strict), React Flow.
- Tests: pytest and Hypothesis. Run with `cd backend && pytest -q`.
- Hypothesis profiles `fast` and `full` are registered only in `backend/tests/conftest.py` (design §11.1). Select with `HYPOTHESIS_PROFILE` (default `fast`; an unknown name is an error). Checkpoints and release run with `HYPOTHESIS_PROFILE=full`. Never set `max_examples` or `derandomize` in an individual test.
- Select tests with pytest markers (`-m`), not `-k`. Every test module declares an area marker from `backend/pytest.ini`. `scripts/check_test_selection.py` must show that every hook filter selects at least one test.

## Conventions
- Type hints everywhere; `mypy --strict` on `engine/` and `validation/`.
- All timestamps are timezone-aware UTC in storage and computation. Convert to local time only for display.
- Dataclasses or pydantic models for data passed between layers. No bare dicts across module boundaries.
- No new dependency without a one-line justification in the PR or task notes.
