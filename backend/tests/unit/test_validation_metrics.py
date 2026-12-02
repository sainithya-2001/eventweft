"""Hand-computed fixtures for M, D, E, R (design 8.1, tasks 12.1 and 12.1a) and the summary metrics (8.2, task 12.2).

Two hours, H12 and H13 (UTC, 2023-01-11). Delays are in seconds, so 600 s is 10 minutes.

Incident day, H12:
  AAA k=7: f1 delay 10 min, f2 delay 30 min, f3 cancelled.       sched 3, cancelled 1, operated 2, eligible 2, X = 40
  BBB k=6: g1 delay 60 min.                                        sched 1, eligible 1, X = 60
  Modelled (baseline -> outage): f1 5 -> 15 min, f2 0 -> 20 min, g1 10 -> 10 min.
Control day C1, H12:
  AAA k=7: two flights, 0 and 20 min.                              sched 2, X = 20
  BBB k=6: four flights, 10 min each.                              sched 4, X = 40
Control day C2, H12:
  AAA k=7: one flight, 5 min.                                      sched 1, X = 5
  BBB k=6: no flight.                                              sched 0
H13:
  Incident CCC k=3: one flight, 2 min, modelled 0 -> 0.            sched 1, X = 2
  C1 DDD k=2: flights of 10 and 0 min.                             sched 2, X = 10
  C2 DDD k=2: one flight of 20 min.                                sched 1, X = 20
"""
from __future__ import annotations

from datetime import UTC, datetime
from fractions import Fraction as Fr

import pytest

from eventweft.validation.cohorts import Cohort, CohortError, classify
from eventweft.validation.metrics import (
    Flight,
    Metrics,
    MetricsError,
    Modelled,
    Validation,
    tabulate,
)
from eventweft.validation.summary import peak_hour, recovery_hour, summarize, window_hours

pytestmark = pytest.mark.validation

H12 = datetime(2023, 1, 11, 12, tzinfo=UTC)
H13 = datetime(2023, 1, 11, 13, tzinfo=UTC)
H14 = datetime(2023, 1, 11, 14, tzinfo=UTC)
MIN_RAW, MIN_NORM = Fr(50), Fr(10)


def fl(fid: str, airport: str, k: int, hour: datetime, delay_min: int | None, *, cancelled: bool = False,
       diverted: bool = False, unknown: bool = False, mod: tuple[int, int] | None = None) -> Flight:  # fmt: skip
    modelled = None
    if mod is not None:
        modelled = Modelled(mod[0] * 60, mod[1] * 60)
    return Flight(fid, airport, k, hour, cancelled, diverted, None if delay_min is None else delay_min * 60,
                  unknown, modelled)  # fmt: skip


def incident_flights() -> list[Flight]:
    return [
        fl("f1", "AAA", 7, H12, 10, mod=(5, 15)),
        fl("f2", "AAA", 7, H12, 30, mod=(0, 20)),
        fl("f3", "AAA", 7, H12, None, cancelled=True),
        fl("g1", "BBB", 6, H12, 60, mod=(10, 10)),
        fl("c1", "CCC", 3, H13, 2, mod=(0, 0)),
    ]


def c1_flights() -> list[Flight]:
    return [
        fl("a1", "AAA", 7, H12, 0), fl("a2", "AAA", 7, H12, 20),
        *[fl(f"b{i}", "BBB", 6, H12, 10) for i in range(1, 5)],
        fl("d1", "DDD", 2, H13, 10), fl("d2", "DDD", 2, H13, 0),
    ]  # fmt: skip


def c2_flights() -> list[Flight]:
    return [fl("a3", "AAA", 7, H12, 5), fl("d3", "DDD", 2, H13, 20)]


def build(*, exclude_unknown: bool = False, inc: list[Flight] | None = None, c1: list[Flight] | None = None) -> Validation:
    inc = incident_flights() if inc is None else inc
    c1 = c1_flights() if c1 is None else c1
    c2 = c2_flights()
    hour_of = {f.key: f.hour for f in [*inc, *c1, *c2]}
    return Validation(
        tabulate(inc, exclude_position_unknown=exclude_unknown, incident=True),
        {
            "C1": tabulate(c1, exclude_position_unknown=exclude_unknown),
            "C2": tabulate(c2, exclude_position_unknown=exclude_unknown),
        },
        hour_of, MIN_RAW, MIN_NORM,
    )  # fmt: skip


