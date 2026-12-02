"""M, D, E and R per airport-hour and for any set of airport-hours, exactly as design 8.1.

Everything here is plain Python on integer seconds and exact fractions. Minutes are `Fraction(seconds, 60)`,
so a sum is exact and is divided by 60 once.

A `Flight` is one scheduled departure, already bucketed to `(airport, k)` and to the UTC hour `h(a, k)`. The
incident day's flights also carry the modelled delay of the two runs. The rules that matter:

- Only eligible flights enter a numerator, observed or modelled, raw or normalized (the same set on both sides).
- A cancelled flight never has a delay. A diverted flight is in the denominator only.
- Raw control mean: sum over the days in C divided by |C|. A control day with no departures contributes 0.
- Normalized control mean: the mean of per-day ratios over the days whose `N_sched > 0`. It is not a ratio of
  sums, and days are not weighted by volume.
- Aggregates add raw values. A normalized aggregate pools minutes and `N_sched` within each day first.
- An undefined value is `None`, never 0.
- The position-unknown variant removes `position_unknown` flights from every numerator, on the incident day and
  on the control days. Denominators and cohort counts are unchanged, and the number removed is reported.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction

from eventweft.validation.cohorts import Cohort, classify

Key = tuple[str, int]  # (airport, local hour index k)
Parts = tuple[int, int, int, int]  # pre_t0_backlog, rotation_wait, outage_hold, capacity_queue, in seconds
COMPONENT_NAMES = ("pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue")
ZERO_PARTS: Parts = (0, 0, 0, 0)


class MetricsError(ValueError):
    """The inputs do not satisfy the design 8.1 rules."""


@dataclass(frozen=True)
class Modelled:
    """The modelled delay of one eligible flight in the baseline (no outage) and the outage run, in seconds."""

    base_s: int
    outage_s: int
    base_parts: Parts = ZERO_PARTS
    outage_parts: Parts = ZERO_PARTS


@dataclass(frozen=True)
class Flight:
    flight_id: str
    airport: str
    k: int
    hour: datetime  # h(a, k), timezone-aware UTC
    cancelled: bool
    diverted: bool
    delay_s: int | None  # observed departure delay, negatives already clipped to 0; None when not valid
    position_unknown: bool = False
    modelled: Modelled | None = None  # incident day only

    @property
    def key(self) -> Key:
        return (self.airport, self.k)

    @property
    def cohort(self) -> Cohort:
        return classify(cancelled=self.cancelled, diverted=self.diverted, has_valid_delay=self.delay_s is not None)

    @property
    def eligible(self) -> bool:
        return self.cohort.eligible == 1


@dataclass(frozen=True)
class Cell:
    """One day's totals for a set of airport-hours."""

    cohort: Cohort = Cohort()
    x_obs_s: int = 0
    x_base_s: int = 0
    x_outage_s: int = 0
    parts_base: Parts = ZERO_PARTS
    parts_outage: Parts = ZERO_PARTS
    removed: int = 0  # eligible flights taken out of the numerators by the position-unknown variant

    def __add__(self, other: Cell) -> Cell:
        return Cell(
            self.cohort + other.cohort,
            self.x_obs_s + other.x_obs_s,
            self.x_base_s + other.x_base_s,
            self.x_outage_s + other.x_outage_s,
            _add_parts(self.parts_base, other.parts_base),
            _add_parts(self.parts_outage, other.parts_outage),
            self.removed + other.removed,
        )


def _add_parts(a: Parts, b: Parts) -> Parts:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3])


EMPTY = Cell()


def tabulate(
    flights: Iterable[Flight], *, exclude_position_unknown: bool = False, incident: bool = False
) -> dict[Key, Cell]:
    """Cohort counts and numerators per airport-hour for one day.

    On the incident day every eligible flight must carry its modelled delays, so the observed and modelled sides
    use the same flights. On a control day no flight may carry any.
    """
    cells: dict[Key, Cell] = {}
    for f in flights:
        cohort = f.cohort
        x_obs = x_base = x_out = 0
        parts_base: Parts = ZERO_PARTS
        parts_out: Parts = ZERO_PARTS
        removed = 0
        if incident:
            if f.eligible and f.modelled is None:
                raise MetricsError(f"{f.flight_id}: an eligible flight has no modelled delay")
            if not f.eligible and f.modelled is not None:
                raise MetricsError(f"{f.flight_id}: a flight that is not eligible has a modelled delay")
        elif f.modelled is not None:
            raise MetricsError(f"{f.flight_id}: a control-day flight has a modelled delay")
        if cohort.eligible:
            if exclude_position_unknown and f.position_unknown:
                removed = 1
            else:
                assert f.delay_s is not None
                if f.delay_s < 0:
                    raise MetricsError(f"{f.flight_id}: the delay must be clipped at 0 before this point")
                x_obs = f.delay_s
                if f.modelled is not None:
                    x_base, x_out = f.modelled.base_s, f.modelled.outage_s
                    parts_base, parts_out = f.modelled.base_parts, f.modelled.outage_parts
        cell = Cell(cohort, x_obs, x_base, x_out, parts_base, parts_out, removed)
        cells[f.key] = cells.get(f.key, EMPTY) + cell
    return cells


def minutes(seconds: int) -> Fraction:
    return Fraction(seconds, 60)


def _mean(values: Sequence[Fraction]) -> Fraction:
    return sum(values, Fraction(0)) / len(values)


