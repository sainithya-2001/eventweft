---
inclusion: always
---

# Project structure

- `backend/eventweft/engine/`: generic simulation engine. Knows only activities, unit resources, rate resources, shocks, fixed outcomes. **Must never import from `domains/`.**
- `backend/eventweft/domains/aviation/`: the only place aviation concepts exist (flights, tails, airports, calibration).
- `backend/eventweft/ingest/`: BTS normalization and time-zone handling.
- `backend/eventweft/evidence/`: sources, claims, classification rules.
- `backend/eventweft/runs/`: scenarios, run records, freezing.
- `backend/eventweft/validation/`: M, D, E metrics and the observed delay-cause diagnostic.
- `backend/eventweft/api/`: FastAPI routes.
- `frontend/`: Next.js app.
- `data/config/aviation_2023_replay.yaml`: every replay parameter. Code must not contain replay parameter values.
- `data/frozen/`: frozen run records. Never edit by hand.
- `.kiro/`: specs, steering, hooks. Never add to `.gitignore`.
