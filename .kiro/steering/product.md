---
inclusion: always
---

# Product: EVENTWEFT

EVENTWEFT is an evidence-grounded incident investigation and consequence simulation platform. It turns fragmented sources about a real disruption into an inspectable dependency model, simulates how the disruption spreads, and validates the simulation against what actually happened.

## Current milestone: v0.1
One incident (FAA NOTAM outage, January 11, 2023), one dataset (BTS on-time records), one complete pipeline: evidence → network → simulation → validation → four views. The implementation spec is `.kiro/specs/eventweft-v0-1/`; the product spec it implements is `docs/product-spec.md`. If the two disagree, stop and ask the user.

## Users
Infrastructure risk analysts and incident researchers. Design for someone who will check every number.

## Non-negotiables
- Credibility is the product. Never make output look more certain than the evidence and model allow.
- Every number shown to a user carries a label: observed, modelled, attributed (model), attributed (data), not attributed, or residual (not reproduced).
- Misses and limitations are shown as prominently as successes.
- EVENTWEFT does not predict disasters, replace operators, or make decisions.

## Out of scope for v0.1
AI extraction, Butterfly Lab branching UI, Reverse Butterfly, the November 2026 investigation, maps, Monte Carlo runs, the electricity domain, report export, numerical late-aircraft attribution. Do not build these unless the task says so; do keep the schema ready for them.
