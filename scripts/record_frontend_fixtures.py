"""Record the API responses the frontend tests use (frontend/test/fixtures/api/), from committed files only.

Run from backend/ with its virtual environment: python ../scripts/record_frontend_fixtures.py
"""
import json, shutil, tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.config import REPO_ROOT
tmp = Path(tempfile.mkdtemp())
(tmp / "frozen").mkdir()
shutil.copy(REPO_ROOT / "data/frozen/baseline_2023.json", tmp / "frozen/baseline_2023.json")
client = TestClient(create_app(ApiContext(Paths(frozen_dir=tmp / "frozen", validation_dir=tmp / "none", runtime_dir=tmp / "rt", database_url=None))))
out = REPO_ROOT / "frontend/test/fixtures/api"
out.mkdir(parents=True, exist_ok=True)
inc = "faa-notam-2023-01-11"
record = {
    "incident.json": f"/incidents/{inc}",
    "sources.json": f"/incidents/{inc}/sources",
    "claims.json": f"/incidents/{inc}/claims",
    "timeline.json": f"/incidents/{inc}/timeline",
    "validation.json": "/validation",
}
for name, url in record.items():
    r = client.get(url)
    assert r.status_code == 200, (url, r.text[:200])
    (out / name).write_text(json.dumps({"url": url, "status": 200, "body": r.json()}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
# a real artifacts-missing 404, for the notice
tail = client.get(f"/incidents/{inc}/network/airport/JFK").json()["departures"][0]["tail"]
r = client.get(f"/incidents/{inc}/network/tail/{tail}")
assert r.status_code == 404
(out / "artifacts_missing.json").write_text(json.dumps({"url": f"/incidents/{inc}/network/tail/{tail}", "status": 404, "body": r.json()}, indent=1) + "\n", encoding="utf-8")
print(sorted(p.name for p in out.iterdir()))
