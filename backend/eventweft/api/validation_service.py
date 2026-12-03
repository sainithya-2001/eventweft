"""Validation results for the API: read from the committed bundle, from full results when present, and from live records.

Every variant is returned, in a fixed order (the baseline first, then by name). Nothing here ranks variants, picks a best
one, or hides a miss: each value is shown beside its D, M, E and R, and the airports with the largest residuals are listed
next to the airports with the smallest.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select

from eventweft.api.context import REGENERATE_VALIDATION, ApiContext, ArtifactsMissing
from eventweft.api.labels import CAUSE_LABELS, MODELLED_COMPONENTS, Label, num
from eventweft.runs.records import ValidationRecord
from eventweft.validation.cohorts import COHORT_NAMES
from eventweft.validation.export import NORM, RAW, VALUE_COLUMNS
from eventweft.validation.summary import NOT_RECOVERED, recovery_text

POSITION_VARIANTS = ("included", "excluded")
RAW_UNIT = "minutes"
NORM_UNIT = "minutes per scheduled departure"
VALUE_LABELS: Mapping[str, Label] = {
    "observed": "observed", "control_mean": "observed", "control_min": "observed", "control_max": "observed",
    "D": "attributed_data", "M": "attributed_model", "E": "residual", "R": "residual", "percentage_error": "residual",
    "modelled_baseline": "modelled", "modelled_outage": "modelled",
}  # fmt: skip
SMALL_LIST = 5


# --- bundle files back into the shape of a results document -------------------------------------------------

def _float(cell: str) -> float | None:
    return None if cell == "" else float(cell)


def _metric_groups(row: Mapping[str, str]) -> dict[str, dict[str, float | None]]:
    return {
        RAW: {name: _float(row[f"raw_min_{name}"]) for name in VALUE_COLUMNS},
        NORM: {name: _float(row[f"per_departure_min_{name}"]) for name in VALUE_COLUMNS},
    }


def _rows(content: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(content.decode("utf-8"), newline="")))


def _row_metrics(row: Mapping[str, str]) -> dict[str, Any]:
    return {
        "counts": {"names": list(COHORT_NAMES), "incident": [int(row[f"incident_{n}"]) for n in COHORT_NAMES]},
        **_metric_groups(row),
    }


def bundle_results(ctx: ApiContext, variant: str) -> dict[str, Any]:
    """The bundle's files for one variant, arranged like the `position_variants` part of a results document."""
    totals = ctx.bundle_json(variant, "window_totals.json")
    hourly = _rows(ctx.bundle_file(variant, "hourly_network.csv"))
    airports = _rows(ctx.bundle_file(variant, "airports_window.csv"))
    blocks: dict[str, Any] = {}
    for pv in POSITION_VARIANTS:
        t = totals[f"position_unknown_{pv}"]
        blocks[pv] = {
            "network": {
                "summary": {
                    "totals": t["network_window_totals"],
                    "peak_hour_utc": t["peak_hour_utc"],
                    "recovery_hour_utc": t["recovery_hour_utc"],
                },
                "hours": [
                    {"hour_utc": r["hour_utc"], "in_window": r["in_window"] == "true", **_row_metrics(r)}
                    for r in hourly if r["position_unknown"] == pv
                ],
            },
            "reporting_airports": t["reporting_airports"],
            "airports_over_window": [
                {"airport": r["airport"], **_row_metrics(r),
                 "removed_incident": int(r["removed_by_position_variant"])}  # fmt: skip
                for r in airports if r["position_unknown"] == pv
            ],
        }
    return {
        "variant": totals["variant"], "description": totals["description"], "rate_table": totals["rate_table"],
        "ground_stop": totals["ground_stop"], "t0_utc": totals["t0_utc"], "summary_window_utc": totals["summary_window_utc"],
        "thresholds": totals["thresholds"], "control_days": totals["control_days"], "position_variants": blocks,
    }  # fmt: skip


# --- labelled formatting ------------------------------------------------------------------------------------------------

def _counts(names: list[str], values: list[int]) -> dict[str, Any]:
    return {n: num(v, "observed", "flights") for n, v in zip(names, values, strict=True)}


