"""simulate(): one SimPy coordinator, five phases per instant (design 5.2, 5.2a, 5.2b).

SimPy supplies the clock only. No ordering uses Resource or PriorityResource.
At each instant the coordinator runs the phases in order and, inside a phase,
processes items in the phase key order, so no outcome depends on SimPy's own
tie-breaking.
"""
from __future__ import annotations

import heapq
import json
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Generator, Iterable
from dataclasses import dataclass
from typing import Any

import simpy

from eventweft.engine.model import (
    Activity,
    ActivityResult,
    AvailabilityBasis,
    ChainStatus,
    FixedKind,
    Model,
    RateResource,
    ResourceReport,
    ResourceSample,
    ResourceState,
    RunResult,
    Shock,
    validate_shocks,
)

SECONDS_PER_HOUR = 3600

# Phase numbers (design 5.2a).
PHASE_SHOCK_END = 0
PHASE_SHOCK_START = 1
PHASE_RELEASE = 2
PHASE_REQUEST = 3
PHASE_GRANT = 4


def grant_spacing(rate_per_hour: int) -> int:
    """`ceil(3600 / rate)` in integer arithmetic."""
    return -(-SECONDS_PER_HOUR // rate_per_hour)


@dataclass
class _ActState:
    spec: Activity
    fixed_start: int | None
    status: ChainStatus
    basis: AvailabilityBasis
    gap: int
    pred_id: str | None  # set only when the unit waits on this predecessor
    unit_ready: int
    ready: int
    sim_start: int | None = None

    @property
    def sim_end(self) -> int | None:
        return None if self.sim_start is None else self.sim_start + self.spec.duration


def _merged_spans(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Union of half-open windows. Touching windows act as one."""
    spans: list[list[int]] = []
    for start, end in sorted(windows):
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return [(a, b) for a, b in spans]


def _overlap(a: int, b: int, spans: list[tuple[int, int]]) -> int:
    """Length of [a, b) inside the union of spans."""
    total = 0
    for s, e in spans:
        lo, hi = max(a, s), min(b, e)
        if hi > lo:
            total += hi - lo
    return total


def _classify(model: Model) -> tuple[dict[str, _ActState], list[str]]:
    """Chain status and availability basis per non-removed activity (design 5.2b)."""
    fixed = {f.activity_id: f for f in model.fixed_outcomes}
    gaps = {u.id: u.min_gap for u in model.unit_resources}
    removed = sorted(a for a, f in fixed.items() if f.kind is FixedKind.REMOVED)
    by_unit: dict[str, list[Activity]] = defaultdict(list)
    for a in model.activities:
        if a.unit_id is not None:
            by_unit[a.unit_id].append(a)
    states: dict[str, _ActState] = {}

    def make(a: Activity, status: ChainStatus, basis: AvailabilityBasis, pred: str | None) -> None:
        f = fixed.get(a.id)
        states[a.id] = _ActState(
            spec=a,
            fixed_start=f.observed_start if f is not None else None,
            status=status,
            basis=basis,
            gap=gaps.get(a.unit_id, 0) if a.unit_id is not None else 0,
            pred_id=pred,
            unit_ready=a.scheduled_start,
            ready=a.scheduled_start,
        )

    for a in model.activities:
        f = fixed.get(a.id)
        if a.unit_id is None and not (f is not None and f.kind is FixedKind.REMOVED):
            make(a, ChainStatus.NO_UNIT, AvailabilityBasis.UNCONSTRAINED, None)
    for chain in by_unit.values():
        chain.sort(key=lambda x: (x.scheduled_start, x.id))
        prev: Activity | None = None
        for a in chain:
            f = fixed.get(a.id)
            if f is not None and f.kind is FixedKind.REMOVED:
                prev = a
                continue
            if prev is None:
                # A declared break counts even with no earlier activity on the unit: the adapter knows of an earlier
                # row that is not part of the run (design 5.2b). Timing is the same either way.
                status = ChainStatus.BROKEN if a.chain_break_reasons else ChainStatus.CHAIN_START
                make(a, status, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START, None)
            else:
                pf = fixed.get(prev.id)
                if pf is not None and pf.kind is FixedKind.REMOVED:
                    make(a, ChainStatus.AFTER_REMOVED, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START, None)
                elif a.chain_break_reasons:
                    make(a, ChainStatus.BROKEN, AvailabilityBasis.ASSUMED_AT_SCHEDULED_START, None)
                elif pf is not None and pf.kind is FixedKind.DEPARTED:
                    make(a, ChainStatus.FROM_FIXED, AvailabilityBasis.PREDECESSOR_END_PLUS_GAP, prev.id)
                else:
                    make(a, ChainStatus.FROM_SIMULATED, AvailabilityBasis.PREDECESSOR_END_PLUS_GAP, prev.id)
            prev = a
    return states, removed


class _Coordinator:
    def __init__(self, model: Model, shocks: tuple[Shock, ...]) -> None:
        self.model = model
        self.t0 = model.t0
        self.states, self.removed = _classify(model)
        self.rates: dict[str, RateResource] = {r.id: r for r in model.rate_resources}
        self.rate_ids = sorted(self.rates)
        self.spacing = {r.id: grant_spacing(r.rate_per_hour) for r in model.rate_resources}
        self.windows: dict[str, list[tuple[int, int]]] = {rid: [] for rid in self.rates}
        self.shock_starts: dict[int, list[tuple[str, str]]] = defaultdict(list)
        self.shock_ends: dict[int, list[tuple[str, str]]] = defaultdict(list)
        for s in shocks:
            self.windows[s.resource_id].append((s.start, s.end))
            self.shock_starts[s.start].append((s.resource_id, s.id))
            self.shock_ends[s.end].append((s.resource_id, s.id))
        self.spans = {rid: _merged_spans(w) for rid, w in self.windows.items()}
        self.successor: dict[str, str] = {
            st.pred_id: aid for aid, st in self.states.items() if st.pred_id is not None
        }
        self.next_free = {rid: self.t0 for rid in self.rates}
        self.release_at: dict[str, int | None] = {rid: None for rid in self.rates}
        self.queues: dict[str, list[tuple[int, int, str]]] = {rid: [] for rid in self.rates}
        self.pending_requests: dict[int, list[str]] = defaultdict(list)
        self.completions: dict[int, list[str]] = defaultdict(list)
        self.instants: list[int] = []
        self.known: set[int] = set()
        self.ordinals: dict[tuple[str, str], int] = defaultdict(int)
        self.trace: list[str] = []
        self.history: dict[str, tuple[list[int], list[int]]] = {rid: ([], []) for rid in self.rates}
        self.last_instant = self.t0

    # -- helpers ----------------------------------------------------------
    def push(self, t: int) -> None:
        if t not in self.known:
            self.known.add(t)
            heapq.heappush(self.instants, t)

    def blocked(self, rid: str, t: int) -> bool:
        return any(s <= t < e for s, e in self.spans[rid])

    def span_end(self, rid: str, t: int) -> int:
        for s, e in self.spans[rid]:
            if s <= t < e:
                return e
        raise AssertionError("not blocked")

    def record(self, t: int, phase: int, phase_key: tuple[Any, ...], kind: str, entity: str) -> None:
        ordinal = self.ordinals[(kind, entity)]
        self.ordinals[(kind, entity)] = ordinal + 1
        self.trace.append(
            json.dumps([t, phase, list(phase_key), kind, entity, ordinal], separators=(",", ":"), ensure_ascii=False)
        )

    def schedule_request(self, st: _ActState, now: int | None) -> None:
        # A request that is ready before T0 enters the queue at T0 but keeps its true ready as its key.
        when = max(st.ready, self.t0)
        self.pending_requests[when].append(st.spec.id)
        if now is None or when > now:
            self.push(when)

    # -- run --------------------------------------------------------------
    def start_instants(self) -> int:
        self.push(self.t0)
        for t in (*self.shock_starts, *self.shock_ends):
            self.push(t)
        for aid, st in sorted(self.states.items()):
            if st.fixed_start is not None:
                end = st.fixed_start + st.spec.duration
                st.sim_start = st.fixed_start
                st.ready = st.fixed_start
                st.unit_ready = st.fixed_start
                self.completions[end].append(aid)
                self.push(end)
            elif st.pred_id is None:
                self.schedule_request(st, None)
        return min(self.instants)

    def run(self, env: simpy.Environment) -> Generator[simpy.Event, None, None]:
        while self.instants:
            t = heapq.heappop(self.instants)
            yield env.timeout(t - env.now)
            self.process(t)
            self.last_instant = t

    def process(self, t: int) -> None:
        for rid, sid in sorted(self.shock_ends.get(t, ())):
            self.record(t, PHASE_SHOCK_END, (rid, sid), "shock_end", sid)
        for rid, sid in sorted(self.shock_starts.get(t, ())):
            self.record(t, PHASE_SHOCK_START, (rid, sid), "shock_start", sid)
        # Phase 2: completions first (by activity id), then resource releases (by resource id).
        for aid in sorted(self.completions.pop(t, ())):
            self.record(t, PHASE_RELEASE, (0, aid), "activity_end", aid)
            nxt = self.successor.get(aid)
            if nxt is not None:
                st = self.states[nxt]
                if st.fixed_start is None:
                    st.unit_ready = t + st.gap
                    st.ready = max(st.spec.scheduled_start, st.unit_ready)
                    self.schedule_request(st, t)
        for rid in self.rate_ids:
            if self.release_at[rid] == t:
                self.release_at[rid] = None
                self.record(t, PHASE_RELEASE, (1, rid), "resource_release", rid)
        # Phase 3: queue requests by (ready, scheduled_start, activity_id).
        ids = self.pending_requests.pop(t, [])
        for aid in sorted(ids, key=lambda a: (self.states[a].ready, self.states[a].spec.scheduled_start, a)):
            st = self.states[aid]
            key = (st.ready, st.spec.scheduled_start, aid)
            self.record(t, PHASE_REQUEST, key, "request", aid)
            heapq.heappush(self.queues[st.spec.rate_resource_id], key)
        # Phase 4: at most one grant per resource, resources in id order.
        for rid in self.rate_ids:
            queue = self.queues[rid]
            blocked = self.blocked(rid, t)
            if queue and not blocked and t >= self.next_free[rid]:
                key = heapq.heappop(queue)
                st = self.states[key[2]]
                self.record(t, PHASE_GRANT, (rid, *key), "grant", rid)
                st.sim_start = t
                end = t + st.spec.duration
                self.completions[end].append(key[2])
                self.push(end)
                self.next_free[rid] = t + self.spacing[rid]
                self.release_at[rid] = self.next_free[rid]
                self.push(self.next_free[rid])
            if queue:
                wake = max(self.next_free[rid], self.span_end(rid, t)) if blocked else self.next_free[rid]
                self.push(wake)
            times, lengths = self.history[rid]
            times.append(t)
            lengths.append(len(queue))

    # -- results ----------------------------------------------------------
    def activity_results(self) -> tuple[ActivityResult, ...]:
        out: list[ActivityResult] = []
        for aid in sorted(self.states):
            st = self.states[aid]
            assert st.sim_start is not None and st.sim_end is not None, f"activity {aid!r} never started"
            if st.fixed_start is not None:
                pre = rot = hold = cq = 0
            else:
                s = st.spec.scheduled_start
                w = max(s, self.t0)
                base = max(st.ready, w)
                pre = w - s
                rot = max(0, st.ready - w)
                hold = _overlap(base, st.sim_start, self.spans[st.spec.rate_resource_id])
                cq = (st.sim_start - base) - hold
            out.append(
                ActivityResult(
                    activity_id=aid,
                    fixed=st.fixed_start is not None,
                    scheduled_start=st.spec.scheduled_start,
                    unit_ready=st.unit_ready,
                    ready=st.ready,
                    sim_start=st.sim_start,
                    sim_end=st.sim_end,
                    pre_t0_backlog=pre,
                    rotation_wait=rot,
                    outage_hold=hold,
                    capacity_queue=cq,
                    chain_status=st.status,
                    availability_basis=st.basis,
                    chain_break_reasons=st.spec.chain_break_reasons if st.status is ChainStatus.BROKEN else (),
                )
            )
        return tuple(out)

    def resource_reports(self) -> tuple[ResourceReport, ...]:
        step = self.model.state_step
        n = -(-(max(self.last_instant, self.t0) - self.t0) // step)
        sample_times = [self.t0 + k * step for k in range(n + 1)]
        reports: list[ResourceReport] = []
        for rid in self.rate_ids:
            times, lengths = self.history[rid]
            spans = self.spans[rid]

            def queue_at(t: int, times: list[int] = times, lengths: list[int] = lengths) -> int:
                i = bisect_right(times, t) - 1
                return lengths[i] if i >= 0 else 0

            recovery: list[int | None] = []
            for _, end in spans:
                recovery.append(
                    next((t for t in sample_times if t >= end and not self.blocked(rid, t) and queue_at(t) == 0), None)
                )
            samples: list[ResourceSample] = []
            for t in sample_times:
                if self.blocked(rid, t):
                    state = ResourceState.DISRUPTED
                elif not any(end <= t for _, end in spans):  # no shock has ended yet
                    state = ResourceState.OPERATIONAL
                elif queue_at(t) > 0:
                    state = ResourceState.RECOVERING
                else:
                    state = ResourceState.RESTORED
                samples.append(ResourceSample(t, state, queue_at(t)))
            reports.append(ResourceReport(rid, tuple(samples), tuple(recovery)))
        return tuple(reports)


def simulate(model: Model, shocks: Iterable[Shock], *, engine_version: str) -> RunResult:
    """Run the model once. Deterministic: no randomness, canonical ordering throughout."""
    ordered = validate_shocks(model, shocks)
    coord = _Coordinator(model, ordered)
    env = simpy.Environment(initial_time=coord.start_instants())
    env.process(coord.run(env))
    env.run()
    return RunResult(
        engine_version=engine_version,
        t0=model.t0,
        activities=coord.activity_results(),
        removed_activity_ids=tuple(coord.removed),
        resources=coord.resource_reports(),
        event_trace=tuple(coord.trace),
    )
