"""BTS local-time conversion and airport zones (task 9.2; requirements 3.2 and 3.3)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from zoneinfo import ZoneInfo

import airportsdata

from eventweft.ingest import timezones
from eventweft.ingest.timezones import (
    ZONE_OVERRIDES,
    ClockTime,
    TimeParseError,
    airport_timezone,
    has_whole_hour_offset,
    local_to_utc,
    nearest_local_time,
    parse_hhmm,
    utc_offset_seconds,
    utc_to_local_hhmm,
    zone_override_applied,
)

pytestmark = pytest.mark.ingest

JAN_11 = date(2023, 1, 11)


def z(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0000", ClockTime(0, 0, 0)),
        ("0600", ClockTime(6, 0, 0)),
        ("600", ClockTime(6, 0, 0)),  # BTS files are padded, but an unpadded value means the same
        ("5", ClockTime(0, 5, 0)),
        ("2359", ClockTime(23, 59, 0)),
        ("2400", ClockTime(0, 0, 1)),  # midnight at the end of the date
        (" 1530 ", ClockTime(15, 30, 0)),
    ],
)
def test_parse_hhmm_accepts_valid_values(text: str, expected: ClockTime) -> None:
    assert parse_hhmm(text) == expected


@pytest.mark.parametrize("text", ["", " ", "2401", "2460", "2500", "1260", "12:30", "abcd", "-100", "12345", "1.5", "24.00"])
def test_parse_hhmm_rejects_invalid_values(text: str) -> None:
    with pytest.raises(TimeParseError):
        parse_hhmm(text)


def test_only_2400_is_a_next_day_value() -> None:
    assert parse_hhmm("2400").is_2400 and not parse_hhmm("0000").is_2400


# --- airports ------------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("code", "zone"),
    [("JFK", "America/New_York"), ("ORD", "America/Chicago"), ("LAX", "America/Los_Angeles"),
     ("HNL", "Pacific/Honolulu"), ("ANC", "America/Anchorage"), ("jfk", "America/New_York"), (" ORD ", "America/Chicago")],
)  # fmt: skip
def test_airport_timezone_lookup(code: str, zone: str) -> None:
    assert airport_timezone(code) == zone


@pytest.mark.parametrize("code", ["ZZZ", "", "  ", "TOOLONG"])
def test_an_unknown_airport_gives_none_not_a_guess(code: str) -> None:
    assert airport_timezone(code) is None


# --- local to UTC --------------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("zone", "hhmm", "expected"),
    [
        ("America/New_York", "0600", z(2023, 1, 11, 11)),  # EST, UTC-5
        ("America/Chicago", "0900", z(2023, 1, 11, 15)),  # CST, UTC-6
        ("America/Los_Angeles", "1200", z(2023, 1, 11, 20)),  # PST, UTC-8
        ("Pacific/Honolulu", "0700", z(2023, 1, 11, 17)),  # HST, UTC-10
        ("America/New_York", "0000", z(2023, 1, 11, 5)),
    ],
)
def test_local_to_utc(zone: str, hhmm: str, expected: datetime) -> None:
    assert local_to_utc(JAN_11, hhmm, zone) == expected


def test_2400_is_midnight_at_the_end_of_the_date() -> None:
    assert local_to_utc(JAN_11, "2400", "America/New_York") == z(2023, 1, 12, 5)
    assert local_to_utc(JAN_11, "2400", "America/New_York") == local_to_utc(date(2023, 1, 12), "0000", "America/New_York")


def test_a_time_late_in_the_local_day_lands_on_the_next_utc_day() -> None:
    assert local_to_utc(JAN_11, "2330", "America/Los_Angeles") == z(2023, 1, 12, 7, 30)
    assert local_to_utc(JAN_11, "2000", "America/New_York") == z(2023, 1, 12, 1)  # the fixture's LAX to JFK arrival


def test_results_are_timezone_aware_utc() -> None:
    result = local_to_utc(JAN_11, "1234", "America/Denver")
    assert result.tzinfo is UTC and result.utcoffset() == timedelta(0)


def test_nonexistent_and_ambiguous_local_times_resolve_to_the_earlier_reading() -> None:
    # 2023-03-12 02:30 does not exist in New York (clocks jump 02:00 to 03:00); fold=0 uses the pre-change offset, EST.
    assert local_to_utc(date(2023, 3, 12), "0230", "America/New_York") == z(2023, 3, 12, 7, 30)
    # 2023-11-05 01:30 happens twice; fold=0 is the first, EDT (UTC-4).
    assert local_to_utc(date(2023, 11, 5), "0130", "America/New_York") == z(2023, 11, 5, 5, 30)


# --- the date of an actual time -----------------------------------------------------------------------

def test_a_departure_delayed_past_midnight_lands_on_the_next_local_date() -> None:
    scheduled = local_to_utc(JAN_11, "2330", "America/New_York")  # 04:30Z on Jan 12
    expected = scheduled + timedelta(minutes=45)
    actual, local_day = nearest_local_time("0015", "America/New_York", expected)
    assert actual == z(2023, 1, 12, 5, 15) and local_day == date(2023, 1, 12)


def test_a_departure_early_across_midnight_lands_on_the_previous_local_date() -> None:
    scheduled = local_to_utc(JAN_11, "0005", "America/New_York")  # 05:05Z
    actual, local_day = nearest_local_time("2355", "America/New_York", scheduled)
    assert actual == z(2023, 1, 11, 4, 55) and local_day == date(2023, 1, 10)


def test_a_same_day_time_keeps_the_flight_date() -> None:
    scheduled = local_to_utc(JAN_11, "0600", "America/New_York")
    actual, local_day = nearest_local_time("0610", "America/New_York", scheduled + timedelta(minutes=10))
    assert actual == z(2023, 1, 11, 11, 10) and local_day == JAN_11


def test_a_very_long_delay_uses_the_reported_delay_to_pick_the_date() -> None:
    scheduled = local_to_utc(JAN_11, "0600", "America/New_York")  # 11:00Z
    expected = scheduled + timedelta(minutes=1200)  # a 20 hour delay: 07:00Z on Jan 12
    actual, local_day = nearest_local_time("0200", "America/New_York", expected)
    assert actual == z(2023, 1, 12, 7) and local_day == date(2023, 1, 12)


def test_an_arrival_after_a_cross_country_flight_uses_the_destination_zone() -> None:
    expected = z(2023, 1, 12, 1)  # scheduled arrival 20:00 EST on Jan 11
    actual, local_day = nearest_local_time("2000", "America/New_York", expected)
    assert actual == expected and local_day == JAN_11


def test_nearest_local_time_needs_an_aware_expected_time() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        nearest_local_time("0600", "America/New_York", datetime(2023, 1, 11, 11))


# --- display and offsets ------------------------------------------------------------------------------------

def test_utc_to_local_hhmm_round_trips_and_never_returns_2400() -> None:
    moment = local_to_utc(JAN_11, "1845", "America/Chicago")
    assert utc_to_local_hhmm(moment, "America/Chicago") == "1845"
    assert utc_to_local_hhmm(local_to_utc(JAN_11, "2400", "America/Chicago"), "America/Chicago") == "0000"


@pytest.mark.parametrize(
    ("zone", "whole"),
    [("America/New_York", True), ("Pacific/Honolulu", True), ("Asia/Kolkata", False),
     ("Australia/Adelaide", False), ("Asia/Kathmandu", False)],
)  # fmt: skip
def test_whole_hour_offsets(zone: str, whole: bool) -> None:
    assert has_whole_hour_offset(zone, JAN_11) is whole


def test_utc_offset_seconds() -> None:
    assert utc_offset_seconds("America/New_York", JAN_11) == -5 * 3600
    assert utc_offset_seconds("America/New_York", date(2023, 7, 11)) == -4 * 3600
    assert utc_offset_seconds("Asia/Kolkata", JAN_11) == 19800

# --- the zone override table ----------------------------------------------------------------------------

def test_the_override_table_is_documented_and_valid() -> None:
    assert set(ZONE_OVERRIDES) == {"PBI"}
    for code, override in ZONE_OVERRIDES.items():
        assert code == code.upper() and len(code) == 3
        assert ZoneInfo(override.zone)  # a real IANA zone
        assert override.source_note.strip() and "\n" not in override.source_note  # one line
    assert ZONE_OVERRIDES["PBI"].zone == "America/New_York"
    assert "West Palm Beach, Florida" in ZONE_OVERRIDES["PBI"].source_note


def test_the_override_table_places_pbi_for_the_network() -> None:
    from eventweft.ingest.timezones import airport_location, airport_location_source

    assert airport_location("PBI") == (26.6832, -80.0956)
    assert airport_location_source("PBI") == ("override", "FAA airport data: Palm Beach International, West Palm Beach, Florida.")
    lat, lon = airport_location("ATL")  # type: ignore[misc]
    assert round(lat, 2) == 33.64 and round(lon, 2) == -84.43
    assert airport_location_source("ATL") == ("airportsdata", None)
    assert airport_location("ZZZ") is None and airport_location_source("ZZZ") is None


def test_the_override_answers_for_a_code_airportsdata_lacks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timezones, "_airports", lambda: {"JFK": {"tz": "America/New_York"}})
    assert airport_timezone("PBI") == "America/New_York" and zone_override_applied("PBI")
    assert airport_timezone(" pbi ") == "America/New_York" and zone_override_applied("pbi")


def test_an_airportsdata_entry_always_wins_over_the_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timezones, "_airports", lambda: {"PBI": {"tz": "America/Chicago"}})
    assert airport_timezone("PBI") == "America/Chicago"
    assert not zone_override_applied("PBI")


def test_an_airportsdata_entry_with_no_zone_is_unknown_not_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timezones, "_airports", lambda: {"PBI": {"tz": ""}})
    assert airport_timezone("PBI") is None
    assert not zone_override_applied("PBI")


def test_a_code_in_neither_place_stays_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timezones, "_airports", lambda: {})
    assert airport_timezone("ZZZ") is None and not zone_override_applied("ZZZ")


def test_the_override_is_never_used_for_a_code_airportsdata_knows() -> None:
    known = airportsdata.load("IATA")
    assert known  # the real table
    for code, record in known.items():
        assert not zone_override_applied(code), code
        assert airport_timezone(code) == (record.get("tz") or None), code