# --- 12.1: M, D, E, R, percentage error --------------------------------------------------------------------------

def test_the_network_hour_by_hand() -> None:
    m = build().network_hour(H12)
    assert m.x_obs == 100 and m.incident.scheduled == 4
    assert m.control_x == {"C1": 60, "C2": 5} and m.control_mean == Fr(65, 2)  # (60 + 5) / 2
    assert (m.control_min, m.control_max) == (5, 60)
    assert m.d_raw == Fr(135, 2)  # 100 - 32.5
    assert m.m_raw == 30  # (15-5) + (20-0) + (10-10) = 30 minutes
    assert m.e_raw == Fr(-75, 2) and m.r_raw == Fr(75, 2)  # E = M - D, R = D - M
    assert m.pct_raw == Fr(-5, 9)  # E / D with |D| = 67.5 > 50
    assert m.x_mod_base == 15 and m.x_mod_outage == 45
    assert m.x_mod_outage - m.x_mod_base == m.m_raw


def test_the_normalized_network_hour_is_a_mean_of_per_day_ratios() -> None:
    m = build().network_hour(H12)
    assert m.r_obs == 25  # 100 / 4
    assert m.control_r == {"C1": 10, "C2": 5}  # 60/6 and 5/1
    assert m.control_r_mean == Fr(15, 2)  # (10 + 5) / 2, not 65/7
    assert m.control_r_mean != Fr(65, 7)  # the ratio of sums is a different number
    assert (m.control_r_min, m.control_r_max) == (5, 10)
    assert m.d_norm == Fr(35, 2)  # 25 - 7.5
    assert m.d_norm != 25 - Fr(65, 7)


def test_m_norm_is_m_raw_over_n_sched() -> None:
    v = build()
    m = v.network_hour(H12)
    assert m.m_norm == Fr(15, 2) and m.m_norm == m.m_raw / 4  # N_sched is 4, the cancelled flight included
    for key in v.keys:
        a = v.airport_hour(key)
        if a.incident.scheduled:
            assert a.m_norm == a.m_raw / a.incident.scheduled
        else:
            assert a.m_norm is None
    assert v.airport_hour(("AAA", 7)).m_norm == 10  # 30 / 3


def test_normalized_errors_and_the_percentage_minimum() -> None:
    m = build().network_hour(H12)
    assert m.e_norm == -10 and m.r_norm == 10
    assert m.pct_norm == Fr(-4, 7)  # -10 / 17.5, and 17.5 > 10


def test_airport_hours_by_hand() -> None:
    v = build()
    aaa, bbb = v.airport_hour(("AAA", 7)), v.airport_hour(("BBB", 6))
    assert aaa.d_raw == Fr(55, 2) and aaa.m_raw == 30 and aaa.pct_raw is None  # |27.5| <= 50
    assert aaa.control_r_mean == Fr(15, 2) and aaa.d_norm == Fr(35, 6)  # 40/3 - 7.5
    assert aaa.pct_norm is None  # 5.83 <= 10
    assert bbb.d_raw == 40  # 60 - (40 + 0) / 2: the day with no BBB departure contributes 0
    assert bbb.control_r == {"C1": 10} and bbb.d_norm == 50  # only the day with departures enters the ratio mean
    assert bbb.e_raw == -40 and bbb.e_norm == -50 and bbb.pct_norm == -1 and bbb.pct_raw is None


def test_a_pooled_aggregate_differs_from_the_mean_of_airport_hour_ratios() -> None:
    v = build()
    pooled = v.network_hour(H12).d_norm
    per_airport = [v.airport_hour(k).d_norm for k in (("AAA", 7), ("BBB", 6))]
    assert pooled == Fr(35, 2)
    assert sum(per_airport, Fr(0)) / 2 == Fr(335, 12)  # (35/6 + 50) / 2
    assert pooled != sum(per_airport, Fr(0)) / 2


