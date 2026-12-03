"""Airport time zones and BTS local-time conversion (design section 4, requirement 3.2 and 3.3).

BTS gives times as local `hhmm` text. `2400` means midnight at the end of the date. This module turns
a local date, an `hhmm` value, and an IANA zone into a timezone-aware UTC datetime. The original
`hhmm` text is never changed here; callers keep it next to the UTC value.

Local times that do not exist (a spring-forward gap) or occur twice (a fall-back overlap) resolve with
`fold=0` (PEP 495), the earlier reading. That cannot happen in the January and February files used for
v0.1, and the choice is fixed here so any other month stays deterministic.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import cast
from zoneinfo import ZoneInfo

import airportsdata

_HHMM = re.compile(r"^\d{1,4}$")


class TimeParseError(ValueError):
    """A BTS time value is not a valid `hhmm`."""


@dataclass(frozen=True)
class ClockTime:
    hour: int
    minute: int
    day_offset: int  # 1 only for 2400

    @property
    def is_2400(self) -> bool:
        return self.day_offset == 1


def parse_hhmm(text: str) -> ClockTime:
    """Parse `hhmm` (zero-padded or not). `2400` is 00:00 on the next day. Anything else out of range raises."""
    value = text.strip()
    if not _HHMM.match(value):
        raise TimeParseError(f"not an hhmm value: {text!r}")
    padded = value.zfill(4)
    hour, minute = int(padded[:2]), int(padded[2:])
    if padded == "2400":
        return ClockTime(0, 0, 1)
    if hour > 23 or minute > 59:
        raise TimeParseError(f"hhmm out of range: {text!r}")
    return ClockTime(hour, minute, 0)


@lru_cache(maxsize=None)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


@lru_cache(maxsize=1)
def _airports() -> dict[str, dict[str, str]]:
    return cast(dict[str, dict[str, str]], airportsdata.load("IATA"))


@dataclass(frozen=True)
class ZoneOverride:
    zone: str  # IANA zone
    source_note: str  # one line saying where the zone comes from
    location: tuple[float, float] | None = None  # (latitude, longitude) in degrees, for drawing the network only
    location_note: str | None = None  # one line saying where the location comes from


# Airports that BTS reports but airportsdata does not list at all. An entry here is used only for a code that has no
# airportsdata entry; it never replaces one. Every use is counted in the data-quality report ("zone override applied").
ZONE_OVERRIDES: dict[str, ZoneOverride] = {
    "PBI": ZoneOverride(
        "America/New_York",
        "FAA/IATA airport location: Palm Beach International, West Palm Beach, Florida (Eastern time).",
        location=(26.6832, -80.0956),
        location_note="FAA airport data: Palm Beach International, West Palm Beach, Florida.",
    ),
}


def _entry(iata: str) -> dict[str, str] | None:
    return _airports().get(iata.strip().upper())


def airport_timezone(iata: str) -> str | None:
    """IANA zone of an airport: airportsdata when it has the code, else the override table, else None.

    An airportsdata entry always wins, even one with an empty zone (that gives None, not the override).
    """
    entry = _entry(iata)
    if entry is not None:
        return entry.get("tz") or None
    override = ZONE_OVERRIDES.get(iata.strip().upper())
    return override.zone if override else None


def airport_location(iata: str) -> tuple[float, float] | None:
    """(latitude, longitude) in degrees: airportsdata when it has the code, else the override table, else None.
    The location is used only to draw the network; no model value depends on it."""
    entry = _entry(iata)
    if entry is None:
        override = ZONE_OVERRIDES.get(iata.strip().upper())
        return override.location if override else None
    try:
        return float(entry["lat"]), float(entry["lon"])
    except (KeyError, TypeError, ValueError):
        return None


def airport_location_source(iata: str) -> tuple[str, str | None] | None:
    """Where `airport_location` answers from: ("airportsdata", None) or ("override", its note); None when it has no answer."""
    if _entry(iata) is not None:
        return ("airportsdata", None) if airport_location(iata) else None
    override = ZONE_OVERRIDES.get(iata.strip().upper())
    return ("override", override.location_note) if override and override.location else None


def zone_override_applied(iata: str) -> bool:
    """True when `airport_timezone` answers from the override table: airportsdata has no entry for the code."""
    return _entry(iata) is None and iata.strip().upper() in ZONE_OVERRIDES


def local_to_utc(day: date, hhmm: str, zone: str) -> datetime:
    """The UTC instant of `hhmm` on local date `day` in `zone`."""
    clock = parse_hhmm(hhmm)
    naive = datetime(day.year, day.month, day.day, clock.hour, clock.minute) + timedelta(days=clock.day_offset)
    return naive.replace(tzinfo=_zone(zone), fold=0).astimezone(UTC)


def nearest_local_time(hhmm: str, zone: str, expected: datetime) -> tuple[datetime, date]:
    """Place `hhmm` on the local date (the day before, of, or after `expected`) that lands nearest `expected`.

    BTS gives actual times without a date. A flight delayed past midnight, or departing early across it,
    has an `hhmm` whose date differs from `FlightDate`. The expected instant (scheduled time plus the
    reported delay) picks the date. Returns the UTC instant and the local date chosen.
    """
    if expected.tzinfo is None:
        raise ValueError("expected must be timezone-aware")
    base = expected.astimezone(_zone(zone)).date()
    best: tuple[timedelta, datetime, date] | None = None
    for offset in (-1, 0, 1):
        day = base + timedelta(days=offset)
        candidate = local_to_utc(day, hhmm, zone)
        gap = abs(candidate - expected)
        if best is None or gap < best[0]:
            best = (gap, candidate, day)
    assert best is not None
    return best[1], best[2]


def utc_to_local_hhmm(moment: datetime, zone: str) -> str:
    """The zero-padded local `hhmm` of a UTC instant. Midnight is `0000`, never `2400`."""
    return moment.astimezone(_zone(zone)).strftime("%H%M")


def utc_offset_seconds(zone: str, day: date) -> int:
    """The zone's UTC offset at local midnight of `day`."""
    offset = datetime(day.year, day.month, day.day, tzinfo=_zone(zone)).utcoffset()
    assert offset is not None
    return int(offset.total_seconds())


def has_whole_hour_offset(zone: str, day: date) -> bool:
    """Airport-hour alignment needs whole-hour offsets (design 8.1); anything else is a data-quality failure."""
    return utc_offset_seconds(zone, day) % 3600 == 0
