"""Calibration of the departure-rate throughput proxy and the minimum turnaround (design section 6, requirements 7.2, 7.7, 7.9).

Only the configured calibration days are read to set a value. The incident-day file is opened afterwards for two
things that set no value: the list of airports that need an assumed rate, and diagnostics that compare its *scheduled*
departures with the rates. No time or delay outcome of January 11, a control day, or any other day is used.

Rules (exact integer or rational arithmetic, so results do not depend on floating point):
- **Percentile.** Linear interpolation between the closest ranks of the sorted observations (position `(n - 1) * p / 100`,
  the same as numpy's default). The result is rounded to a whole number, half up.
- **Departure rate (a throughput proxy, never called capacity).** For each airport, count its actual departures in each
  UTC hour over all rows of the calibration days. Operated flights count, including diverted ones, which used a slot;
  cancelled flights do not. Only hours with at least one departure (active hours) are observations; rows from different
  calibration days in the same UTC hour are added together. The rate is `max(floor, percentile of the active-hour
  counts)`: the selected percentile (p95), and the declared sensitivity percentiles (p90, p99). A fourth sensitivity
  variant, `peak`, is `max(floor, the largest count in any single UTC hour)`. There is no peak floor on the percentile rates.
- **Airports with no calibration departures** that are on the incident day get the floor rate, classified `assumed`, and
  are listed by code in the calibrated block.
- **Minimum turnaround.** Per carrier, the gap between a flight's actual arrival and the same tail's next actual
  departure, for consecutive flights on one day where the first flight arrived at the airport the next one left. The
  configured percentile of those gaps, in whole minutes (rounded half up), is clamped to the configured floor and
  ceiling. A carrier with no such pair gets no turnaround.

The result is written into the config's `calibrated` block, labelled `inferred`. Writing is refused once the config is frozen.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np
import pandas as pd
import yaml

from eventweft.config import CONFIG_PATH, FROZEN_RECORD_PATH, REPO_ROOT, ReplayConfig, config_state, load_config
from eventweft.domains.aviation.adapter import AdapterParams, build
from eventweft.engine import simulate
from eventweft.ingest.bts import flight_id, read_day, sha256_file

NORMALIZED_DIR = REPO_ROOT / "data" / "normalized"
FORBIDDEN_DAYS = frozenset({date(2023, 1, 10), date(2023, 1, 11), date(2023, 1, 12)})
METHOD = (
    "Departure rate: max(floor, percentile of the active-hour counts), where the counts are actual departures per UTC "
    "hour per airport over the calibration days, hours with no departures left out; percentile uses linear "
    "interpolation rounded half up; the peak variant is max(floor, the largest hourly count). Airports listed in "
    "assumed_departure_rate_airports had no departure on the "
    "calibration days: rate = floor, classification assumed. Turnaround: percentile (linear interpolation, rounded half "
    "up to whole minutes, clamped to floor and ceiling) of next actual departure minus previous actual arrival, same "
    "tail, same day, per carrier."
)


class CalibrationError(RuntimeError):
    """Calibration cannot run, or its output cannot be written."""


# --- the arithmetic ---------------------------------------------------------------------------------------

def percentile(values: Sequence[int], p: int | float) -> Fraction:
    """Linear interpolation between closest ranks, exactly: position (n - 1) * p / 100."""
    if not values:
        raise CalibrationError("a percentile needs at least one observation")
    if not 0 <= p <= 100:
        raise CalibrationError("a percentile is between 0 and 100")
    ordered = sorted(values)
    position = Fraction(str(p)) * (len(ordered) - 1) / 100
    low = position.numerator // position.denominator
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (position - low) * (ordered[high] - ordered[low])


def round_half_up(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


PEAK_KEY = "peak"


def percentile_rate(active_counts: Sequence[int], p: int | float) -> int:
    """The rounded percentile of the active-hour counts."""
    return round_half_up(percentile(active_counts, p))


def departure_rate(active_counts: Sequence[int], p: int | float, floor: int) -> int:
    """max(floor, the percentile of the active-hour counts, rounded half up). There is no peak floor."""
    return max(floor, percentile_rate(active_counts, p))


def peak_rate(active_counts: Sequence[int], floor: int) -> int:
    """The peak variant: max(floor, the largest count in any single UTC hour)."""
    return max(floor, max(active_counts))


def turnaround_minutes(gaps_seconds: Sequence[int], p: int | float, floor_min: int, ceiling_min: int) -> tuple[int, str | None]:
    """The clamped whole-minute turnaround and which bound (`floor` or `ceiling`) it hit, if any."""
    minutes = round_half_up(percentile(gaps_seconds, p) / 60)
    if minutes < floor_min:
        return floor_min, "floor"
    if minutes > ceiling_min:
        return ceiling_min, "ceiling"
    return minutes, None


# --- reading the calibration days ---------------------------------------------------------------------------

@dataclass
class Diagnostics:
    departures_counted: int = 0
    airports_without_departures: list[str] = field(default_factory=list)  # origin airports whose flights were all cancelled
    pairs_used: int = 0
    pairs_skipped: Counter[str] = field(default_factory=Counter)


@dataclass(frozen=True)
class CalibrationResult:
    days: tuple[str, ...]
    percentiles: tuple[int, ...]  # the selected percentile first, then the sensitivity percentiles
    selected: str  # the key of the selected percentile in `rates`
    rates: dict[str, dict[str, int]]  # "p95" -> {airport: rate}, assumed airports included; "peak" is the peak variant
    active_hours: dict[str, int]  # airport -> number of hours with at least one departure
    peak_hourly_departures: dict[str, int]  # airport -> the largest count in any single UTC hour
    assumed_rate_airports: tuple[str, ...]
    turnaround_min: dict[str, int]
    turnaround_bound: dict[str, str | None]
    turnaround_raw_min: dict[str, int]  # before clamping
    turnaround_pairs: dict[str, int]
    input_sha256: dict[str, str]
    diagnostics: Diagnostics
    rate_floor: int = 1

    def to_calibrated_block(self) -> dict[str, Any]:
        return {
            "classification": "inferred",
            "method": METHOD,
            "input_sha256": dict(sorted(self.input_sha256.items())),
            "departure_rate_per_hour": dict(sorted(self.rates[self.selected].items())),
            "departure_rate_per_hour_sensitivity": {
                k: dict(sorted(v.items())) for k, v in sorted(self.rates.items()) if k != self.selected
            },
            "assumed_departure_rate_airports": sorted(self.assumed_rate_airports),
            "min_turnaround_min": dict(sorted(self.turnaround_min.items())),
        }


def percentile_key(p: int | float) -> str:
    return f"p{p}"


def rate_key_order(key: str) -> tuple[int, float]:
    """p90, p95, p99, then peak."""
    return (1, 0) if key == PEAK_KEY else (0, float(key[1:]))


def _load_days(normalized_dir: Path, days: Sequence[str]) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """Included and excluded rows of each calibration day together: both are observed departures."""
    frames: dict[str, pd.DataFrame] = {}
    hashes: dict[str, str] = {}
    for day in days:
        included, excluded = read_day(normalized_dir, day)
        frames[day] = pd.concat([included, excluded[[c for c in included.columns if c in excluded.columns]]], ignore_index=True)
        for name in (f"{day}.parquet", f"{day}.excluded.parquet"):
            path = Path(normalized_dir) / name
            if path.exists():
                hashes[name] = sha256_file(path)
    return frames, hashes


def hourly_departures(frames: Mapping[str, pd.DataFrame], diag: Diagnostics) -> dict[str, list[int]]:
    """Per airport, the departure count of every UTC hour that has at least one (all rows of the calibration days).

    Rows from different calibration days that fall in the same UTC hour are added together.
    """
    per_hour: dict[str, Counter[int]] = defaultdict(Counter)
    origins: set[str] = set()
    for df in frames.values():
        origins |= set(df["Origin"].dropna())
        flown = df.loc[df["actual_dep_utc"].notna() & df["Origin"].notna(), ["Origin", "actual_dep_utc"]]
        hours = pd.to_datetime(flown["actual_dep_utc"], utc=True).dt.floor("h")
        for airport, hour in zip(flown["Origin"], hours, strict=True):
            per_hour[airport][int(hour.timestamp())] += 1
            diag.departures_counted += 1
    diag.airports_without_departures = sorted(origins - set(per_hour))
    return {a: sorted(c.values()) for a, c in sorted(per_hour.items())}


def turnaround_gaps(frames: Mapping[str, pd.DataFrame], diag: Diagnostics) -> dict[str, list[int]]:
    """Per carrier, gaps in seconds between a flight's actual arrival and the same tail's next actual departure."""
    gaps: dict[str, list[int]] = defaultdict(list)
    for day in sorted(frames):
        df = frames[day]
        flown = df[df["Tail_Number"].notna() & df["actual_dep_utc"].notna()].copy()
        flown["_dep"] = pd.to_datetime(flown["actual_dep_utc"], utc=True)
        flown = flown.sort_values(["Tail_Number", "_dep", "Flight_Number_Reporting_Airline", "Origin", "Dest"], kind="stable")
        previous: dict[str, Any] | None = None
        for row in flown.to_dict("records"):
            if previous is not None and previous["Tail_Number"] == row["Tail_Number"]:
                reason = None
                if pd.isna(previous["actual_arr_utc"]):
                    reason = "no_actual_arrival"  # a diverted flight did not arrive at its destination
                elif previous["Dest"] != row["Origin"]:
                    reason = "airports_differ"
                elif previous["Reporting_Airline"] != row["Reporting_Airline"]:
                    reason = "carrier_changed"
                else:
                    gap = int((row["_dep"] - pd.Timestamp(previous["actual_arr_utc"])).total_seconds())
                    if gap < 0:
                        reason = "negative_gap"
                    else:
                        gaps[row["Reporting_Airline"]].append(gap)
                        diag.pairs_used += 1
                if reason:
                    diag.pairs_skipped[reason] += 1
            previous = row
    return dict(gaps)


# --- calibrating -----------------------------------------------------------------------------------------------

def calibrate(
    config: ReplayConfig,
    normalized_dir: Path = NORMALIZED_DIR,
    incident_origins: Iterable[str] = (),
) -> CalibrationResult:
    """Calibrate from the configured calibration days only.

    `incident_origins` are the airport codes on the incident day. Those with no departure on the calibration days get the
    floor rate, classified `assumed`. Only the codes are used.
    """
    days = sorted(d.isoformat() for d in config.days.calibration)
    forbidden = FORBIDDEN_DAYS | set(config.days.controls) | {config.days.incident}
    clash = sorted(d for d in config.days.calibration if d in forbidden)
    if clash:
        raise CalibrationError(f"calibration days must not include Jan 10-12, the incident, or control days: {clash}")
    frames, hashes = _load_days(Path(normalized_dir), days)
    diag = Diagnostics()
    rules = config.calibration_rules
    percentiles = list(dict.fromkeys([rules.departure_rate_percentile, *config.sensitivity_variants.departure_rate_percentiles]))
    counts = hourly_departures(frames, diag)
    assumed = sorted(set(incident_origins) - set(counts))
    floor = rules.departure_rate_floor_per_hour
    rates = {
        percentile_key(p): {**{a: departure_rate(c, p, floor) for a, c in counts.items()}, **dict.fromkeys(assumed, floor)}
        for p in percentiles
    }
    if config.sensitivity_variants.departure_rate_peak:
        rates[PEAK_KEY] = {**{a: peak_rate(c, floor) for a, c in counts.items()}, **dict.fromkeys(assumed, floor)}
    gaps = turnaround_gaps(frames, diag)
    minutes: dict[str, int] = {}
    bounds: dict[str, str | None] = {}
    raw: dict[str, int] = {}
    for carrier, values in sorted(gaps.items()):
        raw[carrier] = round_half_up(percentile(values, rules.turnaround_percentile) / 60)
        minutes[carrier], bounds[carrier] = turnaround_minutes(
            values, rules.turnaround_percentile, rules.turnaround_floor_min, rules.turnaround_ceiling_min
        )
    return CalibrationResult(
        days=tuple(days),
        percentiles=tuple(percentiles),
        selected=percentile_key(rules.departure_rate_percentile),
        rates={k: dict(sorted(v.items())) for k, v in rates.items()},
        active_hours={a: len(c) for a, c in counts.items()},
        peak_hourly_departures={a: max(c) for a, c in counts.items()},
        assumed_rate_airports=tuple(assumed),
        turnaround_min=minutes,
        turnaround_bound=bounds,
        turnaround_raw_min=raw,
        turnaround_pairs={c: len(v) for c, v in sorted(gaps.items())},
        input_sha256=hashes,
        diagnostics=diag,
        rate_floor=floor,
    )


# --- coverage and diagnostics that set no value -------------------------------------------------------------------------

def coverage_gaps(result: CalibrationResult, incident_day: pd.DataFrame) -> dict[str, Any]:
    """Airports and carriers on the incident day without a calibrated (inferred) value. Identities only, never times."""
    origins = Counter(incident_day["Origin"].dropna())
    airlines = Counter(incident_day.loc[incident_day["Tail_Number"].notna(), "Reporting_Airline"].dropna())
    no_departures = {a: n for a, n in sorted(origins.items()) if a in result.assumed_rate_airports}
    missing_carriers = {c: n for c, n in sorted(airlines.items()) if c not in result.turnaround_min}
    return {
        "airports_with_an_assumed_rate": no_departures,
        "carriers_without_a_turnaround": missing_carriers,
        "flights_at_airports_with_an_assumed_rate": sum(no_departures.values()),
        "flights_of_carriers_without_a_turnaround": sum(missing_carriers.values()),
    }


def schedule_vs_rate(result: CalibrationResult, incident_day: pd.DataFrame, key: str | None = None) -> dict[str, Any]:
    """Compare the incident day's *scheduled* departures per airport-hour with the rates. Sets no value."""
    rates = result.rates[key or result.selected]
    sched = pd.to_datetime(incident_day["sched_dep_utc"], utc=True).dt.floor("h")
    per = incident_day.assign(_hour=sched).groupby(["Origin", "_hour"]).size()
    over = {(a, h): n for (a, h), n in per.items() if n > rates.get(a, result.rate_floor)}
    by_airport = Counter()
    for (a, _), n in over.items():
        by_airport[a] += n
    return {
        "rate": key or result.selected,
        "airport_hours": int(len(per)),
        "airport_hours_above_rate": len(over),
        "flights": int(len(incident_day)),
        "flights_in_airport_hours_above_rate": int(sum(over.values())),
        "airports_with_an_hour_above_rate": len({a for a, _ in over}),
        "worst_airports": [{"airport": a, "flights_in_hours_above_rate": n} for a, n in sorted(by_airport.items(), key=lambda kv: (-kv[1], kv[0]))[:5]],
    }