def labelled_metrics(m: Mapping[str, Any]) -> dict[str, Any]:
    counts = m["counts"]
    names = counts.get("names", list(COHORT_NAMES))
    out: dict[str, Any] = {"counts": {"incident": _counts(names, counts["incident"])}}
    if "controls" in counts:
        out["counts"]["controls"] = {day: _counts(names, v) for day, v in counts["controls"].items()}
        removed = counts["removed_by_position_variant"]
        out["counts"]["removed_by_position_variant"] = {
            "incident": num(removed["incident"], "observed", "flights"),
            "controls": {d: num(v, "observed", "flights") for d, v in removed["controls"].items()},
        }
    for key, unit, name in ((RAW, RAW_UNIT, "total_excess_departure_delay_minutes"),
                            (NORM, NORM_UNIT, "excess_departure_delay_minutes_per_scheduled_departure")):  # fmt: skip
        group = m[key]
        item: dict[str, Any] = {}
        for field, value in group.items():
            if field == "control_values":
                item[field] = {d: num(v, "observed", unit) for d, v in value.items()}
            elif field == "percentage_error":
                item[field] = num(value, "residual", "fraction (E / D)")
            else:
                item[field] = num(value, VALUE_LABELS[field], unit)
        out[name] = item
    return out


def _signed(m: Mapping[str, Any], group: str, field: str) -> float:
    value = m[group][field]
    return 0.0 if value is None else float(value)


def headline(m: Mapping[str, Any]) -> dict[str, Any]:
    """M, D, E, R and the percentage error side by side, for both metrics. The same keys for every variant."""
    out: dict[str, Any] = {}
    for key, unit, name in ((RAW, RAW_UNIT, "total_excess_departure_delay_minutes"),
                            (NORM, NORM_UNIT, "excess_departure_delay_minutes_per_scheduled_departure")):  # fmt: skip
        g = m[key]
        out[name] = {
            f: num(g[f], VALUE_LABELS[f], "fraction (E / D)" if f == "percentage_error" else unit)
            for f in ("observed", "control_mean", "D", "M", "E", "R", "percentage_error")
        }
    return out


def _peak(value: str | None) -> str:
    return value if value is not None else "undefined: no hour in the window has a defined value"


def position_block(block: Mapping[str, Any], *, detail: str) -> dict[str, Any]:
    network = block["network"]
    summary = network["summary"]
    airports = block["airports_over_window"]
    ranked = sorted(airports, key=lambda a: (-abs(_signed(a, RAW, "R")), a["airport"]))
    smallest = sorted(airports, key=lambda a: (abs(_signed(a, RAW, "R")), a["airport"]))

    def entry(a: Mapping[str, Any]) -> dict[str, Any]:
        return {"airport": a["airport"], "incident_counts": _counts(list(COHORT_NAMES), a["counts"]["incident"]), **headline(a)}

    return {
        "network_window_totals": labelled_metrics(summary["totals"]),
        "peak_hour_utc": {k: _peak(v) for k, v in summary["peak_hour_utc"].items()},
        "recovery_hour_utc": {k: recovery_text(v) for k, v in summary["recovery_hour_utc"].items()},
        "reporting_airports": {
            "rule": block["reporting_airports"].get("rule"),
            "airports": block["reporting_airports"].get("airports"),
            "window_total": labelled_metrics(block["reporting_airports"]["window_total"]),
        },
        "hourly_network": [
            {"hour_utc": h["hour_utc"], "in_window": h["in_window"], **labelled_metrics(h)} for h in network["hours"]
        ],
        "airports_over_window": [{"airport": a["airport"], **labelled_metrics(a)} for a in airports],
        "airport_residuals": {
            "ordering": "by the size of |R| over the window, raw minutes; both ends of the list are shown",
            "largest": [entry(a) for a in ranked[:SMALL_LIST]],
            "smallest": [entry(a) for a in smallest[:SMALL_LIST]],
        },
        "detail": detail,
    }


