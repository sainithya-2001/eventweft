"""Record the API responses the frontend tests use (frontend/test/fixtures/api/).

Run from backend/ with its virtual environment:  python ../scripts/record_frontend_fixtures.py

Two API instances answer. "fresh" serves committed files only, as on a fresh clone (no data/frozen/runs/, no
data/validation/). "full" also has the run artifacts, for the views that show simulated values. Large responses are
written gzip-compressed (no timestamp in the header, so the bytes only change when the response does).
"""
from __future__ import annotations

import gzip
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.config import REPO_ROOT

INCIDENT = "faa-notam-2023-01-11"
AIRPORT = "AUS"  # a reporting airport with a moderate number of flights, so its fixtures stay small
OUT = REPO_ROOT / "frontend" / "test" / "fixtures" / "api"


def write(name: str, url: str, status: int, body: Any, compress: bool = False) -> None:
    text = json.dumps({"url": url, "status": status, "body": body}, indent=None if compress else 1, ensure_ascii=False) + "\n"
    if compress:
        (OUT / f"{name}.json.gz").write_bytes(gzip.compress(text.encode("utf-8"), compresslevel=9, mtime=0))
    else:
        (OUT / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")


def record(client: TestClient, name: str, url: str, compress: bool = False, status: int = 200) -> Any:
    r = client.get(url)
    assert r.status_code == status, (url, r.status_code, r.text[:200])
    write(name, url, r.status_code, r.json(), compress)
    return r.json()


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    (tmp / "frozen").mkdir()
    shutil.copy(REPO_ROOT / "data/frozen/baseline_2023.json", tmp / "frozen/baseline_2023.json")
    fresh = TestClient(create_app(ApiContext(Paths(frozen_dir=tmp / "frozen", validation_dir=tmp / "none", runtime_dir=tmp / "rt1", database_url=None))))
    full = TestClient(create_app(ApiContext(Paths(runtime_dir=tmp / "rt2", database_url=None))))
    OUT.mkdir(parents=True, exist_ok=True)

    record(fresh, "incident", f"/incidents/{INCIDENT}")
    record(fresh, "sources", f"/incidents/{INCIDENT}/sources")
    record(fresh, "claims", f"/incidents/{INCIDENT}/claims")
    record(fresh, "timeline", f"/incidents/{INCIDENT}/timeline")
    listing = record(fresh, "validation", "/validation")
    baseline = next(r for r in listing["records"] if r["variant"] == "baseline")
    record(fresh, "validation_detail", f"/validation/{baseline['record_id']}?panels=false", compress=True)
    record(fresh, "network", f"/incidents/{INCIDENT}/network?level=airport", compress=True)
    record(fresh, "airport_fresh", f"/incidents/{INCIDENT}/network/airport/{AIRPORT}", compress=True)
    airport = record(full, "airport_full", f"/incidents/{INCIDENT}/network/airport/{AIRPORT}", compress=True)
    counts: dict[str, int] = {}
    for f in airport["departures"]:
        if f["tail"]:
            counts[f["tail"]] = counts.get(f["tail"], 0) + 1
    tail = sorted(counts, key=lambda t: (-counts[t], t))[0]
    record(full, "tail_full", f"/incidents/{INCIDENT}/network/tail/{tail}")
    record(fresh, "artifacts_missing", f"/incidents/{INCIDENT}/network/tail/{tail}", status=404)

    # Simulation & Validation
    s2 = next(r for r in listing["records"] if r["variant"] == "ground_stop_S2")
    record(fresh, "validation_detail_s2", f"/validation/{s2['record_id']}?panels=false", compress=True)
    record(full, "panels_full", f"/validation/{baseline['record_id']}/panels?airport=ATL", compress=True)
    record(fresh, "panels_missing", f"/validation/{baseline['record_id']}/panels?airport=ATL", status=404)
    record(fresh, "limitations", "/docs/limitations")
    scenarios = record(fresh, "scenarios", "/scenarios")
    run_ids = sorted({rid for s in scenarios if s["source"] == "frozen" for rid in s["run_ids"]})
    runs = []
    for rid in run_ids:
        r = fresh.get(f"/runs/{rid}")
        assert r.status_code == 200
        runs.append({"url": f"/runs/{rid}", "status": 200, "body": r.json()})
    (OUT / "runs_fresh.json").write_text(json.dumps(runs, indent=1) + "\n", encoding="utf-8", newline="\n")
    for name, rid in (("run_full_outage", baseline["outage_run_id"]), ("run_full_no_outage", baseline["no_outage_run_id"])):
        record(full, name, f"/runs/{rid}")
    record(full, "states_outage", f"/runs/{baseline['outage_run_id']}/states?airport=ATL")
    record(full, "states_no_outage", f"/runs/{baseline['no_outage_run_id']}/states?airport=ATL")
    record(fresh, "states_missing", f"/runs/{baseline['outage_run_id']}/states?airport=ATL", status=404)
    verify = full.post(f"/runs/{baseline['no_outage_run_id']}/verify")
    assert verify.status_code == 200 and verify.json()["byte_identical"] is True
    write("verify_full", f"/runs/{baseline['no_outage_run_id']}/verify", 200, verify.json())
    print(sorted(p.name for p in OUT.iterdir()), "tail", tail)


if __name__ == "__main__":
    main()