def in_sample_check(
    config: ReplayConfig,
    result: CalibrationResult,
    normalized_dir: Path = NORMALIZED_DIR,
    day: str = "2023-01-09",
    rate_key: str | None = None,
) -> dict[str, Any]:
    """The no-outage engine run on one calibration day against that day's observed departure delay.

    Uses the calibrated rates and turnarounds and only that day's data. The run starts at the day's earliest scheduled
    departure, so no flight is fixed and none has pre-T0 backlog; every airport starts idle. Delay is the departure
    delay clipped at zero, summed over the flights the engine simulates (operated, not diverted). This is a check of the
    parameters on the data they came from, not a validation result.
    """
    if day not in {d.isoformat() for d in config.days.calibration}:
        raise CalibrationError(f"{day} is not a calibration day")
    included, excluded = read_day(normalized_dir, day)
    t0 = pd.to_datetime(included["sched_dep_utc"], utc=True).min().to_pydatetime()
    origins = sorted(set(included["Origin"]))
    rates = result.rates[rate_key or result.selected]
    absent = [a for a in origins if a not in rates]
    if absent:
        raise CalibrationError(f"no rate for airports on {day}: {absent}")
    params = AdapterParams(
        t0_utc=t0,
        departure_rate_per_hour=rates,
        min_turnaround_s={c: m * 60 for c, m in result.turnaround_min.items()},
        rate_classification="inferred",
    )
    out = build(included, params, excluded)
    run = simulate(out.model, [], engine_version="calibration-check")
    observed = {
        flight_id(r["FlightDate"], r["Reporting_Airline"], int(float(r["Flight_Number_Reporting_Airline"])), r["Origin"], r["Dest"]):
            max(0.0, float(r["DepDelayMinutes"]))
        for r in included.to_dict("records")
        if r["DepDelayMinutes"] is not None and not pd.isna(r["DepDelayMinutes"])
    }  # fmt: skip
    origin_of = {a.id: a.rate_resource_id for a in out.model.activities}
    sim_min: dict[str, float] = {}
    queued = rotated = 0
    queue_minutes = rotation_minutes = 0.0
    per_airport_queue: Counter[str] = Counter()
    flights = [a for a in run.activities if not a.fixed]
    for a in flights:
        sim_min[a.activity_id] = max(0, a.sim_start - a.scheduled_start) / 60
        if a.capacity_queue > 0:
            queued += 1
            queue_minutes += a.capacity_queue / 60
            per_airport_queue[origin_of[a.activity_id]] += 1
        if a.rotation_wait > 0:
            rotated += 1
            rotation_minutes += a.rotation_wait / 60
    both = [i for i in sim_min if i in observed]
    obs_total = sum(observed[i] for i in both)
    sim_total = sum(sim_min[i] for i in both)
    by_airport = defaultdict(lambda: [0.0, 0.0])
    for i in both:
        by_airport[origin_of[i]][0] += observed[i]
        by_airport[origin_of[i]][1] += sim_min[i]
    cols = np.array(list(by_airport.values())) if by_airport else np.zeros((0, 2))
    correlation = float(np.corrcoef(cols[:, 0], cols[:, 1])[0, 1]) if len(cols) > 2 else None
    n = len(both)
    return {
        "day": day,
        "rates": rate_key or result.selected,
        "t0_utc": t0.isoformat(),
        "flights_compared": n,
        "flights_not_compared": len(sim_min) - n,
        "observed_total_departure_delay_min": round(obs_total, 1),
        "simulated_total_departure_delay_min": round(sim_total, 1),
        "simulated_over_observed": round(sim_total / obs_total, 3) if obs_total else None,
        "mean_delay_min_per_flight": {"observed": round(obs_total / n, 2), "simulated": round(sim_total / n, 2)} if n else None,
        "share_of_flights_delayed_over_0": {
            "observed": round(sum(observed[i] > 0 for i in both) / n, 4), "simulated": round(sum(sim_min[i] > 0 for i in both) / n, 4)
        } if n else None,
        "share_with_capacity_queue_over_0": round(queued / len(flights), 4) if flights else None,
        "flights_with_capacity_queue": queued,
        "capacity_queue_total_min": round(queue_minutes, 1),
        "share_with_rotation_wait_over_0": round(rotated / len(flights), 4) if flights else None,
        "rotation_wait_total_min": round(rotation_minutes, 1),
        "airports_with_queued_flights": len(per_airport_queue),
        "most_queued_airports": [{"airport": a, "flights": n_} for a, n_ in sorted(per_airport_queue.items(), key=lambda kv: (-kv[1], kv[0]))[:5]],
        "per_airport_delay_correlation": round(correlation, 3) if correlation is not None else None,
        "airports": len(by_airport),
    }


