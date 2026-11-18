---
inclusion: always
---

# Tech stack

- Backend: Python 3.12, FastAPI, SimPy, NetworkX, pandas + pyarrow (Parquet), SQLAlchemy, pydantic v2.
- Database: PostgreSQL via docker-compose; SQLite is allowed in tests only.
- Time zones: `airportsdata` for airport → IANA zone; `zoneinfo` for conversion.
- Frontend: Next.js (App Router), React, TypeScript (strict), React Flow.
- Tests: pytest and Hypothesis. Run with `cd backend && pytest -q`.
- Hypothesis profiles: `fast` (few examples, used by on-save hooks) and `full` (checkpoints and release). Select with `HYPOTHESIS_PROFILE=full`.

## Conventions
- Type hints everywhere; `mypy --strict` on `engine/` and `validation/`.
- All timestamps are timezone-aware UTC in storage and computation. Convert to local time only for display.
- Dataclasses or pydantic models for data passed between layers. No bare dicts across module boundaries.
- No new dependency without a one-line justification in the PR or task notes.
