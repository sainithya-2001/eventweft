"""The results document of one ValidationRecord (design 8.1 to 8.3), as plain JSON-able data.

Every value comes with its six cohort counts. Undefined values are null. Nothing in here interprets a number.
Floats are written from exact fractions, so the same inputs give the same bytes.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from fractions import Fraction
from typing import Any

from eventweft.validation.cohorts import COHORT_NAMES
from eventweft.validation.metrics import COMPONENT_NAMES, Key, Metrics, Validation
from eventweft.validation.summary import Summary, summarize, window_hours

REPORTING_RULE = re.compile(r"^top_(\d+)_by_incident_day_scheduled_departures$")


def iso(t: datetime | None) -> str | None:
    return None if t is None else t.strftime("%Y-%m-%dT%H:%M:%SZ")


def num(x: Fraction | None) -> float | None:
    return None if x is None else float(x)


def metrics_json(m: Metrics) -> dict[str, Any]:
    return {
        "counts": {
            "names": list(COHORT_NAMES),
            "incident": m.incident.as_list(),
            "controls": {day: c.as_list() for day, c in m.controls.items()},
            "removed_by_position_variant": {"incident": m.removed_incident, "controls": dict(m.removed_controls)},
        },
        "total_excess_departure_delay_minutes": {
            "observed": num(m.x_obs),
            "control_values": {d: num(v) for d, v in m.control_x.items()},
            "control_mean": num(m.control_mean),
            "control_min": num(m.control_min),
            "control_max": num(m.control_max),
            "D": num(m.d_raw),
            "M": num(m.m_raw),
            "E": num(m.e_raw),
            "R": num(m.r_raw),
            "percentage_error": num(m.pct_raw),
            "modelled_baseline": num(m.x_mod_base),
            "modelled_outage": num(m.x_mod_outage),
        },
        "excess_departure_delay_minutes_per_scheduled_departure": {
            "observed": num(m.r_obs),
            "control_values": {d: num(v) for d, v in m.control_r.items()},
            "control_mean": num(m.control_r_mean),
            "control_min": num(m.control_r_min),
            "control_max": num(m.control_r_max),
            "D": num(m.d_norm),
            "M": num(m.m_norm),
            "E": num(m.e_norm),
            "R": num(m.r_norm),
            "percentage_error": num(m.pct_norm),
        },
    }


def summary_json(s: Summary) -> dict[str, Any]:
    return {
        "window_start_utc": iso(s.window_start),
        "window_end_utc": iso(s.window_end),
        "totals": metrics_json(s.total),
        "peak_hour_utc": {
            "D_raw": iso(s.peak_d_raw), "D_per_departure": iso(s.peak_d_norm),
            "M_raw": iso(s.peak_m_raw), "M_per_departure": iso(s.peak_m_norm),
        },
        "recovery_hour_utc": {
            "D_raw": iso(s.recovery_d_raw), "D_per_departure": iso(s.recovery_d_norm),
            "M_raw": iso(s.recovery_m_raw), "M_per_departure": iso(s.recovery_m_norm),
        },
    }  # fmt: skip


def reporting_airports(v: Validation, rule: str) -> list[str]:
    """The `n` airports with the most scheduled departures on the incident day, ties by code."""
    found = REPORTING_RULE.match(rule)
    if not found:
        raise ValueError(f"unknown reporting airport rule: {rule!r}")
    scheduled: dict[str, int] = {}
    for (airport, _k), cell in v.incident.items():
        scheduled[airport] = scheduled.get(airport, 0) + cell.cohort.scheduled
    ranked = sorted(scheduled, key=lambda a: (-scheduled[a], a))
    return sorted(ranked[: int(found.group(1))])


def variant_block(
    v: Validation,
    *,
    start: datetime,
    end: datetime,
    t0: datetime,
    theta_raw: Fraction,
    theta_norm: Fraction,
    reporting_rule: str,
) -> dict[str, Any]:
    """Network, airport-hour, per-airport and reporting-airport results for one set of numerators."""
    window = window_hours(start, end)
    by_hour = v.keys_by_hour()
    series = {h: v.metrics(keys) for h, keys in by_hour.items()}
    for h in window:
        series.setdefault(h, v.metrics([]))
    summary = summarize(v, start, end, t0, theta_raw, theta_norm, series)
    airports = sorted({k[0] for k in v.window_keys(start, end)})
    airport_rows = [
        {"airport": a, **metrics_json(v.metrics([k for k in v.window_keys(start, end) if k[0] == a]))} for a in airports
    ]
    reporting = reporting_airports(v, reporting_rule)
    rep_set = set(reporting)
    rep_keys: Mapping[datetime, Sequence[Key]] = {h: [k for k in keys if k[0] in rep_set] for h, keys in by_hour.items()}
    return {
        "network": {
            "summary": summary_json(summary),
            "hours": [
                {"hour_utc": iso(h), "in_window": start <= h < end, **metrics_json(m)} for h, m in sorted(series.items())
            ],
        },
        "reporting_airports": {
            "rule": reporting_rule,
            "airports": reporting,
            "window_total": metrics_json(v.metrics([k for k in v.window_keys(start, end) if k[0] in rep_set])),
            "hours": [{"hour_utc": iso(h), **metrics_json(v.metrics(keys))} for h, keys in sorted(rep_keys.items())],
        },
        "airports_over_window": airport_rows,
        "airport_hours": [
            {"airport": k[0], "k": k[1], "hour_utc": iso(v.hour_of[k]), **metrics_json(v.airport_hour(k))} for k in v.keys
        ],
    }


COMPONENTS = list(COMPONENT_NAMES)
