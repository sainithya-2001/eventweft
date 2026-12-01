"""Engine dataclasses and model validation (task 3.1)."""
from __future__ import annotations

from typing import Any

import pytest

from eventweft.engine import (
    Activity,
    FixedKind,
    FixedOutcome,
    Model,
    ModelError,
    RateResource,
    Shock,
    UnitResource,
    simulate,
)

pytestmark = pytest.mark.engine


def model(**over: Any) -> Model:
    args: dict[str, Any] = {
        "t0": 0,
        "activities": (Activity("a", 0, 10, "R", "U"),),
        "unit_resources": (UnitResource("U", 0),),
        "rate_resources": (RateResource("R", 60),),
    }
    args.update(over)
    return Model(**args)


def test_valid_model_is_accepted_and_canonically_ordered() -> None:
    m = model(activities=(Activity("b", 0, 1, "R"), Activity("a", 0, 1, "R")))
    assert [a.id for a in m.activities] == ["a", "b"]


@pytest.mark.parametrize(
    ("over", "text"),
    [
        ({"activities": (Activity("a", 0, 1, "R"), Activity("a", 5, 1, "R"))}, "duplicate activity"),
        ({"unit_resources": (UnitResource("U"), UnitResource("U"))}, "duplicate unit"),
        ({"rate_resources": (RateResource("R", 1), RateResource("R", 2))}, "duplicate rate"),
        ({"activities": (Activity("a", 0, 0, "R"),)}, "duration"),
        ({"activities": (Activity("a", 0, -5, "R"),)}, "duration"),
        ({"rate_resources": (RateResource("R", 0),)}, "rate must be"),
        ({"rate_resources": (RateResource("R", 3601),)}, "rate must be"),
        ({"unit_resources": (UnitResource("U", -1),)}, "min_gap"),
        ({"activities": (Activity("a", 0, 1, "Nope"),)}, "unknown rate resource"),
        ({"activities": (Activity("a", 0, 1, "R", "Nope"),)}, "unknown unit"),
        ({"activities": (Activity("a", 0, 1, "R", None, ("x",)),)}, "needs a unit"),
        ({"fixed_outcomes": (FixedOutcome("zz", FixedKind.REMOVED),)}, "unknown activity"),
        ({"fixed_outcomes": (FixedOutcome("a", FixedKind.DEPARTED),)}, "observed_start"),
        ({"fixed_outcomes": (FixedOutcome("a", FixedKind.REMOVED, 5),)}, "no observed_start"),
        (
            {"fixed_outcomes": (FixedOutcome("a", FixedKind.REMOVED), FixedOutcome("a", FixedKind.DEPARTED, 0))},
            "more than one",
        ),
        ({"state_step": 0}, "state_step"),
    ],
)
def test_invalid_models_are_rejected(over: dict[str, Any], text: str) -> None:
    with pytest.raises(ModelError, match=text):
        model(**over)


def test_rate_bounds_are_inclusive() -> None:
    model(rate_resources=(RateResource("R", 1),))
    model(rate_resources=(RateResource("R", 3600),))


def test_same_id_across_kinds_is_allowed() -> None:
    model(unit_resources=(UnitResource("X"),), rate_resources=(RateResource("X", 60),), activities=())


@pytest.mark.parametrize(
    ("shock", "text"),
    [
        (Shock("s", "U", 0, 10), "unit resources"),
        (Shock("s", "Nope", 0, 10), "unknown rate resource"),
        (Shock("s", "R", 10, 10), "before end"),
        (Shock("s", "R", 11, 10), "before end"),
    ],
)
def test_invalid_shocks_are_rejected(shock: Shock, text: str) -> None:
    with pytest.raises(ModelError, match=text):
        simulate(model(), [shock], engine_version="t")


def test_duplicate_shock_ids_rejected() -> None:
    with pytest.raises(ModelError, match="duplicate shock"):
        simulate(model(), [Shock("s", "R", 0, 5), Shock("s", "R", 9, 12)], engine_version="t")


def test_no_shocks_is_accepted() -> None:
    assert simulate(model(), [], engine_version="t").engine_version == "t"
