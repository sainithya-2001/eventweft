#!/usr/bin/env python3
"""Fail if any pytest `-m` filter used by a Kiro hook selects zero tests.

Reads the hook commands in .kiro/hooks/eventweft-hooks.json, finds each pytest
invocation that has a `-m` expression, and runs the same selection with
`pytest --collect-only` from the backend directory (design section 11.1).

Exit codes: 0 every filter selects at least one test, 1 at least one filter
selects none or pytest fails, 2 the hooks file cannot be read.

Hooks without a `-m` filter (for example the frozen-config check, which names
one file) are listed as skipped, not checked.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HOOKS = REPO_ROOT / ".kiro" / "hooks" / "eventweft-hooks.json"
DEFAULT_BACKEND = REPO_ROOT / "backend"

PYTEST_EXIT_NO_TESTS = 5
_PYTEST_SEGMENT = re.compile(r"\bpytest\s+([^;&|]*)")


@dataclass(frozen=True)
class HookFilter:
    hook: str
    expression: str
    paths: tuple[str, ...]


def parse_hook_command(hook: str, command: str) -> HookFilter | None:
    """Return the `-m` filter and test paths of a hook command, or None if it has no `-m`."""
    match = _PYTEST_SEGMENT.search(command)
    if match is None:
        return None
    tokens = shlex.split(match.group(1))
    expression: str | None = None
    paths: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "-m":
            if index + 1 >= len(tokens):
                return None
            expression = tokens[index + 1]
            index += 2
            continue
        if not token.startswith("-"):
            paths.append(token)
        index += 1
    if expression is None:
        return None
    return HookFilter(hook=hook, expression=expression, paths=tuple(paths))


def load_filters(hooks_file: Path) -> tuple[list[HookFilter], list[str]]:
    """Return (filters, names of command hooks skipped because they have no -m)."""
    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    filters: list[HookFilter] = []
    skipped: list[str] = []
    for hook in data.get("hooks", []):
        action = hook.get("action", {})
        if action.get("type") != "command":
            continue
        name = str(hook.get("name", "<unnamed>"))
        parsed = parse_hook_command(name, str(action.get("command", "")))
        if parsed is None:
            skipped.append(name)
        else:
            filters.append(parsed)
    return filters, skipped


def count_selected(backend: Path, hook_filter: HookFilter) -> tuple[int, int, str]:
    """Return (pytest exit code, number of selected test ids, pytest output)."""
    command = [
        sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
        "-m", hook_filter.expression, *hook_filter.paths,
    ]
    result = subprocess.run(command, cwd=backend, capture_output=True, text=True, check=False)
    output = result.stdout + result.stderr
    selected = sum(1 for line in result.stdout.splitlines() if "::" in line)
    return result.returncode, selected, output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hooks", type=Path, default=DEFAULT_HOOKS)
    parser.add_argument("--backend", type=Path, default=DEFAULT_BACKEND)
    args = parser.parse_args(argv)

    try:
        filters, skipped = load_filters(args.hooks)
    except (OSError, json.JSONDecodeError) as error:
        print(f"ERROR: cannot read hooks file {args.hooks}: {error}", file=sys.stderr)
        return 2

    failed = False
    for hook_filter in filters:
        code, selected, output = count_selected(args.backend, hook_filter)
        label = f"{hook_filter.hook}: -m {hook_filter.expression!r} in {' '.join(hook_filter.paths)}"
        if code == 0 and selected > 0:
            print(f"OK    {label} selects {selected} test(s)")
        elif code == PYTEST_EXIT_NO_TESTS or (code == 0 and selected == 0):
            print(f"FAIL  {label} selects NO tests")
            failed = True
        else:
            print(f"FAIL  {label}: pytest exited with code {code}")
            print(output.rstrip())
            failed = True
    for name in skipped:
        print(f"SKIP  {name}: no -m filter")
    if not filters:
        print("FAIL  no hook with a -m filter was found")
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
