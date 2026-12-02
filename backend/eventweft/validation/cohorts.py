"""The six cohort counts of design 8.1 and the rule that puts one flight in them.

    Sched      every scheduled departure, whatever happened to it
    Cancelled  Cancelled = 1
    Operated   Sched minus Cancelled (diverted flights are operated)
    Diverted   Operated with Diverted = 1
    Missing    Operated, not diverted, without a valid DepDelayMinutes
    Eligible   Operated, not diverted, with a valid DepDelayMinutes

Identities, checked every time a Cohort is built:
    scheduled = cancelled + operated
    operated  = diverted + missing + eligible
"""
from __future__ import annotations

from dataclasses import dataclass

COHORT_NAMES = ("scheduled", "cancelled", "operated", "diverted", "missing", "eligible")


class CohortError(ValueError):
    """A flight or a count breaks the cohort rules."""


@dataclass(frozen=True)
class Cohort:
    scheduled: int = 0
    cancelled: int = 0
    operated: int = 0
    diverted: int = 0
    missing: int = 0
    eligible: int = 0

    def __post_init__(self) -> None:
        if min(self.as_tuple()) < 0:
            raise CohortError(f"negative count: {self}")
        if self.scheduled != self.cancelled + self.operated:
            raise CohortError(f"scheduled != cancelled + operated: {self}")
        if self.operated != self.diverted + self.missing + self.eligible:
            raise CohortError(f"operated != diverted + missing + eligible: {self}")

    def as_tuple(self) -> tuple[int, int, int, int, int, int]:
        return (self.scheduled, self.cancelled, self.operated, self.diverted, self.missing, self.eligible)

    def as_list(self) -> list[int]:
        return list(self.as_tuple())

    def __add__(self, other: Cohort) -> Cohort:
        a, b = self.as_tuple(), other.as_tuple()
        return Cohort(*(x + y for x, y in zip(a, b, strict=True)))


def classify(*, cancelled: bool, diverted: bool, has_valid_delay: bool) -> Cohort:
    """The cohort counts of one scheduled departure. A cancelled flight has no delay, valid or not."""
    if cancelled and diverted:
        raise CohortError("a flight cannot be both cancelled and diverted")
    if cancelled:
        return Cohort(scheduled=1, cancelled=1)
    if diverted:
        return Cohort(scheduled=1, operated=1, diverted=1)
    if has_valid_delay:
        return Cohort(scheduled=1, operated=1, eligible=1)
    return Cohort(scheduled=1, operated=1, missing=1)
