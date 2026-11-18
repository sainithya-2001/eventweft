---
inclusion: fileMatch
fileMatchPattern: ["backend/eventweft/engine/**", "backend/eventweft/domains/**", "backend/eventweft/runs/**", "backend/eventweft/validation/**", "backend/tests/**"]
---

# Simulation integrity

- The engine owns every number. An LLM never generates, estimates, or edits simulation inputs or outputs.
- Identical inputs and configuration must give byte-identical outputs. Use explicit sort keys; never rely on dict, set, or hash ordering.
- Every simulated delay decomposes into `rotation_wait + outage_hold + capacity_queue`, and the components must sum exactly to the total.
- No negative delays or components.
- Cancelled and diverted flights are fixed inputs, removed from both runs. A removed flight never appears in a simulated rotation chain.
- Scenarios and run records are immutable. A child scenario never mutates its parent.
- Every run writes a run record: scenario id, config hash, dataset hashes, engine version, git commit, seed (null when deterministic), timestamp, limitations.
- No aviation-specific logic in `engine/`. If a rule needs a domain word, it belongs in `domains/aviation/`.
- Never invent missing initial conditions. A missing tail number, an unknown aircraft position (for example after a removed flight), or an unknown operational state must be flagged, excluded, or handled by an assumption named in the config. Never fill the gap silently.
- An aircraft never moves between airports except by a simulated or observed flight. After a removed flight, the next flight is `position_unknown`, not "available at the destination".
- Same-instant events follow the fixed order in design §5.2a. Do not rely on SimPy's default insertion order.
- Calibrated departure rates are a throughput proxy. Never call them capacity in code, comments, API fields, or UI text.
- When you change engine behaviour, bump `ENGINE_VERSION` and say why in the task notes.
