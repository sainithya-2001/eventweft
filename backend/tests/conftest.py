"""Shared pytest configuration (design section 11.1).

This is the only place Hypothesis profiles are registered and selected.
Select a profile with the HYPOTHESIS_PROFILE environment variable; it
defaults to `fast` when unset, and any other unknown value is an error.
"""

from __future__ import annotations

import os

import pytest
from hypothesis import settings

PROFILE_ENV_VAR = "HYPOTHESIS_PROFILE"
PROFILE_KEY = pytest.StashKey[str]()
DEFAULT_PROFILE = "fast"

# `print_blob` makes failures print the reproduction blob (design 11.1).
PROFILES: dict[str, dict[str, object]] = {
    "fast": {"max_examples": 25, "deadline": None, "derandomize": True, "print_blob": True},
    "full": {"max_examples": 500, "deadline": None, "derandomize": False, "print_blob": True},
}

# Must match the markers declared in backend/pytest.ini (checked by a unit test).
AREA_MARKERS = frozenset(
    {"engine", "adapter", "runs", "validation", "synthetic", "evidence", "ingest", "config"}
)

for _name, _kwargs in PROFILES.items():
    settings.register_profile(_name, **_kwargs)


def _selected_profile() -> str:
    name = os.environ.get(PROFILE_ENV_VAR, DEFAULT_PROFILE)
    if name not in PROFILES:
        raise pytest.UsageError(
            f"Unknown {PROFILE_ENV_VAR}={name!r}. Registered profiles: {', '.join(sorted(PROFILES))}."
        )
    return name


def pytest_configure(config: pytest.Config) -> None:
    try:
        option = config.getoption("--hypothesis-profile")
    except ValueError:
        option = None
    if option:
        raise pytest.UsageError(
            f"--hypothesis-profile is not supported. Set {PROFILE_ENV_VAR} instead."
        )
    name = _selected_profile()
    config.stash[PROFILE_KEY] = name
    settings.load_profile(name)


def pytest_report_header(config: pytest.Config) -> str:
    name = config.stash[PROFILE_KEY]
    active = settings.default
    return (
        f"hypothesis profile: {name} "
        f"(max_examples={active.max_examples}, derandomize={active.derandomize})"
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Fail the session if any collected test lacks an area marker.

    Runs before `-m` deselection so the check covers every collected test.
    """
    missing = sorted(
        item.nodeid
        for item in items
        if not AREA_MARKERS.intersection(mark.name for mark in item.iter_markers())
    )
    if missing:
        listed = "\n  ".join(missing)
        raise pytest.UsageError(
            f"Tests without an area marker ({', '.join(sorted(AREA_MARKERS))}):\n  {listed}"
        )
