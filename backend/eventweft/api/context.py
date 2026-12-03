"""What the API reads, and where it reads it from (task 13).

A fresh clone has only committed files, and the API serves every view from them:

    data/seed/evidence.yaml            claims, sources, timeline (loaded into an in-memory database at start)
    data/normalized/ + the adapter     the network views and the observed side of a tail chain
    data/frozen/baseline_2023.json     the frozen run records (ids, hashes, variants)
    results/validation_2023/           validation results and run summaries, each file checked against its manifest

Two optional, regenerable directories are used when they exist and are never required:

    data/frozen/runs/                  full run results: tail chains and resource states (`python -m eventweft.runs.regenerate`)
    data/validation/                   full validation results with every airport-hour (`python -m eventweft.validation.run`)

Anything a request needs from a missing optional directory is answered with `ArtifactsMissing`, which the routes turn into
a 404 that says how to regenerate it. Live runs and validation records made through the API go to a runtime database and
store (`DATABASE_URL`, `EVENTWEFT_RUNTIME_DIR`), never into `data/`.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from eventweft.config import CONFIG_PATH, REPO_ROOT, ReplayConfig, config_hash, config_state, load_config
from eventweft.domains.aviation import AdapterOutput, AdapterParams, build
from eventweft.evidence import service as evidence_service
from eventweft.evidence.models import Base as EvidenceBase
from eventweft.evidence.seed import SEED_PATH, Seed, load_seed, read_seed
from eventweft.ingest.bts import read_day
from eventweft.runs.records import Base as RunsBase
from eventweft.runs.records import RunRecord, Scenario, ValidationRecord
from eventweft.runs.scenarios import create_scenario, ground_stop_overrides
from eventweft.runs.store import ArtifactStore, StoreError

REGENERATE_RUNS = "run artifacts not present; regenerate with python -m eventweft.runs.regenerate"
REGENERATE_VALIDATION = "full validation results not present; regenerate with python -m eventweft.validation.run"
INCIDENT_TITLES = {"faa-notam-2023-01-11": "FAA NOTAM outage and nationwide ground stop, January 11, 2023"}
LIVE_NO_OUTAGE_ID = "live-s-no-outage"
LIVE_OUTAGE_ID = "live-s-outage"


class ArtifactsMissing(LookupError):
    """An optional, regenerable artifact is not in this checkout. The message says how to regenerate it."""


class DataIntegrityError(RuntimeError):
    """A committed file does not match its recorded SHA-256."""


GZIP_LEVEL = 6


@dataclass(frozen=True)
class EncodedJSON:
    """A response body built once: the JSON bytes and the same bytes gzip-compressed."""

    raw: bytes
    gz: bytes


def encode_json(data: object) -> EncodedJSON:
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    return EncodedJSON(raw, gzip.compress(raw, compresslevel=GZIP_LEVEL, mtime=0))


@dataclass(frozen=True)
class Paths:
    seed_path: Path = SEED_PATH
    config_path: Path = CONFIG_PATH
    normalized_dir: Path = REPO_ROOT / "data" / "normalized"
    frozen_dir: Path = REPO_ROOT / "data" / "frozen"
    bundle_dir: Path = REPO_ROOT / "results" / "validation_2023"
    validation_dir: Path = REPO_ROOT / "data" / "validation"
    docs_dir: Path = REPO_ROOT / "docs"
    runtime_dir: Path = field(default_factory=lambda: Path(os.environ.get("EVENTWEFT_RUNTIME_DIR", REPO_ROOT / "backend" / ".runtime")))
    database_url: str | None = field(default_factory=lambda: os.environ.get("DATABASE_URL"))


@dataclass(frozen=True)
class IncidentData:
    """The incident day as the network and the live runs need it."""

    incident_id: str
    title: str
    incident_date: date
    frame: pd.DataFrame
    excluded: pd.DataFrame
    params: AdapterParams
    stop_start: int  # epoch seconds, the selected ground stop
    stop_end: int
    summary_window: tuple[datetime, datetime] | None
    config_sha256: str | None
    dataset_sha256s: dict[str, str]
    parameter_ids: Callable[[Session], list[str]] | None = None  # model parameter rows for a live run


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def default_incident_data(paths: Paths) -> IncidentData:
    """Read the incident day with the selected ground stop and the selected departure rates from the replay config."""
    from eventweft.runs.baseline import adapter_params, dataset_hashes, parameter_ids, rate_tables, selected_window

    config = load_config(paths.config_path)
    frame, excluded = read_day(paths.normalized_dir, str(config.days.incident))
    tables = rate_tables(config)
    key = f"p{config.calibration_rules.departure_rate_percentile}"
    start, end = selected_window(config)
    window = config.validation.summary_window_utc
    digest = config_hash(paths.config_path)
    return IncidentData(
        incident_id=config.incident_id,
        title=INCIDENT_TITLES.get(config.incident_id, config.incident_id),
        incident_date=config.days.incident,
        frame=frame,
        excluded=excluded,
        params=adapter_params(config, tables[key]),
        stop_start=int(start.timestamp()),
        stop_end=int(end.timestamp()),
        summary_window=None if isinstance(window, str) else (window.start_utc, window.end_utc),
        config_sha256=digest,
        dataset_sha256s=dataset_hashes(paths.normalized_dir),
        parameter_ids=lambda session: parameter_ids(session, config, key, tables[key], digest),
    )


class ApiContext:
    """Lazy, cached access to every data source. Built once per app; tests build their own."""

    def __init__(
        self,
        paths: Paths | None = None,
        incident_loader: Callable[[], IncidentData] | None = None,
        engine: Engine | None = None,
        validation_loader: Callable[[], Any] | None = None,
    ) -> None:
        self.paths = paths or Paths()
        self._incident_loader = incident_loader or (lambda: default_incident_data(self.paths))
        self._validation_loader = validation_loader or (lambda: _prepare_inputs(self.paths))
        self._lock = threading.RLock()
        self._cache: dict[str, Any] = {}
        self._engine = engine
        self._results: dict[str, dict[str, Any]] = {}
        self._responses: dict[tuple[Any, ...], EncodedJSON] = {}
        self._stamps: dict[str, tuple[tuple[int, int], str]] = {}

    # --- response cache ------------------------------------------------------------------------------------------

    def _file_sha(self, path: Path) -> str:
        """SHA-256 of a file, recomputed only when its size or modification time changes. "-" if it does not exist."""
        try:
            st = path.stat()
        except FileNotFoundError:
            return "-"
        stamp = (st.st_size, st.st_mtime_ns)
        with self._lock:
            known = self._stamps.get(str(path))
            if known is not None and known[0] == stamp:
                return known[1]
        digest = _sha(path.read_bytes())
        with self._lock:
            self._stamps[str(path)] = (stamp, digest)
        return digest

    def committed_key(self) -> tuple[str, str, str]:
        """What the frozen and committed views are built from: the replay config, the normalized data (its manifest lists
        every file's SHA-256), and the validation bundle manifest. A change to any of them gives a new key, so a stale
        cached response is never served."""
        return (
            self._file_sha(self.paths.config_path),
            self._file_sha(self.paths.normalized_dir / "manifest.json"),
            self._file_sha(self.paths.bundle_dir / "manifest.json"),
        )

    def network_key(self) -> tuple[str, str]:
        """The config hash and a digest of the dataset hashes of the incident data the network is built from."""
        data = self.incident
        datasets = _sha(json.dumps(data.dataset_sha256s, sort_keys=True).encode("utf-8"))
        return (data.config_sha256 or "-", datasets)

    def cached_response(self, key: tuple[Any, ...], build: Callable[[], object]) -> EncodedJSON:
        """The encoded response for `key`, built and encoded on first use. Callers put the data hashes in the key."""
        with self._lock:
            hit = self._responses.get(key)
        if hit is not None:
            return hit
        encoded = encode_json(build())
        with self._lock:
            return self._responses.setdefault(key, encoded)

    def cached_keys(self) -> list[tuple[Any, ...]]:
        with self._lock:
            return list(self._responses)

    def _once(self, key: str, make: Callable[[], Any]) -> Any:
        with self._lock:
            if key not in self._cache:
                self._cache[key] = make()
            return self._cache[key]

    # --- configuration and the incident day ----------------------------------------------------------------

    @property
    def config(self) -> ReplayConfig:
        result: ReplayConfig = self._once("config", lambda: load_config(self.paths.config_path))
        return result

    def incident_title(self) -> str:
        return INCIDENT_TITLES.get(self.config.incident_id, self.config.incident_id)

    @property
    def config_state(self) -> str:
        return config_state(self.paths.frozen_dir / "baseline_2023.json")

    @property
    def incident(self) -> IncidentData:
        data: IncidentData = self._once("incident", self._incident_loader)
        return data

    @property
    def validation_inputs(self) -> Any:
        """The observed side of a validation (control days, position statuses, cause panel). Slow the first time."""
        return self._once("validation_inputs", self._validation_loader)

    @property
    def network(self) -> AdapterOutput:
        out: AdapterOutput = self._once("network", lambda: build(self.incident.frame, self.incident.params, self.incident.excluded))
        return out

    # --- evidence ------------------------------------------------------------------------------------------------

    def _evidence_engine(self) -> Engine:
        def make() -> Engine:
            engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
            EvidenceBase.metadata.create_all(engine)
            with Session(engine) as session:
                load_seed(session, self.paths.seed_path)
                session.commit()
            return engine

        engine: Engine = self._once("evidence_engine", make)
        return engine

    @contextmanager
    def evidence_session(self) -> Iterator[Session]:
        with Session(self._evidence_engine()) as session:
            yield session

    @property
    def seed(self) -> Seed:
        seed: Seed = self._once("seed", lambda: _read_seed(self.paths.seed_path))
        return seed

    @property
    def evidence(self) -> Any:
        return evidence_service

    # --- the committed run records and bundle -----------------------------------------------------------------

    def frozen_record(self) -> dict[str, Any] | None:
        path = self.paths.frozen_dir / "baseline_2023.json"
        if not path.is_file():
            return None
        record: dict[str, Any] = self._once("frozen_record", lambda: json.loads(path.read_text(encoding="utf-8")))
        return record

    def frozen_store(self) -> ArtifactStore | None:
        root = self.paths.frozen_dir / "runs" / "store"
        return ArtifactStore(root) if root.is_dir() else None

    def bundle_manifest(self) -> dict[str, Any] | None:
        path = self.paths.bundle_dir / "manifest.json"
        if not path.is_file():
            return None
        manifest: dict[str, Any] = self._once("bundle_manifest", lambda: json.loads(path.read_text(encoding="utf-8")))
        return manifest

    def bundle_file(self, variant: str, name: str) -> bytes:
        """A bundle file, checked against the manifest's SHA-256 before it is used."""
        manifest = self.bundle_manifest()
        if manifest is None:
            raise ArtifactsMissing("results/validation_2023/ is not present")
        entry = next((e for e in manifest["records"] if e["variant"] == variant), None)
        if entry is None or name not in entry["files"]:
            raise ArtifactsMissing(f"{variant}/{name} is not in the bundle manifest")
        content = (self.paths.bundle_dir / variant / name).read_bytes()
        if _sha(content) != entry["files"][name]:
            raise DataIntegrityError(f"results/validation_2023/{variant}/{name} differs from the manifest SHA-256")
        return content

    def bundle_json(self, variant: str, name: str) -> dict[str, Any]:
        key = f"bundle:{variant}:{name}"
        with self._lock:
            if key not in self._cache:
                self._cache[key] = json.loads(self.bundle_file(variant, name))
            result: dict[str, Any] = self._cache[key]
            return result

    # --- full validation results (optional) --------------------------------------------------------------------

    def full_validation_results(self, record_id: str, expected_sha256: str | None = None) -> dict[str, Any] | None:
        """Full results of a ValidationRecord from `data/validation/`, or None when that directory is not here."""
        database = self.paths.validation_dir / "validation.sqlite"
        if not database.is_file():
            return None
        engine = create_engine(f"sqlite:///{database.as_posix()}")
        try:
            with Session(engine) as session:
                row = session.get(ValidationRecord, record_id)
                if row is None:
                    return None
                content = ArtifactStore(self.paths.validation_dir / "store").read(row.results_path)
                if _sha(content) != row.results_sha256 or (expected_sha256 and row.results_sha256 != expected_sha256):
                    raise DataIntegrityError(f"stored validation results for {record_id} differ from their SHA-256")
                result: dict[str, Any] = json.loads(content)
                return result
        except StoreError:
            return None
        finally:
            engine.dispose()

    # --- runtime database and live runs ----------------------------------------------------------------------------

    @property
    def engine(self) -> Engine:
        with self._lock:
            if self._engine is None:
                self._engine = self._make_runtime_engine()
            if "tables" not in self._cache:
                RunsBase.metadata.create_all(self._engine)
                if self._engine.dialect.name == "postgresql":
                    from eventweft.runs.triggers import install_triggers

                    install_triggers(self._engine)
                self._cache["tables"] = True
        return self._engine

    def _make_runtime_engine(self) -> Engine:
        url = self.paths.database_url
        if url:
            connect_args = {"connect_timeout": 5} if url.startswith("postgresql") else {}
            engine = create_engine(url, connect_args=connect_args)
        else:
            self.paths.runtime_dir.mkdir(parents=True, exist_ok=True)
            engine = create_engine(f"sqlite:///{(self.paths.runtime_dir / 'runtime.sqlite').as_posix()}")
        return engine

    @property
    def runtime_store(self) -> ArtifactStore:
        return ArtifactStore(self.paths.runtime_dir / "store")

    @contextmanager
    def session(self) -> Iterator[Session]:
        with Session(self.engine) as session:
            yield session

    def ensure_live_scenarios(self) -> None:
        """The ground-stop scenario and its no-ground-stop parent, with the selected window. Created once."""
        def make() -> bool:
            data = self.incident
            airports = sorted({str(a).strip() for a in data.frame["Origin"].unique()})
            with self.session() as session:
                if session.get(Scenario, LIVE_NO_OUTAGE_ID) is None:
                    base = create_scenario(session, name="S_no_outage (live)", scenario_id=LIVE_NO_OUTAGE_ID)
                    create_scenario(
                        session, name="S_outage (live)", parent_id=base.id, scenario_id=LIVE_OUTAGE_ID,
                        shock_overrides=ground_stop_overrides(airports, data.stop_start, data.stop_end),
                    )  # fmt: skip
                    session.commit()
            return True

        self._once("live_scenarios", make)

    # --- run results ---------------------------------------------------------------------------------------------------

    def run_result(self, run_id: str) -> dict[str, Any]:
        """The stored result of a run, checked against its recorded SHA-256. Raises ArtifactsMissing if it is not here."""
        with self._lock:
            if run_id in self._results:
                return self._results[run_id]
        result = self._read_run_result(run_id)
        with self._lock:
            self._results[run_id] = result
        return result

    def _read_run_result(self, run_id: str) -> dict[str, Any]:
        with self.session() as session:
            live = session.get(RunRecord, run_id)
            if live is not None:
                content = self.runtime_store.read(live.results_path)
                parsed: dict[str, Any] = json.loads(content)
                return parsed
        record = self.frozen_record()
        store = self.frozen_store()
        if record is not None:
            for entry in record["runs"]:
                for side in ("outage", "no_outage"):
                    run = entry[side]
                    if run["run_id"] != run_id:
                        continue
                    if store is None:
                        raise ArtifactsMissing(REGENERATE_RUNS)
                    try:
                        content = store.read(run["results_path"])
                    except StoreError as error:
                        raise ArtifactsMissing(REGENERATE_RUNS) from error
                    if _sha(content) != run["result_sha256"]:
                        raise DataIntegrityError(f"run {run_id}: the stored result differs from data/frozen/baseline_2023.json")
                    frozen_result: dict[str, Any] = json.loads(content)
                    return frozen_result
        raise LookupError(f"unknown run {run_id!r}")


def _prepare_inputs(paths: Paths) -> Any:
    from eventweft.validation.run import prepare_inputs

    return prepare_inputs(paths.config_path, paths.normalized_dir)


def _read_seed(path: Path) -> Seed:
    return read_seed(path)


def now_utc() -> datetime:
    return datetime.now(UTC)


def select_all(session: Session, model: Any) -> list[Any]:
    return list(session.scalars(select(model)))
