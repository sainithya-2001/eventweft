"""Evidence property tests (task 8.4; requirements 1.6, 2.x, 13.1).

Random sequences of operations, some valid and some not, run against an in-memory database. The
checks read the database afterwards, so they hold whatever the operations did.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from hypothesis import event, given, note
from hypothesis import strategies as st
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session

from eventweft.evidence import service
from eventweft.evidence.models import (
    CLASSIFICATIONS,
    MAX_EXCERPT_CHARS,
    Base,
    Claim,
    ClaimAudit,
    ClassificationWriteError,
    Source,
)
from eventweft.evidence.service import EvidenceError, SourceLink

pytestmark = pytest.mark.evidence

SOURCE_IDS = ["s0", "s1", "s2"]
CLAIM_IDS = ["c0", "c1", "c2", "c3"]


@contextmanager
def database() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        for sid, kind in zip(SOURCE_IDS, ["primary", "secondary", "primary"], strict=True):
            service.add_source(session, id=sid, title=f"Title {sid}", publisher="Pub", url=f"https://example.org/{sid}", source_type=kind)
        yield session
    engine.dispose()


links = st.builds(
    SourceLink,
    # Valid values are repeated so that most links, and many claims, are valid.
    source_id=st.sampled_from([*SOURCE_IDS, *SOURCE_IDS, *SOURCE_IDS, "ghost"]),
    locator=st.sampled_from(["", "para 1", "para 2", "line 7", "para 1", "para 2", "line 7"]),
    excerpt=st.sampled_from([None, "", "a short excerpt", "an excerpt", "a short excerpt", "an excerpt", "x" * (MAX_EXCERPT_CHARS + 1)]),
    dataset_ref=st.sampled_from([None, None, None, "data/day.parquet"]),
)
link_lists = st.lists(links, max_size=3)


def try_op(fn: Any, *args: Any, **kwargs: Any) -> bool:
    try:
        fn(*args, **kwargs)
    except EvidenceError:
        return False
    return True


# --- every accepted claim has a valid source ------------------------------------------------------

claim_ops = st.one_of(
    st.tuples(st.just("claim"), st.sampled_from(CLAIM_IDS), link_lists, st.sampled_from([*CLASSIFICATIONS, "reported", "inferred", "bogus"]),
              st.sampled_from(["proposed", "accepted", "accepted", "rejected"])),
    st.tuples(st.just("status"), st.sampled_from(CLAIM_IDS), st.sampled_from(["proposed", "accepted", "rejected", "bogus"])),
)


@given(st.lists(claim_ops, max_size=25))
def test_every_accepted_claim_has_a_valid_source(ops: list[tuple[Any, ...]]) -> None:
    note(repr(ops))
    with database() as s:
        created = rejected = 0
        for op in ops:
            if op[0] == "claim":
                _, cid, ls, cls, status = op
                ok = try_op(
                    service.create_claim, s, id=cid, incident_id="inc", text="A claim.", classification=cls,
                    confidence="medium", sources=ls, status=status, rationale="needed for assumed",
                )  # fmt: skip
                created, rejected = created + ok, rejected + (not ok)
            else:
                try_op(service.set_status, s, op[1], op[2])
        event("some_claims_created") if created else event("no_claim_created")
        if rejected:
            event("some_claims_rejected")
        claims = s.scalars(select(Claim)).all()
        for c in claims:
            rows = service.sources_of(s, c.id)
            assert rows, f"{c.id} has no source"  # holds for every claim, accepted or not
            for r in rows:
                src = s.get(Source, r.source_id)
                assert src is not None and src.url.strip() and src.title.strip() and src.publisher.strip()
                assert r.locator.strip()
                assert (r.excerpt and r.excerpt.strip()) or (r.dataset_ref and r.dataset_ref.strip())
                assert r.excerpt is None or len(r.excerpt) <= MAX_EXCERPT_CHARS
            if c.status == "accepted":
                event("accepted_claim_checked")
        assert {c.classification for c in claims} <= set(CLASSIFICATIONS) - {"confirmed"}


# --- classification changes only through set_classification ----------------------------------------------

class_ops = st.one_of(
    st.tuples(st.just("set"), st.sampled_from(CLAIM_IDS), st.sampled_from([*CLASSIFICATIONS, "confirmed", "confirmed", "bogus"]),
              st.sampled_from(["", "reviewed", "new evidence"]),
              st.sampled_from([None, SourceLink("s1", "p. 2", "extra excerpt"), SourceLink("s0", "p. 9", "again"),
                               SourceLink("s2", "p. 3", "third source")]),
              st.sampled_from([None, "", "checked by hand", "checked by hand"])),
    st.tuples(st.just("direct"), st.sampled_from(CLAIM_IDS), st.sampled_from(CLASSIFICATIONS)),
    st.tuples(st.just("bulk"), st.sampled_from(CLASSIFICATIONS)),
    st.tuples(st.just("construct"), st.sampled_from(CLASSIFICATIONS)),
)


@given(st.lists(class_ops, max_size=30), st.sampled_from(["reported", "inferred", "assumed", "hypothetical"]))
def test_classification_changes_only_through_set_classification(ops: list[tuple[Any, ...]], initial: str) -> None:
    note(repr((initial, ops)))
    with database() as s:
        for cid in CLAIM_IDS:
            service.create_claim(
                s, id=cid, incident_id="inc", text="A claim.", classification=initial, confidence="low",
                sources=[SourceLink("s0", "para 1", "excerpt")], rationale="selected for the model",
            )  # fmt: skip
        expected = dict.fromkeys(CLAIM_IDS, initial)
        successes = 0
        for op in ops:
            if op[0] == "set":
                _, cid, to, reason, extra, rationale = op
                ok = try_op(service.set_classification, s, cid, to, reason, extra_source=extra, reviewer_rationale=rationale)
                if ok:
                    expected[cid] = to
                    successes += 1
                    event("classification_changed")
                    if to == "confirmed":
                        event("confirmed_with_support")
            elif op[0] == "direct":
                with pytest.raises(ClassificationWriteError):
                    s.get(Claim, op[1]).classification = op[2]  # type: ignore[union-attr]
                event("direct_write_refused")
            elif op[0] == "bulk":
                with pytest.raises(ClassificationWriteError):
                    s.execute(update(Claim).values(classification=op[1]))
            else:
                with pytest.raises(ClassificationWriteError):
                    Claim(id="z", incident_id="i", text="t", classification=op[1], status="proposed", entity_ids=[], confidence="low")
            s.expire_all()
            assert {c.id: c.classification for c in s.scalars(select(Claim))} == expected
        audits = s.scalars(select(ClaimAudit)).all()
        assert len(audits) == successes
        for cid in CLAIM_IDS:
            trail = service.audit_trail(s, cid)
            state = initial
            for a in trail:
                assert a.from_classification == state and a.to_classification != state and a.reason.strip()
                assert a.changed_at.tzinfo is not None
                if a.to_classification == "confirmed":
                    # Confirmed always carries an extra source or a reviewer rationale.
                    assert "reviewer rationale:" in a.reason or len(service.sources_of(s, cid)) >= 2
                state = a.to_classification
            assert state == expected[cid]


# --- timeline events come back in UTC order ------------------------------------------------------------------

zones = st.sampled_from([0, -5, -6, -8, 5, 9]).map(lambda h: timezone(timedelta(hours=h)))
timeline_events = st.lists(
    st.tuples(
        st.text(alphabet="aAbB019", min_size=1, max_size=3),
        st.integers(0, 3).map(lambda h: datetime(2023, 1, 11, 12, tzinfo=UTC) + timedelta(hours=h)),  # a few instants, so ties are common
        zones,
    ),
    max_size=12,
    unique_by=lambda t: t[0],
)


@given(timeline_events)
def test_timeline_events_come_back_in_utc_order_with_ties_broken_by_id(events: list[tuple[str, datetime, timezone]]) -> None:
    note(repr(events))
    with database() as s:
        c = service.create_claim(
            s, id="c", incident_id="inc", text="A claim.", classification="reported", confidence="low",
            sources=[SourceLink("s0", "para 1", "excerpt")],
        )  # fmt: skip
        expected = []
        for eid, instant, tz in events:
            moment = instant.astimezone(tz)  # the same instant written in another zone
            service.add_timeline_event(
                s, id=eid, incident_id="inc", time_utc=moment, original_time_text=f"{moment:%H:%M}", original_tz=str(tz), claim_id=c.id
            )  # fmt: skip
            expected.append((instant, eid))
        got = service.list_timeline(s, "inc")
        assert [(e.time_utc, e.id) for e in got] == sorted(expected)
        assert all(e.time_utc.utcoffset() == timedelta(0) for e in got)
        if len({t for t, _ in expected}) < len(expected):
            event("has_time_ties")
        if len({e[2] for e in events}) > 1:
            event("mixed_zones")
