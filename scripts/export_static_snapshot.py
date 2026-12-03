"""Export every API response the frontend uses as static JSON, for the snapshot deployment (deploy/vercel).

Run from backend/ with its virtual environment:

    python ../scripts/export_static_snapshot.py [--max-mb 30] [--force]

1. If `data/frozen/runs/` or `data/validation/` is missing, run `python -m eventweft.runs.regenerate` first (it fails
   unless every result matches the frozen record and the bundle manifest).
2. Start the API in-process and request: the incident, sources, claims and timeline; the airport-level network and
   every airport drill-down; every tail chain linked from a drill-down; the validation list and every variant's detail;
   the mechanism panels of every variant for every selectable airport; every run record and, for each frozen run, the
   re-run-and-verify answer computed now; the airport states of every variant's two runs for every airport; the
   limitations document; the scenario list.
3. Print the size by kind. Write `frontend/public/snapshot/` (one gzip-compressed JSON body per URL, and
   `manifest.json` with the SHA-256 of every stored .json.gz file and the frozen config hash) only when the total stored
   size is within --max-mb, unless --force. The gzip header carries no timestamp, so equal responses give equal bytes.

URL to file: the path without its leading slash, then `~` and the query string if there is one, then `.json.gz`.
`/incidents/x/network?level=airport` is `incidents/x/network~level=airport.json.gz`. The frontend uses the same rule.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi.testclient import TestClient

from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.config import FROZEN_RECORD_PATH, REPO_ROOT

INCIDENT = "faa-notam-2023-01-11"
OUT = REPO_ROOT / "frontend" / "public" / "snapshot"


def snapshot_file(url: str) -> str:
    """The snapshot file of an API URL (see the module docstring)."""
    parts = urlsplit(url)
    if not parts.path.startswith("/") or ".." in parts.path:
        raise ValueError(f"not an API path: {url!r}")
    return f"{parts.path[1:]}{'~' + parts.query if parts.query else ''}.json.gz"


def body_bytes(body: Any) -> bytes:
    """The stored bytes of one response: compact JSON, gzip level 9, no timestamp in the header."""
    text = (json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    return gzip.compress(text, compresslevel=9, mtime=0)


class Collector:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.files: dict[str, tuple[str, str, bytes]] = {}  # file -> (kind, url, bytes)

    def get(self, kind: str, url: str) -> Any:
        response = self.client.get(url)
        if response.status_code != 200:
            raise SystemExit(f"{url}: HTTP {response.status_code} {response.text[:200]}")
        body = response.json()
        self.files[snapshot_file(url)] = (kind, url, body_bytes(body))
        return body

    def post(self, kind: str, url: str, file_url: str) -> Any:
        response = self.client.post(url)
        if response.status_code != 200:
            raise SystemExit(f"POST {url}: HTTP {response.status_code} {response.text[:200]}")
        body = response.json()
        self.files[snapshot_file(file_url)] = (kind, url, body_bytes(body))
        return body


def ensure_artifacts() -> None:
    runs = FROZEN_RECORD_PATH.parent / "runs" / "runs.sqlite"
    validation = REPO_ROOT / "data" / "validation" / "validation.sqlite"
    if runs.is_file() and validation.is_file():
        return
    print("run artifacts missing: python -m eventweft.runs.regenerate", file=sys.stderr)
    done = subprocess.run([sys.executable, "-m", "eventweft.runs.regenerate"], check=False)
    if done.returncode != 0:
        raise SystemExit("regenerate failed; nothing exported")


def collect(c: Collector) -> dict[str, Any]:
    inc = f"/incidents/{INCIDENT}"
    for name in ("", "/sources", "/claims", "/timeline"):
        c.get("evidence", f"{inc}{name}")
    network = c.get("network", f"{inc}/network?level=airport")
    airports = sorted(n["iata"] for n in network["nodes"])
    tails: set[str] = set()
    for i, a in enumerate(airports, 1):
        detail = c.get("airport drill-down", f"{inc}/network/airport/{quote(a)}")
        for f in [*detail.get("departures", []), *detail.get("arrivals", [])]:
            if f.get("tail"):
                tails.add(f["tail"])
        if i % 50 == 0:
            print(f"  airports {i}/{len(airports)}", file=sys.stderr)
    for i, t in enumerate(sorted(tails), 1):
        c.get("tail chain", f"{inc}/network/tail/{quote(t)}")
        if i % 1000 == 0:
            print(f"  tails {i}/{len(tails)}", file=sys.stderr)

    listing = c.get("validation", "/validation")
    selectable: list[str] = []
    for r in listing["records"]:
        detail = c.get("validation detail", f"/validation/{r['record_id']}?panels=false")
        if r["variant"] == "baseline":
            selectable = list(detail["positions"]["included"]["reporting_airports"]["airports"])
    for r in listing["records"]:
        for a in selectable:
            c.get("mechanism panels", f"/validation/{r['record_id']}/panels?airport={quote(a)}")
    run_ids = sorted({r[side] for r in listing["records"] for side in ("outage_run_id", "no_outage_run_id")})
    for rid in run_ids:  # every variant's ground-stop and no-ground-stop run
        for a in airports:
            c.get("airport states", f"/runs/{rid}/states?airport={quote(a)}")
    scenarios = c.get("runs", "/scenarios")
    for rid in sorted({rid for s in scenarios for rid in s["run_ids"]}):
        run = c.get("runs", f"/runs/{rid}")
        if run["source"] == "frozen" and run["results"]["present"]:
            c.post("runs", f"/runs/{rid}/verify", f"/runs/{rid}/verify")
    c.get("limitations", "/docs/limitations")
    return {"airports": len(airports), "tails": len(tails), "selectable_airports": len(selectable), "variants": len(listing["records"]), "runs": len(run_ids)}


def manifest_bytes(files: dict[str, tuple[str, str, bytes]], config_hash: str, counts: dict[str, Any]) -> bytes:
    entries = {name: {"url": url, "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)} for name, (_, url, content) in sorted(files.items())}
    doc = {
        "snapshot": "eventweft",
        "incident_id": INCIDENT,
        "frozen_config_sha256": config_hash,
        "url_to_file": "path without the leading slash, then '~' and the query string if any, then '.json.gz'",
        "encoding": "gzip; sha256 and bytes are of the stored .json.gz files",
        "counts": counts,
        "total_bytes": sum(len(c) for _, _, c in files.values()),
        "files": entries,
    }
    return (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--max-mb", type=float, default=30.0, help="write only when the snapshot is at most this size")
    parser.add_argument("--force", action="store_true", help="write even when over --max-mb")
    args = parser.parse_args()
    ensure_artifacts()
    record = json.loads(FROZEN_RECORD_PATH.read_bytes())
    start = time.monotonic()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:  # Windows keeps the runtime SQLite file open
        client = TestClient(create_app(ApiContext(Paths(runtime_dir=Path(tmp) / "runtime", database_url=None))))
        collector = Collector(client)
        counts = collect(collector)
    files = collector.files
    by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for kind, _, content in files.values():
        by_kind[kind][0] += 1
        by_kind[kind][1] += len(content)
    total = sum(b for _, b in by_kind.values())
    print(f"collected {len(files)} responses in {time.monotonic() - start:.0f} s; {counts}")
    for kind, (n, size) in sorted(by_kind.items(), key=lambda kv: -kv[1][1]):
        print(f"  {kind:<20} {n:>6} files {size / 1e6:>9.2f} MB")
    print(f"  {'total':<20} {len(files):>6} files {total / 1e6:>9.2f} MB")
    if total > args.max_mb * 1e6 and not args.force:
        print(f"over --max-mb {args.max_mb:g}: nothing written", file=sys.stderr)
        return 2
    shutil.rmtree(OUT, ignore_errors=True)
    for name, (_, _, content) in files.items():
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (OUT / "manifest.json").write_bytes(manifest_bytes(files, record["config_hash"], counts))
    print(f"wrote {len(files) + 1} files to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
