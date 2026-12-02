"""Control-day spread (design 8.1), checked against hand computation on a tiny two-day network.

Jan 11, 2023: New York local midnight is 05:00Z, Chicago local midnight is 06:00Z.
Day A: NY 07:00 delay 10 -> 12Z. NY 07:10 delay -5 (clipped to 0) -> 12Z. NY 08:00 cancelled -> 13Z.
       CHI 06:00 delay 30 -> 12Z. CHI 06:00 diverted -> 12Z. CHI 24:00 -> 06Z on Jan 12.
       12Z: 40 minutes over 4 scheduled departures. 13Z: 0 minutes over 1.
Day B: NY 07:00 delay 20 -> 12Z. NY 08:00 delay 6 -> 13Z. 12Z: 20 over 1. 13Z: 6 over 1.
"""
from __future__ import annotations

import math
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from eventweft.validation.control_spread import (
    SpreadError,
    hourly_totals,
    incident_midnight_utc,
    local_hour_index,
    spread_table,
    window_hours,
)

pytestmark = pytest.mark.validation

INCIDENT = date(2023, 1, 11)
NY, CHI = "America/New_York", "America/Chicago"


def frame(rows: list[tuple[str, str, str, str, str]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["origin_tz", "crs_dep_local_raw", "Cancelled", "Diverted", "DepDelayMinutes"])


DAY_A = frame([
    (NY, "0700", "0.00", "0.00", "10.00"),
    (NY, "0710", "0.00", "0.00", "-5.00"),
    (NY, "0800", "1.00", "0.00", ""),
    (CHI, "0600", "0.00", "0.00", "30.00"),
    (CHI, "0600", "0.00", "1.00", "99.00"),
    (CHI, "2400", "0.00", "0.00", "7.00"),
])  # fmt: skip
DAY_B = frame([(NY, "0700", "0.00", "0.00", "20.00"), (NY, "0800", "0.00", "0.00", "6.00")])
WINDOW = window_hours(datetime(2023, 1, 11, 12, tzinfo=UTC), datetime(2023, 1, 11, 15, tzinfo=UTC))


def at(hour: int) -> datetime:
    return datetime(2023, 1, 11, hour, tzinfo=UTC)


def test_hour_index_reads_the_scheduled_local_hour_and_2400_is_24() -> None:
    k = local_hour_index(pd.Series(["0000", "0959", "2359", "2400", "30"]))
    assert list(k) == [0, 9, 23, 24, 0]


def test_a_bad_scheduled_time_is_an_error() -> None:
    with pytest.raises(SpreadError):
        local_hour_index(pd.Series(["2500"]))
    with pytest.raises(SpreadError):
        local_hour_index(pd.Series(["07:00"]))


def test_incident_midnight_in_utc() -> None:
    assert incident_midnight_utc(NY, INCIDENT) == at(5)
    assert incident_midnight_utc(CHI, INCIDENT) == at(6)


def test_a_half_hour_offset_is_a_data_failure() -> None:
    with pytest.raises(SpreadError):
        incident_midnight_utc("Asia/Kolkata", INCIDENT)


def test_hourly_totals_match_the_hand_computation() -> None:
    t = hourly_totals(DAY_A, INCIDENT)
    assert t.loc[pd.Timestamp(at(12)), "minutes"] == 40 and t.loc[pd.Timestamp(at(12)), "n_sched"] == 4
    assert t.loc[pd.Timestamp(at(13)), "minutes"] == 0 and t.loc[pd.Timestamp(at(13)), "n_sched"] == 1  # cancelled: denominator only
    last = pd.Timestamp(datetime(2023, 1, 12, 6, tzinfo=UTC))
    assert t.loc[last, "n_sched"] == 1 and t.loc[last, "minutes"] == 7  # k = 24 maps a day later


def test_every_scheduled_departure_is_counted_once() -> None:
    assert hourly_totals(DAY_A, INCIDENT)["n_sched"].sum() == len(DAY_A)


def test_raw_spread() -> None:
    table = spread_table({"A": hourly_totals(DAY_A, INCIDENT), "B": hourly_totals(DAY_B, INCIDENT)}, WINDOW, "raw")
    row = table.loc[pd.Timestamp(at(12))]
    assert (row["mean"], row["min"], row["max"]) == (30, 20, 40)
    assert math.isclose(row["sd"], math.sqrt(200)) and row["loo_max_dev"] == 20
    row = table.loc[pd.Timestamp(at(13))]
    assert (row["mean"], row["min"], row["max"], row["loo_max_dev"]) == (3, 0, 6, 6)
    assert math.isclose(row["sd"], math.sqrt(18))
    assert table.loc[pd.Timestamp(at(14)), "max"] == 0  # no flights: raw minutes are 0


def test_normalized_spread_pools_within_each_day_first() -> None:
    table = spread_table({"A": hourly_totals(DAY_A, INCIDENT), "B": hourly_totals(DAY_B, INCIDENT)}, WINDOW, "norm")
    row = table.loc[pd.Timestamp(at(12))]
    assert (row["mean"], row["min"], row["max"], row["loo_max_dev"]) == (15, 10, 20, 10)  # 40/4 and 20/1, not 60/5
    assert math.isclose(row["sd"], math.sqrt(50))
    row = table.loc[pd.Timestamp(at(13))]
    assert (row["mean"], row["loo_max_dev"]) == (3, 6)


def test_undefined_is_not_zero_in_the_normalized_spread() -> None:
    table = spread_table({"A": hourly_totals(DAY_A, INCIDENT), "B": hourly_totals(DAY_B, INCIDENT)}, WINDOW, "norm")
    assert table.loc[pd.Timestamp(at(14))].isna().all()  # no scheduled departures in either day


def test_one_control_day_has_no_spread() -> None:
    with pytest.raises(SpreadError):
        spread_table({"A": hourly_totals(DAY_A, INCIDENT)}, WINDOW, "raw")


def test_unknown_metric_is_an_error() -> None:
    both = {"A": hourly_totals(DAY_A, INCIDENT), "B": hourly_totals(DAY_B, INCIDENT)}
    with pytest.raises(SpreadError):
        spread_table(both, WINDOW, "percent")


def test_window_hours() -> None:
    assert WINDOW == [at(12), at(13), at(14)]
    with pytest.raises(SpreadError):
        window_hours(at(13), at(12))
    with pytest.raises(SpreadError):
        window_hours(datetime(2023, 1, 11, 12), at(13))
