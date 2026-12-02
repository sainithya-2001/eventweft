"""Hypothesis profile registration, selection, and test-configuration guards (design 11.1)."""

from __future__ import annotations

import ast
import configparser
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import settings

pytestmark = pytest.mark.config

BACKEND = Path(__file__).resolve().parents[2]
TESTS_DIR = BACKEND / "tests"

# Approved values, written out here on purpose so the test does not just echo conftest.py.
EXPECTED = {
    "fast": {"max_examples": 25, "deadline": None, "derandomize": True, "print_blob": True},
    "full": {"max_examples": 500, "deadline": None, "derandomize": False, "print_blob": True},
}
EXPECTED_MARKERS = {
    "engine", "adapter", "runs", "validation", "synthetic", "evidence", "ingest", "config",
}
FORBIDDEN_KEYWORDS = {"max_examples", "derandomize"}


def run_pytest(
    args: list[str], cwd: Path, profile: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTEST_ADDOPTS", "HYPOTHESIS_PROFILE"}}
    if profile is not None:
        env["HYPOTHESIS_PROFILE"] = profile
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=180, check=False,
    )


def find_overrides(source: str) -> list[str]:
    """Return keyword arguments in `source` that would override the active profile."""
    return [
        node.arg
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.keyword) and node.arg in FORBIDDEN_KEYWORDS
    ]


def make_project(root: Path, test_sources: dict[str, str]) -> Path:
    """Copy the real pytest.ini and conftest.py into a scratch project with the given tests."""
    shutil.copy(BACKEND / "pytest.ini", root / "pytest.ini")
    (root / "tests").mkdir()
    shutil.copy(TESTS_DIR / "conftest.py", root / "tests" / "conftest.py")
    for name, source in test_sources.items():
        (root / "tests" / name).write_text(source, encoding="utf-8")
    return root


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_profile_is_registered_with_approved_values(name: str) -> None:
    registered = settings.get_profile(name)
    for field, value in EXPECTED[name].items():
        assert getattr(registered, field) == value, f"{name}.{field}"


def test_active_settings_match_the_environment_variable() -> None:
    name = os.environ.get("HYPOTHESIS_PROFILE", "fast")
    assert name in EXPECTED
    for field, value in EXPECTED[name].items():
        assert getattr(settings.default, field) == value, f"{name}.{field}"


@pytest.mark.parametrize("value", ["bogus", "FAST", ""])
def test_unknown_profile_name_stops_the_run(value: str) -> None:
    result = run_pytest(["--collect-only", "tests/unit/test_hypothesis_profiles.py"], BACKEND, value)
    assert result.returncode == 4, result.stdout + result.stderr
    assert "Unknown HYPOTHESIS_PROFILE" in result.stdout + result.stderr


def test_profile_command_line_option_is_rejected() -> None:
    result = run_pytest(
        ["--collect-only", "--hypothesis-profile=full", "tests/unit/test_hypothesis_profiles.py"],
        BACKEND,
    )
    assert result.returncode == 4, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("profile", "expected_header"),
    [
        (None, "hypothesis profile: fast (max_examples=25, derandomize=True)"),
        ("fast", "hypothesis profile: fast (max_examples=25, derandomize=True)"),
        ("full", "hypothesis profile: full (max_examples=500, derandomize=False)"),
    ],
)
def test_report_header_names_the_active_profile(profile: str | None, expected_header: str) -> None:
    # No -q: pytest hides report headers at negative verbosity.
    result = run_pytest(["--collect-only", "tests/unit/test_hypothesis_profiles.py"], BACKEND, profile)
    assert result.returncode == 0, result.stdout + result.stderr
    assert expected_header in result.stdout


def test_no_test_overrides_profile_settings() -> None:
    offenders: dict[str, list[str]] = {}
    for path in sorted(TESTS_DIR.rglob("*.py")):
        if path.name == "conftest.py":
            continue
        found = find_overrides(path.read_text(encoding="utf-8"))
        if found:
            offenders[str(path.relative_to(BACKEND))] = found
    assert not offenders


def test_override_scanner_detects_overrides() -> None:
    sample = "@settings(max_examples=5)\ndef t(): pass\nsettings.register_profile('x', derandomize=True)\n"
    assert find_overrides(sample) == ["max_examples", "derandomize"]
    assert find_overrides("settings.get_profile('fast').max_examples") == []


def test_pytest_ini_is_strict_and_declares_the_area_markers() -> None:
    parser = configparser.ConfigParser()
    parser.read(BACKEND / "pytest.ini", encoding="utf-8")
    addopts = parser["pytest"]["addopts"].split()
    assert "--strict-markers" in addopts
    assert "--strict-config" in addopts
    declared = {
        line.split(":", 1)[0].strip()
        for line in parser["pytest"]["markers"].splitlines()
        if line.strip()
    }
    assert declared - {"slow"} == EXPECTED_MARKERS  # slow is not an area: it only keeps checkpoint tests off the hooks
    assert "slow" in declared


def test_unmarked_test_fails_collection(tmp_path: Path) -> None:
    project = make_project(tmp_path, {"test_unmarked.py": "def test_x():\n    pass\n"})
    result = run_pytest(["--collect-only", "-q", "tests"], project)
    assert result.returncode == 4, result.stdout + result.stderr
    assert "test_unmarked.py::test_x" in result.stdout + result.stderr


def test_marked_test_passes_collection(tmp_path: Path) -> None:
    source = "import pytest\n\npytestmark = pytest.mark.engine\n\n\ndef test_x():\n    pass\n"
    project = make_project(tmp_path, {"test_marked.py": source})
    result = run_pytest(["--collect-only", "-q", "tests"], project)
    assert result.returncode == 0, result.stdout + result.stderr


def test_marker_filter_does_not_hide_unmarked_tests(tmp_path: Path) -> None:
    marked = "import pytest\n\npytestmark = pytest.mark.engine\n\n\ndef test_a():\n    pass\n"
    project = make_project(
        tmp_path, {"test_marked.py": marked, "test_unmarked.py": "def test_b():\n    pass\n"}
    )
    result = run_pytest(["--collect-only", "-q", "-m", "engine", "tests"], project)
    assert result.returncode == 4, result.stdout + result.stderr


def test_unregistered_marker_is_an_error(tmp_path: Path) -> None:
    source = "import pytest\n\npytestmark = [pytest.mark.engine, pytest.mark.bogus]\n\n\ndef test_x():\n    pass\n"
    project = make_project(tmp_path, {"test_bogus.py": source})
    result = run_pytest(["--collect-only", "-q", "tests"], project)
    assert result.returncode != 0, result.stdout + result.stderr