def summarize(result: CalibrationResult, gaps: Mapping[str, Any] | None = None, top: int = 10) -> dict[str, Any]:
    selected = result.rates[result.selected]
    values = sorted(selected.values())
    ranked = sorted(selected, key=lambda a: (-selected[a], a))[:top]
    keys = sorted(result.rates, key=rate_key_order)
    bounds = Counter(b for b in result.turnaround_bound.values() if b)
    calibrated = [a for a in selected if a not in result.assumed_rate_airports]
    peak = result.rates.get(PEAK_KEY, {})
    above = sum(1 for a in calibrated if peak.get(a, 0) > selected[a])
    return {
        "days": list(result.days),
        "selected": result.selected,
        "airports": len(selected),
        "airports_calibrated": len(calibrated),
        "airports_assumed": list(result.assumed_rate_airports),
        "rate_distribution": {"min": values[0], "median": median(values), "max": values[-1]} if values else {},
        "airports_at_the_floor": sum(1 for v in values if v == result.rate_floor),
        "rate_bands": {
            "1": sum(1 for v in values if v == 1),
            "2-5": sum(1 for v in values if 2 <= v <= 5),
            "6-20": sum(1 for v in values if 6 <= v <= 20),
            "21+": sum(1 for v in values if v >= 21),
        },
        "airports_where_the_peak_exceeds_the_selected_rate": above,
        "rate_variants": keys,
        "top_airports": [{"airport": a, **{k: result.rates[k][a] for k in keys}} for a in ranked],
        "turnaround_min": dict(result.turnaround_min),
        "turnaround_pairs": dict(result.turnaround_pairs),
        "turnaround_hit_floor": sorted(c for c, b in result.turnaround_bound.items() if b == "floor"),
        "turnaround_hit_ceiling": sorted(c for c, b in result.turnaround_bound.items() if b == "ceiling"),
        "turnaround_bound_counts": {"floor": bounds.get("floor", 0), "ceiling": bounds.get("ceiling", 0)},
        "diagnostics": {
            "departures_counted": result.diagnostics.departures_counted,
            "airports_without_departures": result.diagnostics.airports_without_departures,
            "pairs_used": result.diagnostics.pairs_used,
            "pairs_skipped": dict(sorted(result.diagnostics.pairs_skipped.items())),
        },
        "coverage_gaps": dict(gaps) if gaps is not None else None,
    }