def test_raw_values_add_across_airport_hours() -> None:
    v = build()
    parts = [v.airport_hour(k) for k in (("AAA", 7), ("BBB", 6))]
    net = v.network_hour(H12)
    assert sum((p.d_raw for p in parts), Fr(0)) == net.d_raw
    assert sum((p.m_raw for p in parts), Fr(0)) == net.m_raw


def test_a_control_day_with_no_departures_contributes_zero_to_raw_and_nothing_to_the_ratio() -> None:
    v = build()
    b = v.airport_hour(("BBB", 6))
    assert b.controls["C2"] == Cohort() and b.control_x["C2"] == 0
    assert b.control_mean == 20 and (b.control_min, b.control_max) == (0, 40)
    assert "C2" not in b.control_r


def test_undefined_values_are_none_not_zero() -> None:
    v = build()
    ccc = v.airport_hour(("CCC", 3))  # no control departure at all
    assert ccc.control_x == {"C1": 0, "C2": 0} and ccc.d_raw == 2
    assert ccc.control_r == {} and ccc.control_r_mean is None and ccc.d_norm is None
    assert ccc.e_norm is None and ccc.r_norm is None and ccc.pct_norm is None
    assert ccc.r_obs == 2 and ccc.m_norm == 0
    ddd = v.airport_hour(("DDD", 2))  # no incident departure
    assert ddd.incident == Cohort() and ddd.r_obs is None and ddd.d_norm is None and ddd.m_norm is None
    assert ddd.d_raw == -15 and ddd.m_raw == 0 and ddd.e_norm is None and ddd.pct_norm is None


def test_a_cancelled_flight_changes_only_the_denominator() -> None:
    with_cancel = tabulate(incident_flights(), incident=True)[("AAA", 7)]
    without = tabulate([f for f in incident_flights() if f.flight_id != "f3"], incident=True)[("AAA", 7)]
    assert (with_cancel.x_obs_s, with_cancel.x_base_s, with_cancel.x_outage_s) == (without.x_obs_s, without.x_base_s, without.x_outage_s)
    assert with_cancel.cohort.scheduled == without.cohort.scheduled + 1
    assert with_cancel.cohort.cancelled == 1 and without.cohort.cancelled == 0
    assert with_cancel.cohort.eligible == without.cohort.eligible


# --- 12.1a: cohort counts and eligibility ----------------------------------------------------------------------

def test_one_flight_of_each_kind() -> None:
    assert classify(cancelled=True, diverted=False, has_valid_delay=False) == Cohort(1, 1, 0, 0, 0, 0)
    assert classify(cancelled=True, diverted=False, has_valid_delay=True) == Cohort(1, 1, 0, 0, 0, 0)  # a delay on a cancelled flight is ignored
    assert classify(cancelled=False, diverted=True, has_valid_delay=True) == Cohort(1, 0, 1, 1, 0, 0)
    assert classify(cancelled=False, diverted=False, has_valid_delay=False) == Cohort(1, 0, 1, 0, 1, 0)
    assert classify(cancelled=False, diverted=False, has_valid_delay=True) == Cohort(1, 0, 1, 0, 0, 1)
    with pytest.raises(CohortError):
        classify(cancelled=True, diverted=True, has_valid_delay=False)


def test_the_identities_are_enforced() -> None:
    with pytest.raises(CohortError):
        Cohort(scheduled=3, cancelled=1, operated=1)
    with pytest.raises(CohortError):
        Cohort(scheduled=2, operated=2, diverted=1, missing=1, eligible=1)
    with pytest.raises(CohortError):
        Cohort(scheduled=-1, cancelled=-1)


