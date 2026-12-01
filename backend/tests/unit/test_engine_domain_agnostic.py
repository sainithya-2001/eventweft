"""Non-aviation engine test (task 4.2, requirements 5.4 and 13.5, design 11).

A laboratory: samples (activities) run on analyzers (unit resources with a
cleaning gap) and enter through one loading dock (a rate resource) that a power
outage (a shock) blocks. Expected values were computed by hand and approved
before they were committed. Times are minutes after T0 = 0 with M = 60.

Setup
  dock: 12 per hour, spacing 5 min. Power outage: shock [0, 20) on the dock.
  alpha: cleaning gap 10. beta: cleaning gap 5.

  Sample  Analyzer  Scheduled  Duration  Note
  s0      alpha     -40        60        already started at -40, ends at 20
  s1      alpha       0        30
  s2      beta        5        25
  s3      beta       10        10
  srem    beta       40        10        removed
  s5      beta       60        10        follows the removed sample
  s6      none       12        10

Working, outage run:
  s2 is requested at 5, granted at 20 when the outage ends, and ends at 45.
  s6 is requested at 12 and granted at 25. The dock is next free at 30.
  s0 ends at 20, the instant the outage ends. With gap 10, s1 is ready at 30 and
  is granted at 30. s2 ends at 45, so with gap 5, s3 is ready at 50: granted 50.
  s5 follows the removed sample, so it is assumed ready at 60: granted at 60.
  s1: w = 0, ready 30, rotation_wait 30.
  s2: wait [5,20) = 15, all inside the outage.
  s6: wait [12,25) = 13, hold [12,20) = 8, queue 5.
  s3: w = 10, ready 50, rotation_wait 40.
Working, no-outage run:
  s2 granted at 5 and ends at 30, so s3 is ready at 35 (rotation_wait 25).
  s6 granted at 12. s1 granted at 30 (rotation_wait 30). s5 at 60.
"""
from __future__ import annotations

import ast
import inspect
import json
import random
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

import eventweft.engine as engine_pkg
from eventweft.engine import (
    Activity,
    ChainStatus,
    FixedKind,
    FixedOutcome,
    Model,
    RateResource,
    RunResult,
    Shock,
    UnitResource,
    simulate,
)

pytestmark = [pytest.mark.engine, pytest.mark.synthetic]

M = 60
ENGINE_DIR = Path(engine_pkg.__file__).resolve().parent

# Plain data, so the same model can be rebuilt inside a subprocess.
LAB_SPEC: dict[str, Any] = {
    "t0": 0,
    "rate_resources": [["dock", 12]],
    "unit_resources": [["alpha", 10 * M], ["beta", 5 * M]],
    # id, unit, scheduled start, duration
    "activities": [
        ["s0", "alpha", -40 * M, 60 * M],
        ["s1", "alpha", 0, 30 * M],
        ["s2", "beta", 5 * M, 25 * M],
        ["s3", "beta", 10 * M, 10 * M],
        ["srem", "beta", 40 * M, 10 * M],
        ["s5", "beta", 60 * M, 10 * M],
        ["s6", None, 12 * M, 10 * M],
    ],
    "removed": ["srem"],
    "departed": [["s0", -40 * M]],
    "shocks": [["power_cut", "dock", 0, 20 * M]],
}


def build_model(spec: dict[str, Any]) -> tuple[Model, list[Shock]]:
    model = Model(
        t0=spec["t0"],
        activities=tuple(Activity(i, s, d, "dock", u) for i, u, s, d in spec["activities"]),
        unit_resources=tuple(UnitResource(i, g) for i, g in spec["unit_resources"]),
        rate_resources=tuple(RateResource(i, r) for i, r in spec["rate_resources"]),
        fixed_outcomes=(
            *(FixedOutcome(i, FixedKind.REMOVED) for i in spec["removed"]),
            *(FixedOutcome(i, FixedKind.DEPARTED, s) for i, s in spec["departed"]),
        ),
    )
    return model, [Shock(i, r, a, b) for i, r, a, b in spec["shocks"]]