# --- writing the calibrated block -------------------------------------------------------------------------------

_BLOCK = re.compile(r"(?ms)^calibrated:.*?(?=^model_rules:)")


def render_block(result: CalibrationResult) -> str:
    body = yaml.safe_dump(result.to_calibrated_block(), sort_keys=False, default_flow_style=False, allow_unicode=True, width=120)
    indented = "".join(f"  {line}\n" if line.strip() else "\n" for line in body.splitlines())
    return "calibrated:                               # written by calibrate.py; classification: inferred\n" + indented


def write_calibrated_block(result: CalibrationResult, config_path: Path = CONFIG_PATH, frozen_record: Path = FROZEN_RECORD_PATH) -> None:
    """Replace the `calibrated` block in the config text. Everything else, comments included, is left as it is."""
    if config_state(frozen_record) == "frozen":
        raise CalibrationError("the replay config is frozen; it is not edited after freezing")
    text = Path(config_path).read_bytes().decode("utf-8")  # bytes, so the line endings are seen as they are
    newline = "\r\n" if "\r\n" in text else "\n"
    normalized = text.replace("\r\n", "\n")
    if len(_BLOCK.findall(normalized)) != 1:
        raise CalibrationError("could not find exactly one `calibrated:` block before `model_rules:`")
    updated = _BLOCK.sub(lambda _m: render_block(result), normalized)
    Path(config_path).write_bytes(updated.replace("\n", newline).encode("utf-8"))


