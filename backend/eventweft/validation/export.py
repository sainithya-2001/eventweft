"""Export the stored ValidationRecords as a compact, committed results bundle (`results/validation_2023/`).

    python -m eventweft.validation.export

The bundle is built only from the ValidationRecords and their results files, after each results file is hashed and
compared with its record. Nothing is computed again and nothing is interpreted. The same records give the same bytes:
no timestamps, sorted keys, fixed float text, `\\n` line ends. A `.gitattributes` keeps git from changing line ends, so
the manifest hashes hold on every checkout.

Per variant (`<variant>/`):
    hourly_network.csv   network series by UTC hour: observed, control mean and band, D, M, E, R, raw and per departure,
                         with the incident-day cohort counts. Includes the hours before the summary window.
    window_totals.json   totals over the summary window with the six cohort counts of the incident day and each control
                         day, peak hours, recovery hours, and the reporting-airport window total.
    airports_window.csv  each airport's totals over the window.
Both position-unknown treatments (`included`, `excluded`) are in every file. A recovery that never happened is written
"not recovered within summary window", never null. The stored records keep their null.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eventweft.config import REPO_ROOT
from eventweft.runs.records import ValidationRecord
from eventweft.runs.store import ArtifactStore
from eventweft.validation.cohorts import COHORT_NAMES
from eventweft.validation.summary import NOT_RECOVERED, recovery_text

VALIDATION_DIR = REPO_ROOT / "data" / "validation"
BUNDLE_DIR = REPO_ROOT / "results" / "validation_2023"
POSITION_VARIANTS = ("included", "excluded")
RAW = "total_excess_departure_delay_minutes"
NORM = "excess_departure_delay_minutes_per_scheduled_departure"
VALUE_COLUMNS = ("observed", "control_mean", "control_min", "control_max", "D", "M", "E", "R", "percentage_error")
FILES = ("hourly_network.csv", "window_totals.json", "airports_window.csv")


class ExportError(RuntimeError):
    """A record or its results file cannot be exported."""


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value) if isinstance(value, float) else str(value)


def _csv(header: Sequence[str], rows: Sequence[Sequence[object]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(v) for v in row])
    return buffer.getvalue().encode("utf-8")


def _json(data: object) -> bytes:
    return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _value_header() -> list[str]:
    return [f"{prefix}_{name}" for prefix in ("raw_min", "per_departure_min") for name in VALUE_COLUMNS]


def _values(m: Mapping[str, Any]) -> list[object]:
    return [m[group][name] for group in (RAW, NORM) for name in VALUE_COLUMNS]


def hourly_csv(results: Mapping[str, Any]) -> bytes:
    header = ["position_unknown", "hour_utc", "in_window", *(f"incident_{n}" for n in COHORT_NAMES), *_value_header()]
    rows: list[list[object]] = []
    for pv in POSITION_VARIANTS:
        for h in results["position_variants"][pv]["network"]["hours"]:
            rows.append([pv, h["hour_utc"], h["in_window"], *h["counts"]["incident"], *_values(h)])
    return _csv(header, rows)


def airports_csv(results: Mapping[str, Any]) -> bytes:
    header = ["position_unknown", "airport", *(f"incident_{n}" for n in COHORT_NAMES), "removed_by_position_variant", *_value_header()]
    rows: list[list[object]] = []
    for pv in POSITION_VARIANTS:
        for a in results["position_variants"][pv]["airports_over_window"]:
            rows.append([pv, a["airport"], *a["counts"]["incident"], a["counts"]["removed_by_position_variant"]["incident"], *_values(a)])
    return _csv(header, rows)


def totals_json(results: Mapping[str, Any], record_id: str) -> bytes:
    doc: dict[str, Any] = {
        "variant": results["variant"],
        "validation_record_id": record_id,
        "description": results["description"],
        "rate_table": results["rate_table"],
        "ground_stop": results["ground_stop"],
        "t0_utc": results["t0_utc"],
        "summary_window_utc": results["summary_window_utc"],
        "thresholds": results["thresholds"],
        "control_days": results["control_days"],
        "cohort_count_names": list(COHORT_NAMES),
        "not_recovered_text": NOT_RECOVERED,
    }
    for pv in POSITION_VARIANTS:
        block = results["position_variants"][pv]
        summary = block["network"]["summary"]
        doc[f"position_unknown_{pv}"] = {
            "network_window_totals": summary["totals"],
            "peak_hour_utc": summary["peak_hour_utc"],
            "recovery_hour_utc": {k: recovery_text(v) for k, v in summary["recovery_hour_utc"].items()},
            "reporting_airports": {
                "rule": block["reporting_airports"]["rule"],
                "airports": block["reporting_airports"]["airports"],
                "window_total": block["reporting_airports"]["window_total"],
            },
        }
    return _json(doc)


README = """# Validation results 2023-01-11 (task 12)

