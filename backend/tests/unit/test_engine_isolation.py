"""Engine isolation (requirement 5.3, task 3.5): nothing under engine/ imports domains."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.engine

ENGINE_DIR = Path(__file__).resolve().parents[2] / "eventweft" / "engine"
FORBIDDEN = "eventweft.domains"


def imported_names(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            names.append(base)
            names += [f"{base}.{a.name}" for a in node.names]
    return names


def is_domains(name: str) -> bool:
    bare = name.lstrip(".")
    return (
        bare == FORBIDDEN
        or bare.startswith(FORBIDDEN + ".")
        or bare == "domains"
        or bare.startswith("domains.")
        or name.endswith(".domains")
        or ".domains." in name
    )


def test_engine_modules_exist() -> None:
    assert {p.name for p in ENGINE_DIR.glob("*.py")} >= {"__init__.py", "model.py", "simulate.py"}


def test_no_engine_module_imports_domains() -> None:
    offenders = {
        p.name: [n for n in imported_names(p) if is_domains(n)] for p in sorted(ENGINE_DIR.rglob("*.py"))
    }
    assert {k: v for k, v in offenders.items() if v} == {}


@pytest.mark.parametrize(
    "source",
    [
        "import eventweft.domains",
        "from eventweft.domains.aviation import x",
        "from eventweft import domains",
        "from .. import domains",
        "from ..domains import x",
    ],
)
def test_the_import_check_detects_domains_imports(source: str, tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text(source, encoding="utf-8")
    assert any(is_domains(n) for n in imported_names(f))


def test_importing_and_running_the_engine_loads_no_domains_module() -> None:
    code = (
        "import sys\n"
        "from eventweft.engine import Activity, Model, RateResource, simulate\n"
        "m = Model(t0=0, activities=(Activity('a', 0, 1, 'R'),), rate_resources=(RateResource('R', 60),))\n"
        "simulate(m, [], engine_version='t')\n"
        "bad = [n for n in sys.modules if n == 'eventweft.domains' or n.startswith('eventweft.domains.')]\n"
        "print(bad)\n"
        "sys.exit(1 if bad else 0)\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
