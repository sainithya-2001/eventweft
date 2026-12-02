"""Write-once file store for run inputs and results.

Paths stored in a RunRecord are relative to the store root and use forward slashes. A file is never
overwritten with different bytes: writing the same bytes again is a no-op, anything else raises.
"""
from __future__ import annotations

import hashlib
from pathlib import Path


class StoreError(RuntimeError):
    """A write would change a stored file, or a stored file is missing."""


class ArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _resolve(self, relative: str) -> Path:
        path = (self.root / relative).resolve()
        if self.root.resolve() not in path.parents:
            raise StoreError(f"path escapes the store: {relative!r}")
        return path

    def write_once(self, relative: str, content: bytes) -> str:
        path = self._resolve(relative)
        if path.exists():
            if path.read_bytes() != content:
                raise StoreError(f"{relative} already exists with different content")
            return relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return relative

    def read(self, relative: str) -> bytes:
        path = self._resolve(relative)
        if not path.is_file():
            raise StoreError(f"missing stored file: {relative}")
        return path.read_bytes()

    def write_initial_conditions(self, content: bytes) -> str:
        """Content-addressed, so equal initial conditions share one file."""
        digest = hashlib.sha256(content).hexdigest()
        return self.write_once(f"initial_conditions/{digest}.json", content)

    def write_result(self, run_id: str, content: bytes) -> str:
        return self.write_once(f"runs/{run_id}/result.json", content)

    def all_files(self) -> dict[str, bytes]:
        """Every stored file by relative path, sorted. For byte-identity checks."""
        if not self.root.exists():
            return {}
        return {
            p.relative_to(self.root).as_posix(): p.read_bytes()
            for p in sorted(self.root.rglob("*"))
            if p.is_file()
        }
