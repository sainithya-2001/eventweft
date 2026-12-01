"""Repository scaffolding checks for Task 1 (design section 2)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.config

REPO_ROOT = Path(__file__).resolve().parents[3]

EXPECTED_PATHS = [
    ".kiro/specs/eventweft-v0-1", ".kiro/steering", ".kiro/hooks",
    "backend/eventweft/engine", "backend/eventweft/domains/aviation", "backend/eventweft/ingest",
    "backend/eventweft/evidence", "backend/eventweft/runs", "backend/eventweft/validation",
    "backend/eventweft/api", "backend/tests/unit", "backend/tests/properties",
    "backend/tests/integration", "frontend", "data/normalized", "data/seed",
    "data/config/aviation_2023_replay.yaml", "results", "docs", "scripts/check_test_selection.py",
    "README.md", "LICENSE", ".gitignore", "docker-compose.yml",
]


def is_ignored(relative: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", relative],
        cwd=REPO_ROOT, capture_output=True, check=False,
    )
    if result.returncode not in (0, 1):
        pytest.skip("git check-ignore is unavailable here")
    return result.returncode == 0


@pytest.mark.parametrize("relative", EXPECTED_PATHS)
def test_scaffold_path_exists(relative: str) -> None:
    assert (REPO_ROOT / relative).exists()


@pytest.mark.parametrize(
    "relative",
    [
        ".kiro", ".kiro/hooks/eventweft-hooks.json", ".kiro/specs/eventweft-v0-1/tasks.md",
        ".kiro/steering/tech.md", ".kiro/settings/anything", ".kiro/artifacts/anything",
    ],
)
def test_kiro_is_never_ignored(relative: str) -> None:
    assert not is_ignored(relative)


@pytest.mark.parametrize(
    "relative",
    [
        "data/raw/On_Time_2023_01.csv", ".env", ".env.local", "secrets/key.txt",
        "backend/.hypothesis/examples/x", "backend/.pytest_cache/x", "backend/eventweft/__pycache__/x.pyc",
        "frontend/node_modules/x", "frontend/.next/x",
    ],
)
def test_generated_and_secret_paths_are_ignored(relative: str) -> None:
    assert is_ignored(relative)


@pytest.mark.parametrize(
    "relative",
    [".env.example", "data/config/aviation_2023_replay.yaml", "data/normalized/manifest.json", "results/run.json"],
)
def test_tracked_data_paths_are_not_ignored(relative: str) -> None:
    assert not is_ignored(relative)


def test_compose_declares_database_api_and_frontend() -> None:
    text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for service in ("db", "api", "frontend"):
        assert f"\n  {service}:\n" in text
    assert "postgres:" in text
