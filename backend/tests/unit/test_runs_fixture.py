"""Ground-stop and no-ground-stop runs on the hand-built aviation fixture (task 7.2, requirement 6.1).

The expected values were computed by hand and approved before they were written here.

Window: a ground stop [12:30Z, 15:00Z) = epochs [1673440200, 1673449200) on JFK, ORD, and LAX.
T0 is the stop start. Spacing is 5 min at JFK and ORD (12 per hour) and 10 min at LAX (6 per hour).
Fixed: F1 (AA0101) departed 11:10Z and F13 (DL0602) departed 11:30Z, in both runs.

Working, in minutes of the UTC day (T0 = 750, stop end = 900):
  F12 DL0601 JFK, scheduled 720: requests at T0 with its true key. Outage: blocked to 900, granted 900.
      No outage: granted 750.
  F4 AA0201 ORD, scheduled 780: outage 900, no outage 780.
  F8 DL0401 LAX, scheduled 840: outage 900, no outage 840.
  F2 AA0102 ORD, scheduled 900: F1 ends 670 + 150 = 820, plus the 45 min turnaround is 865, so ready 900.
      Outage: the stop ends and F2 is requested at 900, but F4 has the lower key (780 < 900), so F2 is
      granted at 905. No outage: 900.
  F3 AA0103 LAX, scheduled 1200: waits on F2. Outage: F2 ends 905 + 270 = 1175, plus 45 = 1220.
      No outage: 900 + 270 + 45 = 1215.
  F9 960, F11 1020, F5 1080: requested after the stop with free slots. F7 and F15 are both ready at 1200
      on ORD; by id AA0302 sorts before DL0702, so F7 starts 1200 and F15 starts 1205, in both runs.
M per flight (minutes): F12 150, F4 120, F8 60, F2 5, F3 5, all others 0. Total 340 min = 20400 s.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eventweft.domains.aviation import AdapterParams, build
from eventweft.domains.aviation.buckets import AirportHour, airport_hour_buckets
from eventweft.engine import ENGINE_VERSION, ChainStatus, RunResult
from eventweft.runs.execute import execute_run, verify_reproducible
from eventweft.runs.records import Base, ModelParameter, RunRecord, add_model_parameter
from eventweft.runs.scenarios import create_outage_pair, effective_shocks
from eventweft.runs.serialization import model_from_documents
from eventweft.runs.store import ArtifactStore
from eventweft.validation.modelled_effect import effect_by_bucket, effect_per_activity

pytestmark = pytest.mark.runs

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "aviation" / "bts_day_fixture_normalized.csv"
MIDNIGHT = 1673395200  # 2023-01-11T00:00Z
STOP_START, STOP_END = 1673440200, 1673449200  # 12:30Z and 15:00Z
NOW = datetime(2023, 1, 11, 12, 0, tzinfo=UTC)
PARAMS = AdapterParams(
    t0_utc=datetime(2023, 1, 11, 12, 30, tzinfo=UTC),
    departure_rate_per_hour={"JFK": 12, "ORD": 12, "LAX": 6},
    min_turnaround_s={"AA": 2700, "DL": 2400},
    rate_classification="assumed",
)


def z(hhmm: str) -> int:
    """Epoch seconds of a UTC clock time on 2023-01-11."""
    return MIDNIGHT + 3600 * int(hhmm[:2]) + 60 * int(hhmm[3:])


# airline+number: (baseline start, outage start, M in seconds)
EXPECTED = {
    "AA0101": ("11:10", "11:10", 0),  # fixed
    "DL0602": ("11:30", "11:30", 0),  # fixed
    "DL0601": ("12:30", "15:00", 9000),
    "AA0201": ("13:00", "15:00", 7200),
    "DL0401": ("14:00", "15:00", 3600),
    "AA0102": ("15:00", "15:05", 300),
    "DL0402": ("16:00", "16:00", 0),
    "DL0502": ("17:00", "17:00", 0),
    "AA0202": ("18:00", "18:00", 0),
    "AA0302": ("20:00", "20:00", 0),
    "DL0702": ("20:05", "20:05", 0),
    "AA0103": ("20:15", "20:20", 300),
}  # fmt: skip

# (airport, local hour index k): (UTC hour, M in seconds)
EXPECTED_BUCKETS = {
    ("JFK", 6): ("11:00", 0),
    ("JFK", 7): ("12:00", 9000),
    ("JFK", 11): ("16:00", 0),
    ("JFK", 12): ("17:00", 0),
    ("ORD", 5): ("11:00", 0),
    ("ORD", 7): ("13:00", 7200),
    ("ORD", 9): ("15:00", 300),
    ("ORD", 14): ("20:00", 0),
    ("LAX", 6): ("14:00", 3600),
    ("LAX", 10): ("18:00", 0),
    ("LAX", 12): ("20:00", 300),
}
TOTAL_M_SECONDS = 20400


def load() -> pd.DataFrame:
    df = pd.read_csv(FIXTURE, dtype=str, keep_default_na=False)
    for c in ("sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc"):
        df[c] = pd.to_datetime(df[c].replace("", pd.NA), utc=True)
    df["Tail_Number"] = df["Tail_Number"].replace("", pd.NA)
    return df


class Runs:
    def __init__(self, tmp: Path) -> None:
        self.df = load()
        self.out = build(self.df, PARAMS)
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.store = ArtifactStore(tmp / "results")
        self.ids = {n.flight_id.split("-")[1]: n.flight_id for n in self.out.flights}
        resources = [r.id for r in self.out.model.rate_resources]
        self.baseline_s, self.outage_s = create_outage_pair(
            self.session, resource_ids=resources, start=STOP_START, end=STOP_END, created_at=NOW
        )
        self.parameter_ids = self._parameters()
        kwargs = {
            "model": self.out.model,
            "started_at": NOW,
            "model_parameter_ids": self.parameter_ids,
            "limitations": ["fixture parameters are assumed, not calibrated"],
        }
        self.baseline_r = execute_run(self.session, self.store, scenario_id=self.baseline_s.id, **kwargs)  # type: ignore[arg-type]
        self.outage_r = execute_run(self.session, self.store, scenario_id=self.outage_s.id, **kwargs)  # type: ignore[arg-type]
        self.session.commit()

    def _parameters(self) -> list[str]:
        ids = []
        specs = [("t0_utc", "2023-01-11T12:30:00Z", "UTC time", "ground-stop start, the run start")]
        specs += [(f"departure_rate_per_hour.{a}", r, "departures per hour", "fixture value")
                  for a, r in sorted(PARAMS.departure_rate_per_hour.items())]  # fmt: skip
        specs += [(f"min_turnaround_s.{a}", s, "s", "fixture value") for a, s in sorted(PARAMS.min_turnaround_s.items())]
        for name, value, unit, why in specs:
            row = add_model_parameter(
                self.session, name=name, value=value, unit=unit, classification="assumed", method_or_rationale=why
            )
            ids.append(row.id)
        return ids

    def result(self, record: RunRecord) -> RunResult:
        return verify_reproducible(self.store, record)


@pytest.fixture
def runs(tmp_path: Path) -> Runs:
    return Runs(tmp_path)


def start_of(result: RunResult, flight_id: str) -> int:
    return next(a.sim_start for a in result.activities if a.activity_id == flight_id)


def test_ground_stop_window_and_scenarios(runs: Runs) -> None:
    shocks = effective_shocks(runs.session, runs.outage_s.id)
    assert [(s.id, s.resource_id, s.start, s.end) for s in shocks] == [
        ("ground_stop:JFK", "JFK", STOP_START, STOP_END),
        ("ground_stop:LAX", "LAX", STOP_START, STOP_END),
        ("ground_stop:ORD", "ORD", STOP_START, STOP_END),
    ]
    assert runs.out.model.t0 == STOP_START
    assert effective_shocks(runs.session, runs.baseline_s.id) == ()
    assert runs.outage_s.parent_id == runs.baseline_s.id


def test_per_flight_start_times_in_both_runs(runs: Runs) -> None:
    base, outage = runs.result(runs.baseline_r), runs.result(runs.outage_r)
    assert len(base.activities) == len(outage.activities) == 12  # F6, F10, and F14 are removed from both
    for short, (b, o, _m) in EXPECTED.items():
        assert start_of(base, runs.ids[short]) == z(b), f"{short} without the ground stop"
        assert start_of(outage, runs.ids[short]) == z(o), f"{short} with the ground stop"
    assert set(base.removed_activity_ids) == set(outage.removed_activity_ids) == {
        runs.ids["AA0301"], runs.ids["DL0501"], runs.ids["DL0701"]
    }


def test_m_per_flight(runs: Runs) -> None:
    effect = effect_per_activity(runs.result(runs.outage_r), runs.result(runs.baseline_r))
    assert effect == {runs.ids[k]: v[2] for k, v in sorted(EXPECTED.items(), key=lambda kv: runs.ids[kv[0]])}
    assert sum(effect.values()) == TOTAL_M_SECONDS


def test_m_per_airport_hour(runs: Runs) -> None:
    effect = effect_per_activity(runs.result(runs.outage_r), runs.result(runs.baseline_r))
    buckets = airport_hour_buckets(runs.df)
    totals = effect_by_bucket(effect, {i: buckets[i] for i in effect})
    got = {(b.airport, b.k): (b.utc_hour, v) for b, v in totals.items()}
    expected = {
        key: (datetime(2023, 1, 11, int(h[:2]), 0, tzinfo=UTC), v) for key, (h, v) in EXPECTED_BUCKETS.items()
    }
    assert got == expected
    assert len(totals) == 11 and sum(totals.values()) == TOTAL_M_SECONDS
    assert all(isinstance(b, AirportHour) for b in totals)


def test_pre_t0_backlog_cancels_in_m_and_is_equal_in_both_runs(runs: Runs) -> None:
    base, outage = runs.result(runs.baseline_r), runs.result(runs.outage_r)
    backlog = lambda r: {a.activity_id: a.pre_t0_backlog for a in r.activities}  # noqa: E731
    assert backlog(base) == backlog(outage)
    assert backlog(outage)[runs.ids["DL0601"]] == 1800 and sum(backlog(outage).values()) == 1800


def test_delay_components_of_the_affected_flights(runs: Runs) -> None:
    outage = {a.activity_id: a for a in runs.result(runs.outage_r).activities}
    f12 = outage[runs.ids["DL0601"]]
    assert (f12.pre_t0_backlog, f12.outage_hold, f12.capacity_queue) == (1800, 9000, 0)  # [12:30, 15:00) is all hold
    f2 = outage[runs.ids["AA0102"]]
    assert (f2.outage_hold, f2.capacity_queue) == (0, 300)  # the stop ended at its request; F4's key was lower
    f3 = outage[runs.ids["AA0103"]]
    assert f3.chain_status is ChainStatus.FROM_SIMULATED and f3.rotation_wait == 1200  # ready 20:20, scheduled 20:00
    assert f3.sim_start == z("20:20")


def test_both_runs_start_from_the_same_conditions_and_differ_only_in_shocks(runs: Runs) -> None:
    a, b = runs.baseline_r, runs.outage_r
    assert a.initial_conditions_path == b.initial_conditions_path
    pa, pb = dict(a.parameters), dict(b.parameters)
    assert pa.pop("shocks") == [] and len(pb.pop("shocks")) == 3
    assert pa == pb
    assert a.engine_version == b.engine_version == ENGINE_VERSION and a.seed is b.seed is None


def test_run_records_reference_the_assumed_parameters(runs: Runs) -> None:
    rows = runs.session.scalars(select(ModelParameter)).all()
    assert len(rows) == 6 and {r.classification for r in rows} == {"assumed"}
    assert runs.outage_r.parameters["model_parameter_ids"] == sorted(runs.parameter_ids)
    assert runs.outage_r.limitations == ["fixture parameters are assumed, not calibrated"]


def test_the_stored_run_rebuilds_the_adapter_model(runs: Runs) -> None:
    conditions = json.loads(runs.store.read(runs.outage_r.initial_conditions_path))
    model, shocks = model_from_documents(conditions, runs.outage_r.parameters)
    assert model == runs.out.model
    assert shocks == effective_shocks(runs.session, runs.outage_s.id)


def test_same_shock_configuration_gives_zero_m_on_the_fixture(runs: Runs) -> None:
    again = execute_run(
        runs.session, runs.store, scenario_id=runs.outage_s.id, model=runs.out.model, started_at=NOW
    )
    effect = effect_per_activity(runs.result(runs.outage_r), runs.result(again))
    assert set(effect.values()) == {0}
    buckets = airport_hour_buckets(runs.df)
    assert set(effect_by_bucket(effect, {i: buckets[i] for i in effect}).values()) == {0}
