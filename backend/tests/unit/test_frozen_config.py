"""Frozen-configuration guard (requirement 7.4). Skips in the template state."""
from __future__ import annotations

import pytest

from eventweft.config import FROZEN_RECORD_PATH, config_state, frozen_hash_problem

pytestmark = pytest.mark.config


def test_config_hash_matches_frozen_record() -> None:
    if config_state() == "template":
        pytest.skip(f"template state: no frozen record at {FROZEN_RECORD_PATH}")
    problem = frozen_hash_problem()
    assert problem is None, problem
