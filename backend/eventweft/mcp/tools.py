"""The MCP tools as plain functions (design section 5). Each takes the read-only context and returns a dict.

Nothing here imports the MCP SDK, so these functions are tested directly. `server.py` registers them. Every value comes
from the functions the FastAPI app uses (`api/*_service.py`), so a tool and its endpoint return the same values.

Expected failures raise `ToolInputError`, `LookupError` (which includes `ArtifactsMissing`) or `DataIntegrityError`;
the server returns them as `{"error": message}`.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from eventweft.api import incident_service, network_service, runs_service, validation_service
from eventweft.api.context import ApiContext, ArtifactsMissing
from eventweft.api.labels import DERIVED_LABEL_MEANINGS, LABEL_MEANINGS, LABELS, LabelMeaning, labels_used, num
from eventweft.evidence.models import CLASSIFICATIONS, SOURCE_TYPES
from eventweft.mcp.whatif import what_if

POSITIONS = validation_service.POSITION_VARIANTS
NO_VALIDATION = "no validation records: results/validation_2023/ is not present; regenerate with python -m eventweft.validation.export"
EXPLAIN = "Call explain_label(label) for which numbers carry a label and how to describe them."
CITE = "Cite a claim by its id and its source: publisher, title and locator, with the quote."
MEANINGS: dict[str, LabelMeaning] = {str(k): v for k, v in LABEL_MEANINGS.items()} | dict(DERIVED_LABEL_MEANINGS)


class ToolInputError(ValueError):
    """An argument is not one of the allowed values. The message lists them."""


def _choose(name: str, value: str, allowed: Sequence[str]) -> str:
    if value not in allowed:
        raise ToolInputError(f"unknown {name} {value!r}; valid values: {', '.join(allowed)}")
    return value


def with_labels(result: dict[str, Any]) -> dict[str, Any]:
    """Add the meaning of every label the result uses (requirement 2.6)."""
    used = labels_used(result)
    if used:
        result["labels"] = {label: MEANINGS[label].meaning for label in used} | {"explain": EXPLAIN}
    return result


def _incident_id(ctx: ApiContext) -> str:
    return ctx.config.incident_id


def _utc(text: str | None) -> datetime | None:
    """A claim's valid time or a reading as an aware UTC datetime. A date alone has no instant and gives None."""
    if not text or "T" not in text:
        return None
    parsed = datetime.fromisoformat(text)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


# --- evidence ---------------------------------------------------------------------------------------------------------

def list_claims(ctx: ApiContext, classification: str | None = None, source_type: str | None = None) -> dict[str, Any]:
    if classification is not None:
        _choose("classification", classification, CLASSIFICATIONS)
    if source_type is not None:
        _choose("source_type", source_type, SOURCE_TYPES)
    claims = incident_service.claims_json(ctx, _incident_id(ctx))
    if classification is not None:
        claims = [c for c in claims if c["classification"] == classification]
    if source_type is not None:
        claims = [c for c in claims if any(s["source_type"] == source_type for s in c["sources"])]
    return {
        "incident_id": _incident_id(ctx),
        "filters": {"classification": classification, "source_type": source_type},
        "claims": claims,
        "cite": CITE,
    }


def get_claim(ctx: ApiContext, claim_id: str) -> dict[str, Any]:
    claims = incident_service.claims_json(ctx, _incident_id(ctx))
    by_id = {c["id"]: c for c in claims}
    key = claim_id.strip()
    found = by_id.get(key) or next((c for c in claims if c["id"].lower() == key.lower()), None)
    if found is None:
        raise ToolInputError(f"unknown claim {claim_id!r}; valid claim ids: {', '.join(by_id)}")
    events = [e["id"] for e in incident_service.timeline_json(ctx, _incident_id(ctx)) if e["claim_id"] == found["id"]]
    return {"incident_id": _incident_id(ctx), "claim": found, "timeline_event_ids": events, "cite": CITE}


def get_timeline(ctx: ApiContext) -> dict[str, Any]:
    return {
        "incident_id": _incident_id(ctx),
        "order": "chronological UTC, ties broken by event id",
        "events": incident_service.timeline_json(ctx, _incident_id(ctx)),
        "note": "A time marked (statement) is when a statement was published, which is not necessarily when the event happened.",
    }


def get_ground_stop_candidates(ctx: ApiContext) -> dict[str, Any]:
    summary = incident_service.incident_summary(ctx)
    return {
        "incident_id": summary["id"],
        "config_state": summary["config_state"],
        "summary_window_utc": summary["summary_window_utc"],
        "ground_stop": summary["ground_stop"],
        "note": "Minute values are model readings of each source's wording, not source facts. The selected start and end are an assumed reading, with the rationale given.",
    }