Exported from the stored ValidationRecords by `python -m eventweft.validation.export`. Nothing here is recomputed or
interpreted. `manifest.json` ties every file to its ValidationRecord, the two frozen runs it compares, and the SHA-256
of the record's results file. The test `test_validation_export.py` regenerates this bundle from the records and requires
identical bytes.

Metrics (design section 8.1): `raw_min_*` is `total excess departure delay minutes`; `per_departure_min_*` is
`excess departure delay minutes per scheduled departure` (denominator: all scheduled departures, cancelled and diverted
flights included). `D` is the incident day minus the control mean, `M` is S_outage minus S_no_outage, `E = M - D`,
`R = D - M`, and `percentage_error = E / D` only where |D| exceeds the configured minimum (empty otherwise). An empty
cell is undefined, never zero. `control_min` and `control_max` are the control band. Counts are, in order:
scheduled, cancelled, operated, diverted, missing, eligible.

Each file holds two treatments of flights whose aircraft position is unknown: `included` (all eligible flights) and
`excluded` (those flights removed from every numerator; denominators and counts unchanged).

A recovery hour that never occurred is written "not recovered within summary window".
"""


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def load_records(validation_dir: Path) -> list[tuple[ValidationRecord, dict[str, Any]]]:
    """Every record with its results document, each results file checked against the record's SHA-256."""
    database = Path(validation_dir) / "validation.sqlite"
    if not database.is_file():
        raise ExportError(f"no validation database at {database}")
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    store = ArtifactStore(Path(validation_dir) / "store")
    out: list[tuple[ValidationRecord, dict[str, Any]]] = []
    with Session(engine) as session:
        for record in session.scalars(select(ValidationRecord)):
            content = store.read(record.results_path)
            if _sha(content) != record.results_sha256:
                raise ExportError(f"{record.variant}: the results file differs from the record's SHA-256")
            results = json.loads(content)
            session.expunge(record)
            out.append((record, results))
    engine.dispose()
    if not out:
        raise ExportError("no ValidationRecords to export")
    out.sort(key=lambda item: (item[0].variant != "baseline", item[0].variant))
    return out


def build_bundle(records: Sequence[tuple[ValidationRecord, Mapping[str, Any]]]) -> dict[str, bytes]:
    """Relative path to bytes, for every file of the bundle including the manifest."""
    files: dict[str, bytes] = {"README.md": README.encode("utf-8"), ".gitattributes": b"* -text\n"}
    entries: list[dict[str, Any]] = []
    config_hashes = {r.config_sha256 for r, _ in records}
    if len(config_hashes) != 1:
        raise ExportError("the records come from different configs")
    for record, results in records:
        if results["variant"] != record.variant:
            raise ExportError(f"{record.variant}: the results file is for variant {results['variant']}")
        built = {
            "hourly_network.csv": hourly_csv(results),
            "window_totals.json": totals_json(results, record.id),
            "airports_window.csv": airports_csv(results),
        }
        for name, content in built.items():
            files[f"{record.variant}/{name}"] = content
        entries.append(
            {
                "variant": record.variant,
                "validation_record_id": record.id,
                "results_sha256": record.results_sha256,
                "outage_run_id": record.outage_run_id,
                "no_outage_run_id": record.no_outage_run_id,
                "files": {name: _sha(content) for name, content in built.items()},
            }
        )
    manifest = {
        "bundle": "validation_2023",
        "config_sha256": config_hashes.pop(),
        "hash_algorithm": "sha256",
        "readme_sha256": _sha(files["README.md"]),
        "records": entries,
    }
    files["manifest.json"] = _json(manifest)
    return dict(sorted(files.items()))


def write_bundle(files: Mapping[str, bytes], out_dir: Path) -> None:
    out = Path(out_dir)
    for relative, content in files.items():
        path = out / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def export_bundle(validation_dir: Path = VALIDATION_DIR, out_dir: Path = BUNDLE_DIR) -> dict[str, bytes]:
    files = build_bundle(load_records(validation_dir))
    write_bundle(files, out_dir)
    return files


def verify_manifest(bundle_dir: Path) -> list[str]:
    """Problems found when the manifest is checked against the files on disk. Empty when it holds."""
    root = Path(bundle_dir)
    problems: list[str] = []
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if _sha((root / "README.md").read_bytes()) != manifest["readme_sha256"]:
        problems.append("README.md")
    expected = {"manifest.json", "README.md", ".gitattributes"}
    for entry in manifest["records"]:
        for name, digest in entry["files"].items():
            path = root / entry["variant"] / name
            expected.add(f"{entry['variant']}/{name}")
            if not path.is_file() or _sha(path.read_bytes()) != digest:
                problems.append(f"{entry['variant']}/{name}")
    present = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    problems += [f"unlisted file {p}" for p in sorted(present - expected)]
    return problems


def main() -> int:
    files = export_bundle()
    print(f"wrote {len(files)} files to {BUNDLE_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