# --- command line ------------------------------------------------------------------------------------------------------

def _format_summary(s: Mapping[str, Any]) -> str:
    keys = [k for k in s["top_airports"][0] if k != "airport"] if s["top_airports"] else []
    lines = [f"Calibration days: {', '.join(s['days'])}", f"Selected percentile: {s['selected']}", ""]
    lines.append(f"Departure rate per hour, {s['airports']} airports ({s['airports_calibrated']} calibrated, assumed: {s['airports_assumed']}):")
    lines.append("  " + json.dumps(s["rate_distribution"]) + "  floor: " + str(s["airports_at_the_floor"]) + "  bands: " + json.dumps(s["rate_bands"]))
    lines.append("  airports whose peak exceeds the selected rate: " + str(s["airports_where_the_peak_exceeds_the_selected_rate"]))
    lines.append("Top airports by rate: airport " + " ".join(keys))
    lines += [f"  {t['airport']:<4} " + " ".join(f"{t[k]:>4}" for k in keys) for t in s["top_airports"]]
    lines += ["", "Minimum turnaround (min) per carrier, with pairs used:"]
    lines += [f"  {c:<3} {m:>3}  ({s['turnaround_pairs'][c]} pairs)" for c, m in sorted(s["turnaround_min"].items())]
    lines.append(f"At the floor: {s['turnaround_hit_floor']}  At the ceiling: {s['turnaround_hit_ceiling']}")
    lines += ["", "Diagnostics: " + json.dumps(s["diagnostics"], sort_keys=True)]
    for name in ("coverage_gaps", "schedule_vs_rate", "in_sample_check"):
        if s.get(name) is not None:
            lines.append(f"{name}: " + json.dumps(s[name], sort_keys=True))
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate the departure-rate proxy and turnaround from the calibration days.")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--normalized", type=Path, default=NORMALIZED_DIR)
    parser.add_argument("--frozen-record", type=Path, default=FROZEN_RECORD_PATH, help="the frozen record that blocks --write")
    parser.add_argument("--write", action="store_true", help="write the calibrated block into the config (default: print a summary only)")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    parser.add_argument("--check-day", default="2023-01-09", help="calibration day for the in-sample check ('' to skip)")
    parser.add_argument("--check-rates", default=None, help="rate variant for the in-sample check, such as p95 or peak (default: the selected percentile)")
    args = parser.parse_args(argv)
    config = load_config(args.config)
    try:
        incident, _ = read_day(args.normalized, config.days.incident.isoformat())  # identities and schedule only
        result = calibrate(config, args.normalized, incident_origins=set(incident["Origin"].dropna()))
        summary = summarize(result, coverage_gaps(result, incident))
        summary["schedule_vs_rate"] = schedule_vs_rate(result, incident)
        if args.check_day:
            summary["in_sample_check"] = in_sample_check(config, result, args.normalized, args.check_day, args.check_rates)
        print(json.dumps(summary, indent=2, sort_keys=True, default=str) if args.json else _format_summary(summary))
        if args.write:
            write_calibrated_block(result, args.config, args.frozen_record)
            print(f"\nwrote the calibrated block to {args.config}")
    except CalibrationError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