def test_cancelled_diverted_and_missing_flights_never_enter_a_numerator() -> None:
    flights = [
        fl("e1", "AAA", 1, H12, 10, mod=(0, 10)),
        fl("x1", "AAA", 1, H12, 99, cancelled=True),  # a stray delay on a cancelled flight
        fl("d1", "AAA", 1, H12, 40, diverted=True),
        fl("m1", "AAA", 1, H12, None),  # operated, not diverted, no valid delay
    ]
    cell = tabulate(flights, incident=True)[("AAA", 1)]
    assert cell.cohort == Cohort(scheduled=4, cancelled=1, operated=3, diverted=1, missing=1, eligible=1)
    assert cell.x_obs_s == 600 and cell.x_outage_s == 600 and cell.x_base_s == 0  # the eligible flight alone
    assert cell.cohort.scheduled == cell.cohort.cancelled + cell.cohort.operated
    assert cell.cohort.operated == cell.cohort.diverted + cell.cohort.missing + cell.cohort.eligible


def test_every_metric_carries_the_six_counts_and_they_add_up() -> None:
    v = build()
    net = v.network_hour(H12)
    assert net.incident.as_list() == [4, 1, 3, 0, 0, 3]
    assert net.controls["C1"].as_list() == [6, 0, 6, 0, 0, 6] and net.controls["C2"].as_list() == [1, 0, 1, 0, 0, 1]
    total = sum((v.airport_hour(k).incident for k in v.keys), Cohort())
    assert total == v.metrics(v.keys).incident == Cohort(scheduled=5, cancelled=1, operated=4, diverted=0, missing=0, eligible=4)


def test_the_same_flights_are_used_on_both_sides() -> None:
    with pytest.raises(MetricsError, match="no modelled delay"):
        tabulate([fl("f", "AAA", 1, H12, 10)], incident=True)
    with pytest.raises(MetricsError, match="not eligible"):
        tabulate([fl("f", "AAA", 1, H12, None, cancelled=True, mod=(0, 0))], incident=True)
    with pytest.raises(MetricsError, match="control-day"):
        tabulate([fl("f", "AAA", 1, H12, 10, mod=(0, 0))])


def test_a_negative_delay_must_be_clipped_before_it_gets_here() -> None:
    with pytest.raises(MetricsError, match="clipped"):
        tabulate([fl("f", "AAA", 1, H12, -5)])


# --- 12.2: position-unknown variant, window totals, peak and recovery ---------------------------------------

def test_position_unknown_variant_changes_numerators_and_not_denominators() -> None:
    inc = incident_flights()
    inc[1] = Flight("f2", "AAA", 7, H12, False, False, 1800, True, Modelled(0, 1200))
    c1 = c1_flights()
    c1[1] = Flight("a2", "AAA", 7, H12, False, False, 1200, True, None)
    m = build(exclude_unknown=True, inc=inc, c1=c1).network_hour(H12)
    assert m.incident.scheduled == 4 and m.incident.eligible == 3  # counts do not change
    assert m.removed_incident == 1 and m.removed_controls == {"C1": 1, "C2": 0}
    assert m.x_obs == 70  # 100 - 30
    assert m.m_raw == 10  # f2's effect (20 min) is removed too
    assert m.control_x == {"C1": 40, "C2": 5} and m.control_mean == Fr(45, 2)
    assert m.d_raw == Fr(95, 2)  # 70 - 22.5
    assert m.control_r == {"C1": Fr(20, 3), "C2": 5} and m.control_r_mean == Fr(35, 6)
    assert m.d_norm == Fr(35, 3)  # 70/4 - 35/6
    assert m.m_norm == Fr(5, 2)


def test_the_included_variant_ignores_the_flag() -> None:
    inc = incident_flights()
    inc[0] = Flight("f1", "AAA", 7, H12, False, False, 600, True, Modelled(300, 900))
    assert build(inc=inc).network_hour(H12) == build().network_hour(H12)


def test_window_total_adds_raw_and_pools_the_ratio() -> None:
    v = build()
    s = summarize(v, H12, H14, H12, Fr(4), Fr(1))
    t = s.total
    assert t.incident.as_list() == [5, 1, 4, 0, 0, 4]
    assert t.d_raw == Fr(109, 2)  # 67.5 + (2 - 15)
    assert t.d_raw == v.network_hour(H12).d_raw + v.network_hour(H13).d_raw
    assert t.m_raw == 30 and t.m_norm == 6  # 30 / 5
    assert t.control_r == {"C1": Fr(35, 4), "C2": Fr(25, 2)}  # 70/8 and 25/2
    assert t.d_norm == Fr(391, 40)  # 102/5 - (8.75 + 12.5) / 2
    assert t.pct_raw == (30 - Fr(109, 2)) / Fr(109, 2)  # |D| = 54.5 > 50


