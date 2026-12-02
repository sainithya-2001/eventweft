"""Two separate panels (design 8.3, requirement 9). They share no axis, and nothing is computed between them.

`observed_panel`: BTS delay-cause minutes, aggregated by destination airport and actual arrival hour, as the incident
day minus the control mean, with the control band. The values are arrival-side. BTS fills them only for flights that
arrive 15 or more minutes late. Weather, carrier and security minutes are labelled `not attributed`. NAS and
late-aircraft minutes are observed indicators only.

`modelled_panel`: the four modelled components of departure delay, summed by origin airport and scheduled departure
hour, for the baseline run, the outage run, and their difference (M).

No difference, ratio, error or percentage is computed between the two panels, and no code here reads LateAircraftDelay
or NASDelay for anything but its own observed sum.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from fractions import Fraction
from typing import Any, cast

import pandas as pd

from eventweft.validation.flights import hour_index, local_midnight_utc
from eventweft.validation.metrics import COMPONENT_NAMES, Cell, Key

CAUSE_FIELDS = ("CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay", "LateAircraftDelay")
NOT_ATTRIBUTED = ("WeatherDelay", "CarrierDelay", "SecurityDelay")

OBSERVED_TITLE = "Observed delay-cause diagnostic \u2014 not causal proof"
OBSERVED_NOTES = (
    "NAS delay covers more than ground stops.",
    "BTS populates cause minutes only for flights arriving 15 or more minutes late.",
    "A late-aircraft code does not show where the original delay began.",
    "These are arrival-side minutes by destination airport and actual arrival hour, not departure delay.",
)
MODELLED_TITLE = "Modelled delay components (departure side)"
MODELLED_NOTE = "From departure delay, by origin airport and scheduled departure hour. Not comparable with the observed panel."

ArrivalKey = tuple[str, int]  # (destination airport, local hour index of the actual arrival)


def _minutes(value: object) -> int | None:
    if value is None:
        return None
    try:
        number = float(str(value))
    except ValueError:
        return None
    if number != number:  # NaN
        return None
    return round(number)


def arrival_cells(day_df: pd.DataFrame, incident: date) -> tuple[dict[ArrivalKey, dict[str, tuple[int, int]]], dict[ArrivalKey, datetime]]:
    """Per (destination, arrival hour index): for each cause, (sum of minutes, flights with a value).

    Rows that were cancelled or have no actual arrival are skipped. A missing cause value is never read as 0.
    """
    cells: dict[ArrivalKey, dict[str, tuple[int, int]]] = {}
    hours: dict[ArrivalKey, datetime] = {}
    incident_midnight: dict[str, datetime] = {}
    midnight: dict[tuple[str, date], datetime] = {}
    for row in cast(list[dict[str, Any]], day_df.to_dict("records")):
        if float(str(row["Cancelled"])) == 1.0 or pd.isna(row["actual_arr_utc"]):
            continue
        dest, tz = str(row["Dest"]).strip(), str(row["dest_tz"])
        day = pd.Timestamp(row["FlightDate"]).date()
        if tz not in incident_midnight:
            incident_midnight[tz] = local_midnight_utc(tz, incident)
        if (tz, day) not in midnight:
            midnight[(tz, day)] = local_midnight_utc(tz, day)
        k = hour_index(pd.Timestamp(row["actual_arr_utc"]).to_pydatetime(), midnight[(tz, day)])
        key = (dest, k)
        hours[key] = incident_midnight[tz] + timedelta(hours=k)
        cell = cells.setdefault(key, {name: (0, 0) for name in CAUSE_FIELDS})
        for name in CAUSE_FIELDS:
            value = _minutes(row[name])
            if value is not None:
                total, count = cell[name]
                cell[name] = (total + value, count + 1)
    return cells, hours


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def observed_panel(
    incident: Mapping[ArrivalKey, Mapping[str, tuple[int, int]]],
    controls: Mapping[str, Mapping[ArrivalKey, Mapping[str, tuple[int, int]]]],
    hours: Mapping[ArrivalKey, datetime],
) -> dict[str, Any]:
    """Incident minus the control mean for each cause, with the control band, by destination airport and hour."""
    if not controls:
        raise ValueError("at least one control day is needed")
    rows: list[dict[str, Any]] = []
    keys = sorted(set(incident) | {k for day in controls.values() for k in day})
    for key in keys:
        entry: dict[str, Any] = {"airport": key[0], "k": key[1], "hour_utc": _iso(hours[key]), "causes": {}}
        nonzero = False
        for name in CAUSE_FIELDS:
            inc = incident.get(key, {}).get(name, (0, 0))[0]
            per_day = [day.get(key, {}).get(name, (0, 0))[0] for day in controls.values()]
            mean = Fraction(sum(per_day), len(per_day))  # a day with no value there contributes 0 minutes
            nonzero = nonzero or bool(inc) or any(per_day)
            entry["causes"][name] = {
                "incident": inc, "control_mean": float(mean), "control_min": min(per_day), "control_max": max(per_day),
                "difference": float(inc - mean),
            }  # fmt: skip
        if nonzero:
            rows.append(entry)
    return {
        "label": "observed",
        "title": OBSERVED_TITLE,
        "notes": list(OBSERVED_NOTES),
        "alignment": "destination_airport_actual_arrival_hour",
        "not_attributed": list(NOT_ATTRIBUTED),
        "late_aircraft_attribution": "deferred",
        "unit": "minutes",
        "rows": rows,
    }


def modelled_panel(incident: Mapping[Key, Cell], hour_of: Mapping[Key, datetime]) -> dict[str, Any]:
    """The four modelled components by origin airport and scheduled hour, for each run and for M (seconds)."""
    rows: list[dict[str, Any]] = []
    for key in sorted(incident):
        cell = incident[key]
        if not any(cell.parts_base) and not any(cell.parts_outage):
            continue
        rows.append(
            {
                "airport": key[0], "k": key[1], "hour_utc": _iso(hour_of[key]),
                "baseline": dict(zip(COMPONENT_NAMES, cell.parts_base, strict=True)),
                "outage": dict(zip(COMPONENT_NAMES, cell.parts_outage, strict=True)),
                "m": {n: o - b for n, o, b in zip(COMPONENT_NAMES, cell.parts_outage, cell.parts_base, strict=True)},
            }
        )  # fmt: skip
    return {"label": "modelled", "title": MODELLED_TITLE, "note": MODELLED_NOTE, "unit": "seconds", "rows": rows}
