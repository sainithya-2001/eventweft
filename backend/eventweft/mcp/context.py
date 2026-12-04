"""The read-only context the MCP tools use (design section 2, requirement 1).

`ReadOnlyContext` is an `ApiContext` that cannot change anything outside a temporary directory:

- Its runtime directory is a new temporary directory, deleted by `close()`.
- With no `DATABASE_URL`, the runtime database is an empty SQLite file in that directory.
- With `DATABASE_URL`, the database is opened and only read. No tables, triggers or rows are created. A SQLite URL is
  opened read-only. A database without the runs tables is treated as holding no live records.
- Live run results are read from the API's runtime store (`EVENTWEFT_RUNTIME_DIR`, or `backend/.runtime`) when
  `DATABASE_URL` is set. Only `ArtifactStore.read` is called on it.

The server is long-running, so `refresh()` reloads what changed on disk before each tool call. A saved
`data/seed/evidence.yaml` is seen by the next call.
"""
from __future__ import annotations

import dataclasses
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import StaticPool

from eventweft.api.context import ApiContext, Paths
from eventweft.runs.records import Base as RunsBase
from eventweft.runs.store import ArtifactStore

EVIDENCE_KEYS = ("evidence_engine", "seed")
MEMO_PREFIX = "tool:"


class ReadOnlyContext(ApiContext):
    def __init__(self, paths: Paths | None = None) -> None:
        base = paths or Paths()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="eventweft-mcp-"))
        self._source_runtime_dir = base.runtime_dir  # where the API keeps live run results
        self._external = False
        self._stamp: tuple[str, ...] | None = None
        super().__init__(paths=dataclasses.replace(base, runtime_dir=self.temp_dir / "runtime"))

    # --- the runtime database: read-only ---------------------------------------------------------------------------

    @property
    def engine(self) -> Engine:
        with self._lock:
            if self._engine is None:
                self._engine = self._open_engine()
            return self._engine

    def _open_engine(self) -> Engine:
        url = self.paths.database_url
        if url:
            external = _read_only_engine(url)
            if external is not None:
                wanted = set(RunsBase.metadata.tables)
                if wanted <= set(inspect(external).get_table_names()):
                    self._external = True
                    return external
                external.dispose()
        return self._empty_engine()

    def _empty_engine(self) -> Engine:
        """An empty runs database in the temporary directory: the tools find no live runs or records in it."""
        self.paths.runtime_dir.mkdir(parents=True, exist_ok=True)
        engine = create_engine(f"sqlite:///{(self.paths.runtime_dir / 'runtime.sqlite').as_posix()}")
        RunsBase.metadata.create_all(engine)
        return engine

    @property
    def runtime_store(self) -> ArtifactStore:
        if self._external:
            return ArtifactStore(self._source_runtime_dir / "store")
        return ArtifactStore(self.paths.runtime_dir / "store")

    # --- reloading what changed ---------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Drop cached data whose files changed since the last call: the evidence when the seed changed, everything
        when the replay config, the frozen record or the validation bundle changed."""
        stamp = (
            self._file_sha(self.paths.seed_path),
            self._file_sha(self.paths.config_path),
            self._file_sha(self.paths.frozen_dir / "baseline_2023.json"),
            self._file_sha(self.paths.bundle_dir / "manifest.json"),
        )
        with self._lock:
            before, self._stamp = self._stamp, stamp
            if before is None or before == stamp:
                return
            if before[1:] == stamp[1:]:
                for key in [*EVIDENCE_KEYS, *(k for k in self._cache if k.startswith(MEMO_PREFIX))]:
                    self._cache.pop(key, None)
            else:
                self._cache.clear()
                self._results.clear()
            self._responses.clear()

    def memo(self, key: str, make: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """A tool result, computed once until `refresh` sees a committed file change. A failure is not kept."""
        result: dict[str, Any] = self._once(MEMO_PREFIX + key, make)
        return result

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None
            evidence = self._cache.get("evidence_engine")
            if isinstance(evidence, Engine):
                evidence.dispose()
            self._cache.clear()
        shutil.rmtree(self.temp_dir, ignore_errors=True)


def _read_only_engine(url: str) -> Engine | None:
    """An engine on `url` that cannot write. A SQLite file is opened with `mode=ro` (a missing file is not created);
    other databases are opened as given and only read: nothing here issues DDL or DML."""
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        database = parsed.database
        if not database or database == ":memory:" or not Path(database).is_file():
            return None
        uri = Path(database).resolve().as_uri() + "?mode=ro"
        return create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False), poolclass=StaticPool)
    connect_args = {"connect_timeout": 5} if parsed.get_backend_name() == "postgresql" else {}
    return create_engine(url, connect_args=connect_args)
