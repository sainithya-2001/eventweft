"""Data-quality report for ingestion (requirements 3.6 and 4.4, design section 4).

Nothing is dropped silently. A row the adapter would reject is excluded from the model input, kept in the
observed data with its reasons, and counted here by reason. Airports airportsdata does not know are listed
by code with the number of rows that use them.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# Why a row cannot enter the model. The adapter would reject each of these.
REASONS = (
    "invalid_flight_date",
    "missing_reporting_airline",
    "missing_flight_number",
    "invalid_flight_number",
    "missing_origin",
    "missing_dest",
    "missing_crs_elapsed_time",
    "invalid_crs_elapsed_time",
    "missing_cancelled_flag",
    "invalid_cancelled_flag",
    "missing_diverted_flag",
    "invalid_diverted_flag",
    "cancelled_and_diverted",
    "missing_crs_dep_time",
    "invalid_crs_dep_time",
    "unknown_origin_airport",
    "operated_without_actual_departure",
    "invalid_dep_time",
)

DATE_ADJUSTMENTS = ("actual_departure_next_day", "actual_departure_previous_day")
NOTE_KEYS = (
    *DATE_ADJUSTMENTS,
    "actual_arrival_unresolved",
    "actual_arrival_null_diverted",
    "cancelled_with_actual_times",
    "crs_dep_time_2400",
    "dep_time_2400",
    "crs_arr_time_2400",
    "arr_time_2400",
    "cause_fields_populated",
    "cause_fields_populated_below_15_min",
)


@dataclass
class DayQuality:
    day: str
    rows_read: int = 0
    rows_included: int = 0
    rows_excluded: int = 0
    cancelled: int = 0
    diverted: int = 0
    excluded_with_tail: int = 0  # excluded rows that carry a tail number: the adapter takes them as chain breaks
    notes: Counter[str] = field(default_factory=Counter)

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "rows_read": self.rows_read,
            "rows_included": self.rows_included,
            "rows_excluded": self.rows_excluded,
            "cancelled": self.cancelled,
            "diverted": self.diverted,
            "excluded_with_tail": self.excluded_with_tail,
            "notes": {k: self.notes.get(k, 0) for k in NOTE_KEYS},
        }


@dataclass
class QualityReport:
    days: dict[str, DayQuality] = field(default_factory=dict)
    excluded_by_reason: Counter[str] = field(default_factory=Counter)
    missing_airports: dict[str, Counter[str]] = field(default_factory=dict)
    zone_overrides: dict[str, Counter[str]] = field(default_factory=dict)
    zone_override_info: dict[str, tuple[str, str]] = field(default_factory=dict)  # code -> (zone, source note)
    non_whole_hour_airports: set[str] = field(default_factory=set)
    duplicate_flight_ids: dict[str, list[str]] = field(default_factory=dict)  # day -> ids that occur more than once
    tails_with_several_airlines: dict[str, list[str]] = field(default_factory=dict)  # day -> tails
    requested_days_without_rows: list[str] = field(default_factory=list)
    raw_files: list[dict[str, Any]] = field(default_factory=list)

    def day(self, name: str) -> DayQuality:
        return self.days.setdefault(name, DayQuality(name))

    def note_missing_airport(self, code: str, role: str) -> None:
        self.missing_airports.setdefault(code, Counter())[role] += 1

    def note_zone_override(self, code: str, zone: str, source_note: str, role: str) -> None:
        self.zone_overrides.setdefault(code, Counter())[role] += 1
        self.zone_override_info[code] = (zone, source_note)

    @property
    def adapter_ready(self) -> bool:
        """False while any day has a condition that makes the adapter refuse the whole day."""
        return not (self.duplicate_flight_ids or self.tails_with_several_airlines or self.requested_days_without_rows)

    def to_dict(self) -> dict[str, Any]:
        airports = {
            code: {
                "rows_as_origin": c.get("origin", 0),
                "rows_as_dest": c.get("dest", 0),
                "rows": c.get("rows", 0),  # distinct rows that use the code in either role
            }
            for code, c in sorted(self.missing_airports.items())
        }
        return {
            "raw_files": sorted(self.raw_files, key=lambda f: f["name"]),
            "totals": {
                "rows_read": sum(d.rows_read for d in self.days.values()),
                "rows_included": sum(d.rows_included for d in self.days.values()),
                "rows_excluded": sum(d.rows_excluded for d in self.days.values()),
            },
            "excluded_by_reason": {r: self.excluded_by_reason.get(r, 0) for r in REASONS},
            "excluded_rows_with_tail": {
                "total": sum(d.excluded_with_tail for d in self.days.values()),
                "note": "Pass these rows to the adapter (excluded_df). They break their tail's chain with the reason excluded_row.",
                "by_day": {k: self.days[k].excluded_with_tail for k in sorted(self.days) if self.days[k].excluded_with_tail},
            },
            "airports_missing_from_airportsdata": airports,
            "zone_override_applied": {
                code: {
                    "zone": self.zone_override_info[code][0],
                    "source_note": self.zone_override_info[code][1],
                    "rows_as_origin": c.get("origin", 0),
                    "rows_as_dest": c.get("dest", 0),
                    "rows": c.get("rows", 0),  # distinct rows that use the code in either role
                }
                for code, c in sorted(self.zone_overrides.items())
            },
            "airports_with_non_whole_hour_offset": sorted(self.non_whole_hour_airports),
            "adapter_ready": self.adapter_ready,
            "adapter_blockers": {
                "duplicate_flight_ids": {d: v[:20] for d, v in sorted(self.duplicate_flight_ids.items())},
                "tails_with_several_airlines": {d: v[:20] for d, v in sorted(self.tails_with_several_airlines.items())},
                "requested_days_without_rows": sorted(self.requested_days_without_rows),
            },
            "rules": {
                "actual_time_date": (
                    "An actual departure or arrival hhmm is placed on the local date (the day before, of, or after "
                    "the expected instant) that lands nearest scheduled time plus the reported delay minutes."
                ),
                "scheduled_arrival": "scheduled departure UTC plus CRSElapsedTime",
                "2400": "midnight at the end of the date (00:00 the next day)",
                "diverted_arrival": "actual_arr_utc is null for diverted flights; the arrival airport is not the destination",
                "cancelled_times": "actual_dep_utc and actual_arr_utc are null for cancelled flights",
                "delay_cause_fields": "kept unchanged; BTS fills them only for flights arriving 15 or more minutes late",
                "bts_columns": "kept as the raw text of the file; blank becomes null",
                "zone_override": (
                    "A zone override is used only for an airport code with no airportsdata entry. Rows that use one "
                    "are counted under zone_override_applied. They are not exclusions."
                ),
            },
            "days": [self.days[k].to_dict() for k in sorted(self.days)],
        }


def report_json(report: QualityReport) -> bytes:
    return (json.dumps(report.to_dict(), sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
