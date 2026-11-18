---
inclusion: always
---

# Evidence integrity

- Every accepted claim has at least one source and a classification: `confirmed`, `reported`, `inferred`, `assumed`, or `hypothetical`.
- Classification changes only through `evidence/service.py::set_classification`, which writes an audit row. Never assign `Claim.classification` anywhere else.
- An `inferred` relationship never silently becomes `confirmed`. Upgrading needs an extra source or a reviewer rationale.
- Anything produced by a scenario or simulation is `hypothetical` or `modelled`, never `confirmed`.
- Store only short excerpts from sources, with a locator. Never store full articles.
- When sources disagree, keep every candidate value with its source, and mark the value the model uses as `assumed` with a rationale.
- Do not use correlation language as causation. Use "attributed by method X", not "caused by", unless a confirmed claim says so.
