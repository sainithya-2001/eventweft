"""Labels of M, D, E, R, observed and the control mean (requirement 10.1, design 9), and the response cache."""
from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, IncidentData, Paths, encode_json
from eventweft.domains.aviation import AdapterParams
from eventweft.api.labels import bare_numbers
from eventweft.api.validation_service import headline, labelled_metrics
from eventweft.validation.export import NORM, RAW

pytestmark = pytest.mark.validation

PINNED = {
    "observed": "observed", "control_mean": "observed", "D": "attributed_data", "M": "attributed_model",
    "E": "residual", "R": "residual", "percentage_error": "residual",
}  # fmt: skip
NAMES = ("total_excess_departure_delay_minutes", "excess_departure_delay_minutes_per_scheduled_departure")


def metrics() -> dict[str, Any]:
    group = {"observed": 10.0, "control_values": {"C1": 2.0}, "control_mean": 2.0, "control_min": 2.0, "control_max": 2.0,
             "D": 8.0, "M": 5.0, "E": -3.0, "R": 3.0, "percentage_error": -0.375, "modelled_baseline": 1.0, "modelled_outage": 6.0}  # fmt: skip
    counts = {"names": ["scheduled", "cancelled", "operated", "diverted", "missing", "eligible"], "incident": [1, 0, 1, 0, 0, 1],
              "controls": {"C1": [1, 0, 1, 0, 0, 1]}, "removed_by_position_variant": {"incident": 0, "controls": {"C1": 0}}}  # fmt: skip
    return {"counts": counts, RAW: dict(group), NORM: dict(group)}


def test_each_value_has_its_pinned_label_in_the_full_metrics() -> None:
    out = labelled_metrics(metrics())
    for name in NAMES:
        assert {k: out[name][k]["label"] for k in PINNED} == PINNED
        assert out[name]["control_values"]["C1"]["label"] == "observed"
        assert out[name]["control_min"]["label"] == out[name]["control_max"]["label"] == "observed"
        assert out[name]["modelled_baseline"]["label"] == out[name]["modelled_outage"]["label"] == "modelled"  # run totals, not M
    assert bare_numbers(out) == []


def test_each_value_has_its_pinned_label_in_the_headline() -> None:
    out = headline(metrics())
    for name in NAMES:
        assert {k: out[name][k]["label"] for k in PINNED} == PINNED
        assert (out[name]["M"]["value"], out[name]["D"]["value"]) == (5.0, 8.0)


# --- the response cache and compression -----------------------------------------------------------------------------

def test_encoded_json_is_compact_and_its_gzip_is_the_same_bytes() -> None:
    enc = encode_json({"a": [1, 2.5, None], "b": "é"})
    assert enc.raw == '{"a":[1,2.5,null],"b":"é"}'.encode()
    assert gzip.decompress(enc.gz) == enc.raw
    assert encode_json({"a": 1}).gz == encode_json({"a": 1}).gz  # no timestamp in the gzip header
    with pytest.raises(ValueError):
        encode_json({"x": float("nan")})


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "aviation" / "bts_day_fixture_normalized.csv"


def fixture_incident() -> IncidentData:
    """The hand-built fixture day of test_api_fixture.py, with the same parameters."""
    df = pd.read_csv(FIXTURE, dtype=str, keep_default_na=False)
    for c in ("sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc"):
        df[c] = pd.to_datetime(df[c].replace("", pd.NA), utc=True)
    df["Tail_Number"] = df["Tail_Number"].replace("", pd.NA)
    params = AdapterParams(datetime(2023, 1, 11, 12, 30, tzinfo=UTC), {"JFK": 12, "ORD": 12, "LAX": 6}, {"AA": 2700, "DL": 2400}, "assumed")
    return IncidentData(
        incident_id="faa-notam-2023-01-11", title="fixture", incident_date=date(2023, 1, 11), frame=df, excluded=pd.DataFrame(),
        params=params, stop_start=1673440200, stop_end=1673449200, summary_window=None, config_sha256="f" * 64,
        dataset_sha256s={"normalized/2023-01-11.parquet": "e" * 64},
    )  # fmt: skip


@pytest.fixture
def ctx(tmp_path: Path) -> ApiContext:
    paths = Paths(frozen_dir=tmp_path / "f", validation_dir=tmp_path / "v", bundle_dir=tmp_path / "b",
                  runtime_dir=tmp_path / "rt", database_url=None)  # fmt: skip
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    return ApiContext(paths, incident_loader=fixture_incident, engine=engine)


def test_the_network_is_built_once_and_served_compressed_when_asked(ctx: ApiContext) -> None:
    client = TestClient(create_app(ctx))
    url = "/incidents/faa-notam-2023-01-11/network?level=airport"
    first = client.get(url, headers={"Accept-Encoding": "gzip"})
    assert first.status_code == 200 and first.headers["content-encoding"] == "gzip" and first.headers["vary"] == "Accept-Encoding"
    keys = ctx.cached_keys()
    assert len(keys) == 1 and keys[0][:3] == ("network", "faa-notam-2023-01-11", "airport")
    assert keys[0][3] == "f" * 64  # the config hash of the incident data
    second = client.get(url, headers={"Accept-Encoding": "gzip"})
    assert second.content == first.content and ctx.cached_keys() == keys
    plain = client.get(url, headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and json.loads(plain.content) == first.json()


def test_airport_drill_downs_are_cached_per_airport_and_errors_are_not(ctx: ApiContext) -> None:
    client = TestClient(create_app(ctx))
    assert client.get("/incidents/faa-notam-2023-01-11/network/airport/jfk").status_code == 200
    assert client.get("/incidents/faa-notam-2023-01-11/network/airport/JFK").status_code == 200
    assert client.get("/incidents/faa-notam-2023-01-11/network/airport/XXX").status_code == 404
    assert [k[2] for k in ctx.cached_keys() if k[0] == "network_airport"] == ["JFK"]


def test_the_committed_key_follows_the_files(ctx: ApiContext, tmp_path: Path) -> None:
    manifest = tmp_path / "b" / "manifest.json"
    manifest.parent.mkdir(parents=True)
    assert ctx.committed_key()[2] == "-"
    manifest.write_text('{"records": []}', encoding="utf-8")
    first = ctx.committed_key()
    manifest.write_text('{"records": [], "x": 1}', encoding="utf-8")
    assert ctx.committed_key() != first  # a changed file gives a new key, so nothing stale is served


def test_other_responses_are_compressed_by_the_middleware(ctx: ApiContext) -> None:
    client = TestClient(create_app(ctx))
    response = client.get("/incidents/faa-notam-2023-01-11/claims", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200 and response.headers["content-encoding"] == "gzip"