@dataclass(frozen=True)
class Metrics:
    """Every value for one set of airport-hours: counts, observed, modelled, errors. Minutes unless said."""

    incident: Cohort
    controls: Mapping[str, Cohort]
    removed_incident: int
    removed_controls: Mapping[str, int]
    # raw
    x_obs: Fraction
    control_x: Mapping[str, Fraction]
    control_mean: Fraction
    control_min: Fraction
    control_max: Fraction
    d_raw: Fraction
    m_raw: Fraction
    e_raw: Fraction
    r_raw: Fraction
    pct_raw: Fraction | None
    x_mod_base: Fraction
    x_mod_outage: Fraction
    # normalized, per scheduled departure; None where undefined
    r_obs: Fraction | None
    control_r: Mapping[str, Fraction]  # only the control days with N_sched > 0
    control_r_mean: Fraction | None
    control_r_min: Fraction | None
    control_r_max: Fraction | None
    d_norm: Fraction | None
    m_norm: Fraction | None
    e_norm: Fraction | None
    r_norm: Fraction | None
    pct_norm: Fraction | None
    parts_base: Parts = field(default=ZERO_PARTS)
    parts_outage: Parts = field(default=ZERO_PARTS)


class Validation:
    """The incident day and the control days C (retained or flagged), ready to be summed over any set of airport-hours."""

    def __init__(
        self,
        incident: Mapping[Key, Cell],
        controls: Mapping[str, Mapping[Key, Cell]],
        hour_of: Mapping[Key, datetime],
        min_abs_d_raw: Fraction,
        min_abs_d_norm: Fraction,
    ) -> None:
        if not controls:
            raise MetricsError("at least one control day is needed")
        self.incident = incident
        self.controls = controls
        self.hour_of = dict(hour_of)
        self.min_abs_d_raw = min_abs_d_raw
        self.min_abs_d_norm = min_abs_d_norm
        used = set(incident) | {k for day in controls.values() for k in day}
        missing = sorted(used - set(self.hour_of))
        if missing:
            raise MetricsError(f"airport-hours without a UTC hour: {missing[:5]}")
        self.keys: list[Key] = sorted(used)
        self._by_hour = self._group_by_hour()

    def _group_by_hour(self) -> dict[datetime, list[Key]]:
        out: dict[datetime, list[Key]] = {}
        for key in self.keys:
            out.setdefault(self.hour_of[key], []).append(key)
        return dict(sorted(out.items()))

    def keys_by_hour(self) -> dict[datetime, list[Key]]:
        return self._by_hour

    def _sum(self, day: Mapping[Key, Cell], keys: Sequence[Key]) -> Cell:
        total = EMPTY
        for key in keys:
            total = total + day.get(key, EMPTY)
        return total

    def metrics(self, keys: Iterable[Key]) -> Metrics:
        keys = list(keys)
        inc = self._sum(self.incident, keys)
        ctrl = {day: self._sum(cells, keys) for day, cells in sorted(self.controls.items())}
        x_obs = minutes(inc.x_obs_s)
        control_x = {day: minutes(c.x_obs_s) for day, c in ctrl.items()}
        control_mean = _mean(list(control_x.values()))  # a day with no departures contributes 0
        d_raw = x_obs - control_mean
        m_raw = minutes(inc.x_outage_s - inc.x_base_s)
        e_raw = m_raw - d_raw
        n_inc = inc.cohort.scheduled
        r_obs = x_obs / n_inc if n_inc > 0 else None
        control_r = {day: control_x[day] / c.cohort.scheduled for day, c in ctrl.items() if c.cohort.scheduled > 0}
        r_mean = _mean(list(control_r.values())) if control_r else None
        d_norm = r_obs - r_mean if r_obs is not None and r_mean is not None else None
        m_norm = m_raw / n_inc if n_inc > 0 else None
        e_norm = m_norm - d_norm if m_norm is not None and d_norm is not None else None
        return Metrics(
            incident=inc.cohort,
            controls={day: c.cohort for day, c in ctrl.items()},
            removed_incident=inc.removed,
            removed_controls={day: c.removed for day, c in ctrl.items()},
            x_obs=x_obs,
            control_x=control_x,
            control_mean=control_mean,
            control_min=min(control_x.values()),
            control_max=max(control_x.values()),
            d_raw=d_raw,
            m_raw=m_raw,
            e_raw=e_raw,
            r_raw=d_raw - m_raw,
            pct_raw=self._pct(e_raw, d_raw, self.min_abs_d_raw),
            x_mod_base=minutes(inc.x_base_s),
            x_mod_outage=minutes(inc.x_outage_s),
            r_obs=r_obs,
            control_r=control_r,
            control_r_mean=r_mean,
            control_r_min=min(control_r.values()) if control_r else None,
            control_r_max=max(control_r.values()) if control_r else None,
            d_norm=d_norm,
            m_norm=m_norm,
            e_norm=e_norm,
            r_norm=d_norm - m_norm if d_norm is not None and m_norm is not None else None,
            pct_norm=self._pct(e_norm, d_norm, self.min_abs_d_norm),
            parts_base=inc.parts_base,
            parts_outage=inc.parts_outage,
        )

    @staticmethod
    def _pct(e: Fraction | None, d: Fraction | None, minimum: Fraction) -> Fraction | None:
        """E / D only where |D| exceeds the configured minimum; otherwise null."""
        if e is None or d is None or abs(d) <= minimum:
            return None
        return e / d

    def airport_hour(self, key: Key) -> Metrics:
        return self.metrics([key])

    def network_hour(self, hour: datetime) -> Metrics:
        return self.metrics(self._by_hour.get(hour, []))

    def window_keys(self, start: datetime, end: datetime) -> list[Key]:
        """Airport-hours whose UTC hour is in the half-open window [start, end)."""
        return [k for k in self.keys if start <= self.hour_of[k] < end]
