"""Freeze preconditions (design section 7, step 1; requirements 1.7 and 7.10).

Only the precondition check lives here for now. Running the baseline and
writing the frozen record belong to the freeze checkpoint (task 11).
"""
from __future__ import annotations

from pathlib import Path

from eventweft.config import CONFIG_PATH, ReplayConfig, is_unset, load_config


class FreezeRefused(Exception):
    """Raised when the configuration still has unset or TODO values."""

    def __init__(self, blockers: list[str]) -> None:
        self.blockers = blockers
        super().__init__("cannot freeze: " + "; ".join(blockers))


def freeze_blockers(config: ReplayConfig) -> list[str]:
    """Every unset or TODO value that blocks freezing, as readable paths."""
    out: list[str] = []
    gs = config.ground_stop
    for c in gs.candidates:
        if is_unset(c.source_id):
            out.append(f"ground_stop.candidates[{c.label}].source_id")
        for side, t in (("start", c.start), ("end", c.end)):
            if t is not None and t.precision != "exact_minute" and is_unset(t.note):
                out.append(f"ground_stop.candidates[{c.label}].{side}.note")
    for r in config.sensitivity_variants.staggered_release:
        if is_unset(r.source_id):
            out.append(f"sensitivity_variants.staggered_release[{r.label}].source_id")
        if r.precision != "exact_minute" and is_unset(r.note):
            out.append(f"sensitivity_variants.staggered_release[{r.label}].note")
    if is_unset(gs.selected.start_utc):
        out.append("ground_stop.selected.start_utc")
    if is_unset(gs.selected.end_utc):
        out.append("ground_stop.selected.end_utc")
    if is_unset(gs.selected.rationale):
        out.append("ground_stop.selected.rationale")
    for d in config.days.control_day_decisions:
        if is_unset(d.decision):
            out.append(f"days.control_day_decisions[{d.day}].decision")
        if is_unset(d.reason):
            out.append(f"days.control_day_decisions[{d.day}].reason")
    v = config.validation
    for name in (
        "summary_window_utc",
        "recovery_threshold_raw_min_per_hour",
        "recovery_threshold_norm_min_per_departure",
        "min_abs_D_raw_for_percentage_error",
        "min_abs_D_norm_for_percentage_error",
    ):
        if is_unset(getattr(v, name)):
            out.append(f"validation.{name}")
    return out


def require_freezable(path: Path = CONFIG_PATH) -> ReplayConfig:
    """Load the config and return it, or raise FreezeRefused listing every blocker."""
    config = load_config(path)
    blockers = freeze_blockers(config)
    if blockers:
        raise FreezeRefused(blockers)
    return config
