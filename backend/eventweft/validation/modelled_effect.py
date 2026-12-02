"""M, the modelled effect of a shock: S_outage minus S_no_outage (design 8.1, validation protocol).

Delay is `max(0, sim_start - scheduled_start)` in integer seconds, so sums are exact. A per-activity
effect is the difference of those delays between the two runs. The bucket sums add the effects of the
activities in each bucket, so the sum over all buckets equals the sum over all activities.

Cohort rules (eligible flights, cancelled and diverted counts, normalization) belong to task 12.
Here the activities of a run are exactly the flights the engine simulated or took as departed.
"""
from __future__ import annotations

from collections.abc import Hashable, Mapping
from typing import TypeVar

from eventweft.engine import ActivityResult, RunResult

B = TypeVar("B", bound=Hashable)


class EffectError(ValueError):
    """The two runs do not describe the same set of activities."""


def delay_seconds(activity: ActivityResult) -> int:
    return max(0, activity.sim_start - activity.scheduled_start)


def effect_per_activity(outage: RunResult, baseline: RunResult) -> dict[str, int]:
    """M per activity in seconds, keyed by activity id in sorted order."""
    a = {x.activity_id: x for x in outage.activities}
    b = {x.activity_id: x for x in baseline.activities}
    if a.keys() != b.keys():
        raise EffectError(f"runs differ in activities: {sorted(a.keys() ^ b.keys())}")
    return {i: delay_seconds(a[i]) - delay_seconds(b[i]) for i in sorted(a)}


def effect_by_bucket(effect: Mapping[str, int], bucket_of: Mapping[str, B]) -> dict[B, int]:
    """Add per-activity effects into buckets. Every activity needs a bucket; a bucket with no effect is 0."""
    missing = sorted(set(effect) - set(bucket_of))
    if missing:
        raise EffectError(f"activities without a bucket: {missing}")
    totals: dict[B, int] = {}
    for activity_id in sorted(effect):
        bucket = bucket_of[activity_id]
        totals[bucket] = totals.get(bucket, 0) + effect[activity_id]
    return totals