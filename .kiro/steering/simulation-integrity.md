---
inclusion: fileMatch
fileMatchPattern: ["backend/eventweft/engine/**", "backend/eventweft/domains/**", "backend/eventweft/runs/**", "backend/eventweft/validation/**", "backend/tests/**"]
---

# Simulation integrity

- The engine owns every number. An LLM never generates, estimates, or edits simulation inputs or outputs.
- Identical inputs and configuration must give byte-identical outputs. Use explicit sort keys; never rely on dict, set, or hash ordering.
- Every simulated flight's delay obeys `pre_t0_backlog + rotation_wait + outage_hold + capacity_queue = total` over mutually exclusive consecutive intervals (design §5.2c), exactly, in integer seconds, never negative. `pre_t0_backlog` is a non-disruption diagnostic, equal in both runs under identical initial conditions; it stays in total delay and never enters `capacity_queue` or disruption attribution. The three post-T0 components sum exactly to `total − pre_t0_backlog`.
- Engine times are integer seconds. Shock windows are half-open `[start, end)`. Never use floats for times.
- Cancelled and diverted flights are fixed inputs, removed from both runs. A removed flight never appears in a simulated rotation chain.
- Scenarios and run records are immutable. A child scenario never mutates its parent.
- Every run writes a run record: scenario id, config hash, dataset hashes, engine version, git commit, seed (null when deterministic), timestamp, limitations.
- No aviation-specific logic in `engine/`. If a rule needs a domain word, it belongs in `domains/aviation/`.
- Never invent missing initial conditions. A missing tail number, an unknown aircraft position (for example after a removed flight), or an unknown operational state must be flagged, excluded, or handled by an assumption named in the config. Never fill the gap silently.
- Position status and availability basis are separate fields (design §5.2b). An assumed availability never changes a position status. An `unknown` position is never labelled confirmed, observed, or located at an airport; `confirmed` is reserved for evidence claims.
- A rotation link is valid only if the predecessor operates in the run and its destination equals the successor's origin. Otherwise break the chain, record a structured reason (`removed_flight`, `schedule_overlap`, `origin_mismatch`), and never infer movement between the airports.
- An aircraft never moves between airports except by a simulated or observed flight. After a removed flight, the next flight is `position_unknown`, not "available at the destination".
- Same-instant events follow the five-phase coordinator in design §5.2a (`shock_end`, `shock_start`, `release`, `request`, `grant`). Do not use `Resource` or `PriorityResource`, SimPy tie-breaking, or process creation order to decide ordering. Event ids `(kind, entity_id, ordinal)` are unique and deterministic within a run, including repeated events for one entity. Events are ordered by `(time, phase, phase_key, kind, entity_id, ordinal)` (design §5.2a). Shuffling model inputs must not change results or `event_trace`.
- Calibrated departure rates are a throughput proxy. Never call them capacity in code, comments, API fields, or UI text.
- When you change engine behaviour, bump `ENGINE_VERSION` and say why in the task notes.