def ground_stop_json(gs: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The ground-stop windows of a variant, with the number of airports each covers as a labelled count."""
    if gs is None:
        return None
    return {
        "windows": [
            {"start_utc": w["start_utc"], "end_utc": w["end_utc"], "airports": num(w["airports"], "modelled", "airports"),
             "airport_codes": w.get("airport_codes")}  # fmt: skip
            for w in gs["windows"]
        ]
    }


# --- panels and limitations -------------------------------------------------------------------------------------------

def observed_panel_json(panel: Mapping[str, Any]) -> dict[str, Any]:
    rows = []
    for r in panel["rows"]:
        causes = {}
        for name, c in r["causes"].items():
            label = CAUSE_LABELS[name]
            causes[name] = {
                "incident": num(c["incident"], label, "minutes"), "control_mean": num(c["control_mean"], label, "minutes"),
                "control_min": num(c["control_min"], label, "minutes"), "control_max": num(c["control_max"], label, "minutes"),
                "difference": num(c["difference"], label, "minutes"),
            }  # fmt: skip
        rows.append({"airport": r["airport"], "hour_utc": r["hour_utc"], "causes": causes})
    return {k: v for k, v in panel.items() if k != "rows"} | {"rows": rows}


def modelled_panel_json(panel: Mapping[str, Any]) -> dict[str, Any]:
    rows = []
    for r in panel["rows"]:
        rows.append(
            {
                "airport": r["airport"], "hour_utc": r["hour_utc"],
                **{part: {c: num(r[part][c], "attributed_model", "seconds") for c in MODELLED_COMPONENTS} for part in ("baseline", "outage", "m")},
            }
        )  # fmt: skip
    return {k: v for k, v in panel.items() if k != "rows"} | {"rows": rows}


def unavailable(reason: str) -> dict[str, Any]:
    return {"available": False, "reason": reason}


def limitations(ctx: ApiContext, decisions: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Every assumed rule, every excluded control day, and the treatments that shape the numbers (requirement 10.3)."""
    cfg = ctx.config
    sel = cfg.ground_stop.selected
    out = [
        {"kind": "assumed_rule", "text": f"Ground-stop times are assumed readings of the sources ({sel.classification}): {sel.rationale}"},
        {"kind": "assumed_rule", "text": "Departure rates are an inferred throughput proxy from the calibration days, not airport capacity."},
        {"kind": "assumed_rule", "text": "Airports with an assumed floor rate: " + (", ".join(cfg.calibrated.assumed_departure_rate_airports) or "none") + "."},
        {"kind": "assumed_rule", "text": "Turnaround reflects scheduled ground time, so rotation_wait is likely overstated."},
        {"kind": "assumed_rule", "text": "An aircraft with an unknown position is assumed available at its scheduled departure."},
        {"kind": "treatment", "text": "Cancelled flights are fixed inputs: they are not modelled and have no delay. They stay in the denominator of the per-departure metric."},
        {"kind": "treatment", "text": "Diverted flights are removed from both runs and from both numerators, and stay in the denominator."},
        {"kind": "treatment", "text": "Results are shown with and without flights whose aircraft position is unknown."},
        {"kind": "scope", "text": "Only departure delay is compared. BTS cause codes are arrival-side and are shown apart from the modelled components."},
        {"kind": "scope", "text": "Observed excess before the summary window (the overnight NOTAM failure) is outside the modelled window and is not part of the totals."},
        {"kind": "scope", "text": "Results are airport-hour and network aggregates, not flight-by-flight causal claims."},
    ]
    for d in decisions:
        if d["decision"] == "excluded":
            out.append({"kind": "excluded_control_day", "text": f"{d['day']} excluded: {d['reason']}"})
        elif d["decision"] == "flagged":
            out.append({"kind": "flagged_control_day", "text": f"{d['day']} flagged, kept in the control mean: {d['reason']}"})
    return out


# --- records ------------------------------------------------------------------------------------------------------------

def _bundle_entries(ctx: ApiContext) -> list[dict[str, Any]]:
    manifest = ctx.bundle_manifest()
    return [] if manifest is None else list(manifest["records"])


def _live_records(ctx: ApiContext) -> list[ValidationRecord]:
    with ctx.session() as session:
        rows = list(session.scalars(select(ValidationRecord).order_by(ValidationRecord.created_at, ValidationRecord.id)))
        session.expunge_all()
    return rows


def record_index(ctx: ApiContext) -> list[dict[str, Any]]:
    """Every record we can serve, in a fixed order: committed variants (baseline first), then live records by time."""
    index = [
        {
            "record_id": e["validation_record_id"], "variant": e["variant"], "origin": "committed_bundle",
            "outage_run_id": e["outage_run_id"], "no_outage_run_id": e["no_outage_run_id"], "results_sha256": e["results_sha256"],
            "config_sha256": (ctx.bundle_manifest() or {}).get("config_sha256"),
        }
        for e in _bundle_entries(ctx)
    ]  # fmt: skip
    seen = {i["record_id"] for i in index}
    for r in _live_records(ctx):
        if r.id not in seen:
            index.append({
                "record_id": r.id, "variant": r.variant, "origin": "live", "outage_run_id": r.outage_run_id,
                "no_outage_run_id": r.no_outage_run_id, "results_sha256": r.results_sha256, "config_sha256": r.config_sha256,
            })  # fmt: skip
    return index


def load_results(ctx: ApiContext, item: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    """(results, detail level) for one index entry: full results when present, else what the bundle holds."""
    if item["origin"] == "live":
        with ctx.session() as session:
            row = session.get(ValidationRecord, item["record_id"])
            assert row is not None
            content = ctx.runtime_store.read(row.results_path)
            if hashlib.sha256(content).hexdigest() != row.results_sha256:
                raise ArtifactsMissing("the stored results of this record differ from their SHA-256")
            return json.loads(content), "full"
    full = ctx.full_validation_results(item["record_id"], item["results_sha256"])
    if full is not None:
        return full, "full"
    return bundle_results(ctx, item["variant"]), "bundle"


def summary_item(ctx: ApiContext, item: Mapping[str, Any]) -> dict[str, Any]:
    results, detail = load_results(ctx, item)
    blocks = results["position_variants"]
    return {
        "record_id": item["record_id"], "variant": item["variant"], "description": results.get("description"),
        "origin": item["origin"], "detail": detail,
        "outage_run_id": item["outage_run_id"], "no_outage_run_id": item["no_outage_run_id"],
        "results_sha256": item["results_sha256"],
        "ground_stop": ground_stop_json(results.get("ground_stop")), "rate_table": results.get("rate_table"),
        "positions": {
            pv: {
                "headline": headline(blocks[pv]["network"]["summary"]["totals"]),
                "peak_hour_utc": {k: _peak(v) for k, v in blocks[pv]["network"]["summary"]["peak_hour_utc"].items()},
                "recovery_hour_utc": {k: recovery_text(v) for k, v in blocks[pv]["network"]["summary"]["recovery_hour_utc"].items()},
            }
            for pv in POSITION_VARIANTS
        },
        "url": f"/validation/{item['record_id']}",
    }


def record_json(ctx: ApiContext, item: Mapping[str, Any], *, panels: bool = True) -> dict[str, Any]:
    results, detail = load_results(ctx, item)
    blocks = results["position_variants"]
    decisions = results["control_days"]["decisions"]
    thresholds = results["thresholds"]
    out: dict[str, Any] = {
        "record_id": item["record_id"], "variant": item["variant"], "description": results.get("description"),
        "origin": item["origin"], "detail": detail, "results_sha256": item["results_sha256"],
        "config_sha256": item.get("config_sha256"),
        "links": {"outage_run_id": item["outage_run_id"], "no_outage_run_id": item["no_outage_run_id"]},
        "ground_stop": ground_stop_json(results.get("ground_stop")), "rate_table": results.get("rate_table"),
        "t0_utc": results["t0_utc"],
        "summary_window_utc": results["summary_window_utc"],
        "thresholds": {
            "recovery_raw_min_per_hour": num(thresholds["recovery_raw_min_per_hour"], "modelled", "minutes per hour"),
            "recovery_norm_min_per_departure": num(thresholds["recovery_norm_min_per_departure"], "modelled", NORM_UNIT),
            "min_abs_D_raw": num(thresholds["min_abs_D_raw"], "modelled", "minutes"),
            "min_abs_D_norm": num(thresholds["min_abs_D_norm"], "modelled", NORM_UNIT),
        },
        "metric_names": ["total excess departure delay minutes", "excess departure delay minutes per scheduled departure"],
        "not_recovered_text": NOT_RECOVERED,
        "control_days": {"used": results["control_days"]["used"], "decisions": decisions},
        "position_unknown_flights": (
            None if "position_unknown_flights" not in results
            else num(results["position_unknown_flights"]["incident_day"], "observed", "flights")
        ),
        "positions": {pv: position_block(blocks[pv], detail=detail) for pv in POSITION_VARIANTS},
        "limitations": limitations(ctx, decisions),
    }  # fmt: skip
    if detail == "full" and not panels:
        out["observed_delay_cause_diagnostic"] = unavailable("left out by panels=false")
        out["modelled_delay_components"] = unavailable("left out by panels=false")
        out["airport_hours"] = {"available": True, "url": f"/validation/{item['record_id']}/airport-hours?airport=IATA"}
    elif detail == "full":
        out["observed_delay_cause_diagnostic"] = observed_panel_json(results["observed_delay_cause_diagnostic"])
        out["modelled_delay_components"] = modelled_panel_json(results["modelled_delay_components"])
        out["airport_hours"] = {"available": True, "url": f"/validation/{item['record_id']}/airport-hours?airport=IATA"}
    else:
        out["observed_delay_cause_diagnostic"] = unavailable(REGENERATE_VALIDATION)
        out["modelled_delay_components"] = unavailable(REGENERATE_VALIDATION)
        out["airport_hours"] = unavailable(REGENERATE_VALIDATION)
    return out


def airport_hours_json(ctx: ApiContext, item: Mapping[str, Any], airport: str) -> dict[str, Any]:
    results, detail = load_results(ctx, item)
    if detail != "full":
        raise ArtifactsMissing(REGENERATE_VALIDATION)
    out: dict[str, Any] = {"record_id": item["record_id"], "variant": item["variant"], "airport": airport, "positions": {}}
    for pv in POSITION_VARIANTS:
        rows = [h for h in results["position_variants"][pv]["airport_hours"] if h["airport"] == airport]
        out["positions"][pv] = [
            {"hour_utc": h["hour_utc"], "k": num(h["k"], "observed", "hours since local midnight"), **labelled_metrics(h)}
            for h in rows
        ]
    return out


# --- creating a record from two runs ---------------------------------------------------------------------------------

def _raw_windows(overrides: Mapping[str, Any]) -> dict[str, Any]:
    from datetime import UTC, datetime

    groups: dict[tuple[int, int], int] = {}
    for shock in overrides.get("set", []):
        groups[(int(shock["start"]), int(shock["end"]))] = groups.get((int(shock["start"]), int(shock["end"])), 0) + 1
    def iso(epoch: int) -> str:
        return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {"windows": [{"start_utc": iso(s), "end_utc": iso(e), "airports": n, "airport_codes": None} for (s, e), n in sorted(groups.items())]}


def create_record(ctx: ApiContext, outage_run_id: str, no_outage_run_id: str) -> dict[str, Any]:
    """Compare two stored runs and keep the result as an immutable ValidationRecord in the runtime database."""
    from datetime import UTC, datetime

    from eventweft.api.runs_service import ConflictError
    from eventweft.runs.records import RunRecord, Scenario
    from eventweft.validation.run import build_results, metric_definitions, store_record

    frozen = ctx.frozen_record()
    entry = None
    if frozen is not None:
        entry = next((e for e in frozen["runs"] if e["outage"]["run_id"] == outage_run_id and e["no_outage"]["run_id"] == no_outage_run_id), None)
    meta: dict[str, Any]
    if entry is not None:
        meta = {"variant": entry["variant"], "kind": entry["kind"], "description": entry["description"],
                "ground_stop": entry["ground_stop"], "rate_table": entry["rate_table"]}  # fmt: skip
    else:
        with ctx.session() as session:
            outage_run, base_run = session.get(RunRecord, outage_run_id), session.get(RunRecord, no_outage_run_id)
            if outage_run is None or base_run is None:
                raise LookupError("unknown run: both runs must be live runs or a frozen outage and no-outage pair")
            outage_scenario, base_scenario = session.get(Scenario, outage_run.scenario_id), session.get(Scenario, base_run.scenario_id)
            assert outage_scenario is not None and base_scenario is not None
            if outage_scenario.parent_id != base_scenario.id:
                raise ConflictError("the outage run's scenario must be the child of the no-outage run's scenario")
            meta = {"variant": "live", "kind": "live", "rate_table": "selected", "ground_stop": _raw_windows(outage_scenario.shock_overrides),
                    "description": "live runs of the selected ground stop and the selected departure rates"}  # fmt: skip
    base, outage = ctx.run_result(no_outage_run_id), ctx.run_result(outage_run_id)  # ArtifactsMissing when the results are not here
    inputs = ctx.validation_inputs
    results = build_results(inputs, outage_run_id=outage_run_id, no_outage_run_id=no_outage_run_id, base=base, outage=outage, **meta)
    with ctx.session() as session:
        stored = store_record(
            session, ctx.runtime_store, results, config_sha256=inputs.config_sha256, decisions=inputs.decisions,
            definitions=metric_definitions(inputs.config), created_at=datetime.now(UTC),
        )  # fmt: skip
        session.commit()
    item = next(i for i in record_index(ctx) if i["record_id"] == stored["id"])
    return summary_item(ctx, item)

def _in_window(hour: str, window: Mapping[str, str]) -> bool:
    return window["start"] <= hour < window["end"]


def panels_json(ctx: ApiContext, item: Mapping[str, Any], airport: str) -> dict[str, Any]:
    """The two panels of design 8.3 for one airport, each with its own totals over the summary window.

    The observed panel is arrival-side (rows of the destination airport, actual arrival hour); the modelled panel is
    departure-side (rows of the origin airport, scheduled departure hour). Each total is a sum within one panel. Nothing
    is computed between the two panels."""
    results, detail = load_results(ctx, item)
    if detail != "full":
        raise ArtifactsMissing(REGENERATE_VALIDATION)
    window = results["summary_window_utc"]
    observed = results["observed_delay_cause_diagnostic"]
    modelled = results["modelled_delay_components"]
    cause_names = list(CAUSE_LABELS)
    totals: dict[str, dict[str, float]] = {c: {"incident": 0.0, "control_mean": 0.0, "difference": 0.0} for c in cause_names}
    for r in observed["rows"]:
        if _in_window(r["hour_utc"], window):
            for c in cause_names:
                for k in ("incident", "control_mean", "difference"):
                    totals[c][k] += float(r["causes"][c][k])
    m_totals: dict[str, dict[str, int]] = {c: {"baseline": 0, "outage": 0, "m": 0} for c in MODELLED_COMPONENTS}
    for r in modelled["rows"]:
        if _in_window(r["hour_utc"], window):
            for c in MODELLED_COMPONENTS:
                for part in ("baseline", "outage", "m"):
                    m_totals[c][part] += int(r[part][c])
    observed_out = observed_panel_json({**observed, "rows": [r for r in observed["rows"] if r["airport"] == airport]})
    modelled_out = modelled_panel_json({**modelled, "rows": [r for r in modelled["rows"] if r["airport"] == airport]})
    observed_out["network_window_totals"] = {
        c: {k: num(v, CAUSE_LABELS[c], "minutes") for k, v in totals[c].items()} for c in cause_names
    }
    observed_out["airport_side"] = "destination airport, actual arrival hour"
    modelled_out["network_window_totals"] = {
        c: {k: num(v, "attributed_model", "seconds") for k, v in m_totals[c].items()} for c in MODELLED_COMPONENTS
    }
    modelled_out["airport_side"] = "origin airport, scheduled departure hour"
    return {
        "record_id": item["record_id"], "variant": item["variant"], "airport": airport, "summary_window_utc": window,
        "title": "Approximate mechanism comparison \u2014 not causal proof",
        "note": "Two separate panels. They share no axis, and no number is computed between them.",
        "observed": observed_out, "modelled": modelled_out,
    }  # fmt: skip