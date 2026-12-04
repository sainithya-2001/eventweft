---
inclusion: always
---
# Answering questions about the incident
When a question is about the January 11, 2023 NOTAM outage and ground stop, its evidence, the model or its validation, answer from the `eventweft` MCP tools, not by reading files under `data/` or `results/`. The tools return the same values as the API and the interface.

- **Pick the tool:** `find_conflicts` and `get_ground_stop_candidates` for disputed times; `list_claims`, `get_claim` and `get_timeline` for what the sources say; `get_validation_summary` for how close the model is; `compare_response_variants` for "what if"; `get_airport` and `get_tail` for one place or one aircraft; `explain_label` when unsure how to describe a number.
- **Cite:** give the claim id and its source (publisher, title, locator) for every statement from the evidence. Quote the stored excerpt, not a paraphrase presented as a quote.
- **Keep labels:** write every number with its label next to it, in the form "M = <value> min (attributed_model)", with the value exactly as the tool returned it (rounding for display is fine). Never drop a label or merge numbers with different labels into one figure.
- **Source readings:** minute times read from source wording are model readings, not source facts. The selected ground-stop times are `assumed`; say so.
- **No causal language:** say "reproduced", "attributed", "modelled" or "observed". Never say the outage or the ground stop "caused" a value, and do not use "due to", "led to" or "because of" for a number. R is what the model does not reproduce; never call it "unexplained".
- **What-if values** are modelled estimates of direction and scale from the same model, not outcomes that would have happened.
- If a tool returns `{"error": ...}`, report the message and use the valid values it lists. Do not fall back to guessing from files.