def lab(with_shock: bool = True) -> RunResult:
    model, shocks = build_model(LAB_SPEC)
    return simulate(model, shocks if with_shock else [], engine_version="test")


# (sim_start, rotation_wait, outage_hold, capacity_queue) in minutes.
EXPECTED_OUTAGE = {
    "s1": (30, 30, 0, 0),
    "s2": (20, 0, 15, 0),
    "s6": (25, 0, 8, 5),
    "s3": (50, 40, 0, 0),
    "s5": (60, 0, 0, 0),
}
EXPECTED_NO_OUTAGE = {
    "s1": (30, 30, 0, 0),
    "s2": (5, 0, 0, 0),
    "s6": (12, 0, 0, 0),
    "s3": (35, 25, 0, 0),
    "s5": (60, 0, 0, 0),
}
EXPECTED_M = {"s1": 0, "s2": 15, "s6": 13, "s3": 15, "s5": 0}


def table(result: RunResult) -> dict[str, tuple[int, ...]]:
    out: dict[str, tuple[int, ...]] = {}
    for a in result.activities:
        if not a.fixed:
            values = (a.sim_start, a.rotation_wait, a.outage_hold, a.capacity_queue)
            assert all(v % M == 0 for v in values)
            out[a.activity_id] = tuple(v // M for v in values)
    return out


# --- hand-computed values ------------------------------------------------------

def test_outage_run_matches_hand_computed_values() -> None:
    assert table(lab(True)) == EXPECTED_OUTAGE


def test_no_outage_run_matches_hand_computed_values() -> None:
    assert table(lab(False)) == EXPECTED_NO_OUTAGE


def test_modelled_effect_per_sample() -> None:
    a, b = table(lab(True)), table(lab(False))
    assert {k: a[k][0] - b[k][0] for k in a} == EXPECTED_M


def test_lab_model_has_the_required_features() -> None:
    result = lab(True)
    by_id = {a.activity_id: a for a in result.activities}
    # Two units with a gap above zero and a non-zero rotation wait.
    assert {u for u, gap in LAB_SPEC["unit_resources"] if gap > 0} == {"alpha", "beta"}
    assert by_id["s1"].rotation_wait > 0 and by_id["s3"].rotation_wait > 0
    # The outage ends at the instant the unit is released: s0 ends at 20.
    assert by_id["s0"].fixed and by_id["s0"].sim_end == 20 * M == LAB_SPEC["shocks"][0][3]
    # One removed activity, absent from the run, and the next sample on its unit.
    assert result.removed_activity_ids == ("srem",) and "srem" not in by_id
    assert by_id["s5"].chain_status is ChainStatus.AFTER_REMOVED
    assert by_id["s6"].chain_status is ChainStatus.NO_UNIT
    assert by_id["s1"].chain_status is ChainStatus.FROM_FIXED


# --- decomposition, determinism, shuffle (way 3) -----------------------------------

@pytest.mark.parametrize("with_shock", [True, False])
def test_decomposition_identities(with_shock: bool) -> None:
    for a in lab(with_shock).activities:
        if a.fixed:
            continue
        parts = (a.pre_t0_backlog, a.rotation_wait, a.outage_hold, a.capacity_queue)
        assert all(isinstance(p, int) and p >= 0 for p in parts)
        assert sum(parts) == a.sim_start - a.scheduled_start
        assert a.rotation_wait + a.outage_hold + a.capacity_queue == a.sim_start - max(a.scheduled_start, 0)
        if not with_shock:
            assert a.outage_hold == 0


def test_repeated_runs_are_byte_identical() -> None:
    assert lab(True).to_json() == lab(True).to_json()


@pytest.mark.parametrize("seed", range(10))
def test_shuffled_input_gives_byte_identical_results(seed: int) -> None:
    rng = random.Random(seed)
    spec = {k: (list(v) if isinstance(v, list) else v) for k, v in LAB_SPEC.items()}
    for key in ("rate_resources", "unit_resources", "activities", "removed", "departed", "shocks"):
        rng.shuffle(spec[key])
    model, shocks = build_model(spec)
    shuffled = simulate(model, shocks, engine_version="test")
    assert shuffled.to_json() == lab(True).to_json()
    assert shuffled.event_trace == lab(True).event_trace


# --- way 1: domains blocked in a subprocess ----------------------------------------

def test_model_runs_with_domains_unimportable() -> None:
    script = "\n".join(
        [
            "from __future__ import annotations",
            "import json, sys",
            "from typing import Any",
            "class Block:",
            "    def find_spec(self, name, path=None, target=None):",
            "        if name == 'eventweft.domains' or name.startswith('eventweft.domains.'):",
            "            raise ImportError('blocked: ' + name)",
            "        return None",
            "sys.meta_path.insert(0, Block())",
            "from eventweft.engine import (Activity, FixedKind, FixedOutcome, Model, RateResource, Shock,",
            "                              UnitResource, simulate)",
            textwrap.dedent(inspect.getsource(build_model)),
            "spec = json.loads(sys.stdin.read())",
            "model, shocks = build_model(spec)",
            "result = simulate(model, shocks, engine_version='test')",
            "try:",
            "    import eventweft.domains",
            "    blocked = False",
            "except ImportError:",
            "    blocked = True",
            "loaded = [n for n in sys.modules if n == 'eventweft.domains' or n.startswith('eventweft.domains.')]",
            "print(json.dumps({'blocked': blocked, 'loaded': loaded, 'result': result.to_json()}))",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        input=json.dumps(LAB_SPEC),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["blocked"] is True, "the blocker did not stop eventweft.domains"
    assert out["loaded"] == []
    assert out["result"] == lab(True).to_json()


# --- way 2: no aviation vocabulary under engine/ --------------------------------------

AVIATION_TERMS = ("flight", "aircraft", "tail", "airport", "departure", "arrival", "notam", "bts", "faa", "iata")
ALLOWED_NAMES = {"rotation_wait", "outage_hold", "capacity_queue"}


def strings_to_check(tree: ast.AST) -> list[str]:
    """Every identifier, attribute, argument, alias, module name, and string constant."""
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.append(node.id)
        elif isinstance(node, ast.Attribute):
            found.append(node.attr)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.append(node.name)
        elif isinstance(node, ast.arg):
            found.append(node.arg)
        elif isinstance(node, ast.keyword) and node.arg is not None:
            found.append(node.arg)
        elif isinstance(node, ast.alias):
            found.append(node.name)
            if node.asname:
                found.append(node.asname)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append(node.value)
    return found


def aviation_hits(source: str) -> list[tuple[str, str]]:
    hits = []
    for text in strings_to_check(ast.parse(source)):
        cleaned = text.lower()
        for allowed in ALLOWED_NAMES:
            cleaned = cleaned.replace(allowed, "")
        hits += [(term, text) for term in AVIATION_TERMS if term in cleaned]
    return hits


def test_engine_modules_contain_no_aviation_vocabulary() -> None:
    files = sorted(ENGINE_DIR.rglob("*.py"))
    assert files
    hits = {p.name: aviation_hits(p.read_text(encoding="utf-8")) for p in files}
    assert {k: v for k, v in hits.items() if v} == {}


@pytest.mark.parametrize(
    "source",
    [
        "flight_count = 1",
        "obj.airport",
        "def f(tail_number): pass",
        "x = 'FAA ground stop'",
        "class AircraftUnit: pass",
        "'''Docstring about arrival times'''",
        "from m import iata_code",
    ],
)
def test_the_scan_detects_planted_terms(source: str) -> None:
    assert aviation_hits(source)


def test_the_scan_allows_the_generic_delay_names() -> None:
    assert aviation_hits("rotation_wait = outage_hold + capacity_queue") == []