def find_conflicts(ctx: ApiContext) -> dict[str, Any]:
    """Ground-stop boundaries whose candidate readings differ (design section 5.1). Derived from the replay config and
    the evidence alone: no claim, source or time is named in code."""
    summary = incident_service.incident_summary(ctx)
    claims = incident_service.claims_json(ctx, summary["id"])
    sources = {s["id"]: s for s in incident_service.sources_json(ctx)}
    selected = summary["ground_stop"]["selected"]
    conflicts: list[dict[str, Any]] = []
    agreeing: list[dict[str, Any]] = []
    for boundary in ("start", "end"):
        readings: list[dict[str, Any]] = []
        for candidate in summary["ground_stop"]["candidates"]:
            reading = candidate[boundary]
            if reading is None:
                continue
            at = _utc(reading["model_reading_utc"])
            source = sources.get(candidate["source_id"], {})
            readings.append({
                "candidate_label": candidate["label"],
                "source": {k: source.get(k) for k in ("id", "title", "publisher", "source_type", "url")},
                "wording": reading["wording"], "precision": reading["precision"], "note": reading["note"],
                "model_reading_utc": reading["model_reading_utc"],
                "claims": [
                    c for c in claims
                    if at is not None and _utc(c["valid_time"]) == at and any(s["source_id"] == candidate["source_id"] for s in c["sources"])
                ],
            })  # fmt: skip
        if not readings:
            continue
        times = sorted({t for t in (_utc(r["model_reading_utc"]) for r in readings) if t is not None})
        chosen = selected[f"{boundary}_utc"]
        pick = {
            "model_reading_utc": chosen, "classification": selected["classification"], "rationale": selected["rationale"],
            "matches_candidates": [r["candidate_label"] for r in readings if chosen is not None and _utc(r["model_reading_utc"]) == _utc(chosen)],
        }  # fmt: skip
        if len(times) <= 1:
            agreeing.append({"boundary": boundary, "readings": readings, "selected": pick})
            continue
        gap_s = (times[-1] - times[0]).total_seconds()
        gap = int(gap_s // 60) if gap_s % 60 == 0 else gap_s / 60
        conflicts.append({
            "boundary": boundary, "readings": readings,
            "gap": num(gap, "modelled", "minutes", note="latest reading minus earliest; both readings are run as model inputs"),
            "selected": pick,
        })  # fmt: skip
    return with_labels({
        "incident_id": summary["id"],
        "rule": "A conflict is a ground-stop boundary (start or end) where the candidates in the replay config give different "
                "readings. A reading's claims cite the candidate's source and have a valid time equal to the reading.",
        "conflicts": conflicts,
        "agreeing": agreeing,
        "cite": CITE,
    })  # fmt: skip


# --- validation -------------------------------------------------------------------------------------------------------

SUMMARY_KEYS = ("record_id", "variant", "description", "origin", "detail", "results_sha256", "ground_stop", "rate_table",
                "t0_utc", "summary_window_utc", "metric_names", "not_recovered_text", "thresholds", "control_days",
                "position_unknown_flights", "limitations")  # fmt: skip
POSITION_KEYS = ("network_window_totals", "peak_hour_utc", "recovery_hour_utc", "reporting_airports", "airport_residuals")


def _index(ctx: ApiContext) -> list[dict[str, Any]]:
    index = validation_service.record_index(ctx)
    if not index:
        raise ArtifactsMissing(NO_VALIDATION)
    return index


def validation_variants(ctx: ApiContext) -> list[str]:
    return list(dict.fromkeys(i["variant"] for i in _index(ctx)))


def get_validation_summary(ctx: ApiContext, variant: str = "baseline", position_unknown: str = "included") -> dict[str, Any]:
    index = _index(ctx)
    _choose("variant", variant, list(dict.fromkeys(i["variant"] for i in index)))
    _choose("position_unknown", position_unknown, POSITIONS)
    item = next(i for i in index if i["variant"] == variant)
    detail = validation_service.record_json(ctx, item, panels=False)
    position = detail["positions"][position_unknown]
    out: dict[str, Any] = {k: detail[k] for k in SUMMARY_KEYS}
    out["position_unknown"] = position_unknown
    out.update({k: position[k] for k in POSITION_KEYS})
    out["omitted"] = {
        "fields": ["hourly_network", "airports_over_window"],
        "url": f"/validation/{item['record_id']}?panels=false",
        "note": "every hour and every airport over the window are served by the API",
    }
    return with_labels(out)


def compare_response_variants(ctx: ApiContext) -> dict[str, Any]:
    index = _index(ctx)
    records = [validation_service.summary_item(ctx, i) for i in index]
    result = what_if(records, incident_service.incident_summary(ctx))
    if result is None:
        raise ArtifactsMissing("no baseline validation record with ground-stop windows")
    baseline = next(r for r in records if r["variant"] == "baseline")
    by_variant = {r["variant"]: r for r in records}
    metric = "total_excess_departure_delay_minutes"
    cards = []
    for c in result.cards:
        r = by_variant[c.variant]
        cards.append({
            "variant": c.variant, "record_id": r["record_id"], "kind": c.kind, "title": c.title, "description": r["description"],
            "time_utc": c.time, "time_note": c.time_note,
            "shift": {"text_before": c.body_before, "minutes": c.minutes, "text_after": c.body_after},
            "ground_stop": r["ground_stop"],
            "M": c.M, "difference_from_baseline": c.difference, "difference_share_of_baseline_M": c.difference_share,
            "direction": None if c.difference["value"] is None else ("less modelled excess delay than the baseline" if c.difference["value"] >= 0 else "more modelled excess delay than the baseline"),
            "per_minute_of_earlier_release": c.per_minute,
        })  # fmt: skip
    h = baseline["positions"]["included"]["headline"][metric]
    return with_labels({
        "rule": "A response variant has the baseline's rate table and different ground-stop windows. Rate variants change "
                "calibration, not the response, and are left out. Records are in the fixed order of GET /validation.",
        "metric": "total excess departure delay minutes, position-unknown flights included",
        "baseline": {"record_id": baseline["record_id"], "M": h["M"], "D": h["D"], "ground_stop": baseline["ground_stop"]},
        "cards": cards,
        "baseline_share_reproduced": result.share | {"of": {"M": h["M"], "D": h["D"]}},
        "caveat": "Modelled values. Differences are estimates of direction and scale from the same model, not observed outcomes.",
    })  # fmt: skip


# --- network ----------------------------------------------------------------------------------------------------------

def get_airport(ctx: ApiContext, iata: str) -> dict[str, Any]:
    code = iata.strip().upper()
    node = next((n for n in network_service.network_json(ctx)["nodes"] if n["iata"] == code), None)
    if node is None:
        raise ToolInputError(f"unknown airport {iata!r}: not in the incident-day flights; use a 3-letter IATA code such as ATL")
    airport = network_service.airport_json(ctx, code, None)
    validation: dict[str, Any] | None = None
    note = None
    index = validation_service.record_index(ctx)
    item = next((i for i in index if i["variant"] == "baseline"), None)
    if item is None:
        note = NO_VALIDATION
    else:
        results, _detail = validation_service.load_results(ctx, item)
        block = results["position_variants"]["included"]
        found = next((a for a in block["airports_over_window"] if a["airport"] == code), None)
        if found is None:
            note = f"{code} is not in the baseline validation record"
        else:
            validation = {
                "record_id": item["record_id"], "variant": "baseline", "position_unknown": "included",
                "summary_window_utc": results["summary_window_utc"], **validation_service.labelled_metrics(found),
            }  # fmt: skip
    counts = dict(airport["counts"])
    counts["cancelled_departures"] = node["cancelled_departures"]
    counts["diverted_departures"] = node["diverted_departures"]
    return with_labels({
        "incident_id": airport["incident_id"], "airport": code, "counts": counts,
        "location": node["location"],
        "departure_capacity_dependency": node["departure_capacity_dependency"],
        "validation": validation, "validation_note": note,
        "flights_url": f"/incidents/{airport['incident_id']}/network/airport/{code}",
        "note": "The departure rate is a throughput proxy from the calibration days, not airport capacity.",
    })  # fmt: skip


def get_tail(ctx: ApiContext, tail: str) -> dict[str, Any]:
    code = tail.strip().upper()
    try:
        return with_labels(network_service.tail_json(ctx, code, None, None))
    except ArtifactsMissing:
        raise
    except LookupError as error:
        raise ToolInputError(f"unknown tail {tail!r}: no incident-day flight has this tail number (for example N216NN)") from error


# --- runs and labels --------------------------------------------------------------------------------------------------

def frozen_run_ids(ctx: ApiContext) -> list[str]:
    record = ctx.frozen_record()
    if record is None:
        return []
    return [e[side]["run_id"] for e in record["runs"] for side in ("outage", "no_outage")]


def verify_frozen_run(ctx: ApiContext, run_id: str) -> dict[str, Any]:
    ids = frozen_run_ids(ctx)
    if not ids:
        raise ArtifactsMissing("data/frozen/baseline_2023.json is not present")
    _choose("run_id", run_id.strip(), ids)
    return runs_service.verify_run(ctx, run_id.strip())


def explain_label(label: str) -> dict[str, Any]:
    key = label.strip()
    if key not in MEANINGS:
        raise ToolInputError(f"unknown label {label!r}; the six labels are {', '.join(LABELS)} (and the derived ratio m_over_d)")
    m = MEANINGS[key]
    return {"label": key, "derived": key not in LABEL_MEANINGS, "meaning": m.meaning, "carried_by": m.carried_by, "say": m.say, "avoid": m.avoid}


__all__ = [
    "ToolInputError", "compare_response_variants", "explain_label", "find_conflicts", "frozen_run_ids",
    "get_airport", "get_claim", "get_ground_stop_candidates", "get_tail", "get_timeline", "get_validation_summary",
    "list_claims", "validation_variants", "verify_frozen_run",
]  # fmt: skip