def test_the_hourly_network_series() -> None:
    v = build()
    h13 = v.network_hour(H13)
    assert h13.x_obs == 2 and h13.control_x == {"C1": 10, "C2": 20} and h13.d_raw == -13
    assert h13.control_r == {"C1": 5, "C2": 20} and h13.d_norm == Fr(-21, 2)  # 2 - 12.5


def test_peak_hour_is_the_largest_d_and_the_earliest_on_a_tie() -> None:
    hours = window_hours(H12, datetime(2023, 1, 11, 18, tzinfo=UTC))
    d = dict(zip(hours, [Fr(5), Fr(9), Fr(9), Fr(3), Fr(2), Fr(8)], strict=True))
    assert peak_hour(d, hours) == hours[1]
    assert peak_hour({h: None for h in hours}, hours) is None
    d2 = dict(d)
    d2[hours[0]] = None
    assert peak_hour(d2, hours) == hours[1]
    assert peak_hour({hours[0]: Fr(-3), hours[1]: Fr(-1)}, hours) == hours[1]  # signed, not absolute


def test_recovery_needs_two_consecutive_hours_below_theta_inside_the_window() -> None:
    hours = window_hours(H12, datetime(2023, 1, 11, 18, tzinfo=UTC))  # 12Z .. 17Z
    theta = Fr(4)
    d = dict(zip(hours, [Fr(5), Fr(9), Fr(9), Fr(3), Fr(2), Fr(8)], strict=True))
    assert recovery_hour(d, hours, H12, theta) == hours[3]  # 15Z (3) and 16Z (2)
    only_last = dict(zip(hours, [Fr(5), Fr(9), Fr(9), Fr(9), Fr(9), Fr(1)], strict=True))
    assert recovery_hour(only_last, hours, H12, theta) is None  # 17Z is below, but 18Z is outside the window
    dip = dict(zip(hours, [Fr(5), Fr(1), Fr(9), Fr(9), Fr(2), Fr(1)], strict=True))
    assert recovery_hour(dip, hours, H12, theta) == hours[4]  # a single dip at 13Z is not recovery
    equal = dict(zip(hours, [Fr(4)] * 6, strict=True))
    assert recovery_hour(equal, hours, H12, theta) is None  # strictly below
    assert recovery_hour({**d, hours[4]: None}, hours, H12, theta) is None  # an undefined hour never counts


def test_recovery_starts_at_the_hour_containing_t0() -> None:
    hours = window_hours(H12, datetime(2023, 1, 11, 18, tzinfo=UTC))
    early = dict(zip(hours, [Fr(1), Fr(1), Fr(9), Fr(9), Fr(9), Fr(9)], strict=True))
    assert recovery_hour(early, hours, datetime(2023, 1, 11, 14, 15, tzinfo=UTC), Fr(4)) is None  # 12Z and 13Z are before T0's hour
    assert recovery_hour(early, hours, datetime(2023, 1, 11, 12, 15, tzinfo=UTC), Fr(4)) == hours[0]


def test_summary_reports_peak_and_recovery_for_d_and_for_m() -> None:
    v = build()
    s = summarize(v, H12, H14, H12, Fr(4), Fr(1))
    assert s.peak_d_raw == H12 and s.peak_d_norm == H12  # D = 67.5 then -13
    assert s.peak_m_raw == H12  # M = 30 then 0
    assert s.recovery_d_raw is None  # H14 is outside the window, so no pair of hours exists after H13
    one = summarize(v, H12, H13, H12, Fr(100), Fr(100))
    assert one.recovery_d_raw is None  # one hour in the window cannot hold a pair


def test_a_variant_needs_control_days() -> None:
    with pytest.raises(MetricsError):
        Validation({}, {}, {}, MIN_RAW, MIN_NORM)


def test_metrics_is_a_value() -> None:
    assert isinstance(build().network_hour(H12), Metrics)
