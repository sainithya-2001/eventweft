"""scripts/check_test_selection.py reads the hook filters and fails on empty selections."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.config

BACKEND = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND.parent
SCRIPT = REPO_ROOT / "scripts" / "check_test_selection.py"
HOOKS = REPO_ROOT / ".kiro" / "hooks" / "eventweft-hooks.json"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_test_selection", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def hook(name: str, command: str) -> dict[str, object]:
    return {"name": name, "action": {"type": "command", "command": command}}


def make_backend(root: Path) -> Path:
    backend = root / "backend"
    (backend / "tests" / "unit").mkdir(parents=True)
    shutil.copy(BACKEND / "pytest.ini", backend / "pytest.ini")
    shutil.copy(BACKEND / "tests" / "conftest.py", backend / "tests" / "conftest.py")
    source = "import pytest\n\npytestmark = pytest.mark.engine\n\n\ndef test_a():\n    pass\n"
    (backend / "tests" / "unit" / "test_a.py").write_text(source, encoding="utf-8")
    return backend


def run_script(hooks: Path, backend: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--hooks", str(hooks), "--backend", str(backend)],
        capture_output=True, text=True, timeout=180, check=False,
    )


def test_real_hook_filters_are_parsed() -> None:
    filters, skipped = load_script().load_filters(HOOKS)
    assert {f.hook: (f.expression, f.paths) for f in filters} == {
        "engine-tests-on-save": (
            "(engine or adapter or runs or validation or synthetic) and not slow",
            ("tests/unit", "tests/properties"),
        ),
        "schema-tests-on-save": ("(evidence or ingest) and not slow", ("tests/unit", "tests/properties")),
    }
    assert skipped == ["frozen-config-check"]


def test_hooks_fail_on_pytest_exit_code_5() -> None:
    data = json.loads(HOOKS.read_text(encoding="utf-8"))
    commands = {h["name"]: h["action"].get("command", "") for h in data["hooks"]}
    for name in ("engine-tests-on-save", "schema-tests-on-save"):
        assert "-k " not in commands[name]
        assert "-eq 5" in commands[name]
        assert "exit $rc" in commands[name]


def test_filter_that_selects_a_test_passes(tmp_path: Path) -> None:
    backend = make_backend(tmp_path)
    hooks = tmp_path / "hooks.json"
    hooks.write_text(json.dumps({"hooks": [
        hook("a", 'cd backend && pytest -q tests/unit -m "engine"; rc=$?; exit $rc'),
        hook("frozen", "cd backend && pytest -q tests/unit/test_a.py"),
    ]}), encoding="utf-8")
    result = run_script(hooks, backend)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK" in result.stdout and "SKIP  frozen" in result.stdout


def test_filter_that_selects_nothing_fails(tmp_path: Path) -> None:
    backend = make_backend(tmp_path)
    hooks = tmp_path / "hooks.json"
    hooks.write_text(json.dumps({"hooks": [
        hook("good", 'pytest -q tests/unit -m "engine"'),
        hook("empty", 'pytest -q tests/unit -m "evidence or ingest"'),
    ]}), encoding="utf-8")
    result = run_script(hooks, backend)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL  empty" in result.stdout and "selects NO tests" in result.stdout
    assert "OK    good" in result.stdout


def test_unreadable_hooks_file_is_an_error(tmp_path: Path) -> None:
    result = run_script(tmp_path / "missing.json", make_backend(tmp_path))
    assert result.returncode == 2
