"""Evidence models and service (tasks 8.1 and 8.2; requirements 1.5, 1.6, 2.x; steering: evidence integrity)."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.orm import Session

from eventweft.evidence import service
from eventweft.evidence.models import (
    AuditImmutableError,
    Base,
    Claim,
    ClaimAudit,
    ClassificationWriteError,
    Source,
)
from eventweft.evidence.seed import load_seed, read_seed
from eventweft.evidence.service import EvidenceError, SourceLink

pytestmark = pytest.mark.evidence

NOW = datetime(2023, 3, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        service.add_source(s, id="p1", title="Primary", publisher="Agency", url="https://example.org/p1", source_type="primary")
        service.add_source(s, id="p2", title="Second", publisher="Agency", url="https://example.org/p2", source_type="primary")
        service.add_source(s, id="n1", title="News", publisher="Paper", url="https://example.org/n1",
                           source_type="secondary", retrieved_on=date(2023, 3, 1))  # fmt: skip
        yield s
    engine.dispose()


def link(source: str = "p1", locator: str = "para 2", excerpt: str | None = "a short excerpt") -> SourceLink:
    return SourceLink(source, locator, excerpt)


def claim(session: Session, id: str = "c1", **kw: object) -> Claim:
    args: dict[str, object] = {
        "id": id, "incident_id": "inc", "text": "The ground stop began.", "classification": "reported",
        "confidence": "medium", "sources": [link()],
    }  # fmt: skip
    args.update(kw)
    return service.create_claim(session, **args)  # type: ignore[arg-type]


# --- sources -----------------------------------------------------------------------------

def test_sources_keep_type_and_retrieval_date(session: Session) -> None:
    n1 = session.get(Source, "n1")
    assert n1 is not None and n1.source_type == "secondary" and n1.retrieved_on == date(2023, 3, 1)
    assert session.get(Source, "p1").retrieved_on is None  # type: ignore[union-attr]


def test_source_validation(session: Session) -> None:
    with pytest.raises(EvidenceError, match="source_type"):
        service.add_source(session, id="x", title="t", publisher="p", url="u", source_type="tertiary")
    with pytest.raises(EvidenceError, match="url"):
        service.add_source(session, id="x", title="t", publisher="p", url=" ", source_type="primary")


# --- claims need sources -----------------------------------------------------------------------

def test_a_claim_without_a_source_is_rejected_and_nothing_is_stored(session: Session) -> None:
    with pytest.raises(EvidenceError, match="at least one source"):
        claim(session, sources=[])
    assert session.scalars(select(Claim)).all() == []


@pytest.mark.parametrize(
    ("bad", "text"),
    [
        (SourceLink("nope", "p1", "x"), "unknown source"),
        (SourceLink("p1", "  ", "x"), "locator"),
        (SourceLink("p1", "p1", None, None), "excerpt or a dataset"),
        (SourceLink("p1", "p1", "x" * 301), "limited to 300"),
    ],
)
def test_invalid_source_links_are_rejected(session: Session, bad: SourceLink, text: str) -> None:
    with pytest.raises(EvidenceError, match=text):
        claim(session, sources=[link(), bad])
    assert session.scalars(select(Claim)).all() == []


def test_a_dataset_reference_can_replace_an_excerpt(session: Session) -> None:
    c = claim(session, sources=[SourceLink("p1", "row 4", None, "data/normalized/2023-01-11.parquet")])
    assert service.sources_of(session, c.id)[0].dataset_ref.endswith(".parquet")  # type: ignore[union-attr]


def test_the_same_source_and_locator_cannot_be_linked_twice(session: Session) -> None:
    with pytest.raises(EvidenceError, match="twice"):
        claim(session, sources=[link(), link()])
    claim(session, sources=[link(), link(locator="para 3")])  # a different locator is a different link


def test_a_claim_keeps_its_fields_and_links(session: Session) -> None:
    c = claim(
        session, valid_time="2023-01-11T12:15:00Z", entity_ids=["incident:x"], uncertainty_note="approximate",
        sources=[link("p1"), link("n1", "line 3", "corroborating text")],
    )  # fmt: skip
    assert (c.classification, c.status, c.confidence, c.entity_ids) == ("reported", "proposed", "medium", ["incident:x"])
    assert [(s.source_id, s.locator, s.excerpt) for s in service.sources_of(session, c.id)] == [
        ("n1", "line 3", "corroborating text"), ("p1", "para 2", "a short excerpt"),
    ]  # fmt: skip


def test_creation_rules_for_classification(session: Session) -> None:
    with pytest.raises(EvidenceError, match="cannot start as confirmed"):
        claim(session, classification="confirmed")
    with pytest.raises(EvidenceError, match="rationale"):
        claim(session, classification="assumed")
    claim(session, id="ok", classification="assumed", rationale="why this candidate")
    for bad in ({"classification": "certain"}, {"confidence": "sure"}, {"status": "maybe"}):
        with pytest.raises(EvidenceError):
            claim(session, id="bad", **bad)


def test_accepting_needs_a_source_and_works_with_one(session: Session) -> None:
    c = claim(session)
    assert service.set_status(session, c.id, "accepted").status == "accepted"
    with pytest.raises(EvidenceError):
        service.set_status(session, c.id, "certain")


# --- the one door to classification -----------------------------------------------------------------

def test_direct_assignment_is_refused(session: Session) -> None:
    c = claim(session)
    with pytest.raises(ClassificationWriteError):
        c.classification = "confirmed"
    assert c.classification == "reported"


def test_constructor_and_bulk_update_are_refused(session: Session) -> None:
    with pytest.raises(ClassificationWriteError):
        Claim(id="x", incident_id="i", text="t", classification="reported", status="proposed",
              entity_ids=[], confidence="low")  # fmt: skip
    c = claim(session)
    with pytest.raises(ClassificationWriteError):
        session.execute(update(Claim).values(classification="confirmed"))
    with pytest.raises(ClassificationWriteError):
        session.execute(update(Claim).where(Claim.id == c.id).values(status="rejected"))
    assert service.audit_trail(session, c.id) == []


def test_set_classification_writes_an_audit_row(session: Session) -> None:
    c = claim(session)
    audit = service.set_classification(session, c.id, "inferred", "reclassified after review", changed_at=NOW)
    assert (audit.from_classification, audit.to_classification, audit.reason) == ("reported", "inferred", "reclassified after review")
    assert audit.changed_at == NOW and c.classification == "inferred"
    assert [a.to_classification for a in service.audit_trail(session, c.id)] == ["inferred"]


def test_set_classification_validation(session: Session) -> None:
    c = claim(session)
    with pytest.raises(EvidenceError, match="reason"):
        service.set_classification(session, c.id, "inferred", " ")
    with pytest.raises(EvidenceError, match="already reported"):
        service.set_classification(session, c.id, "reported", "same")
    with pytest.raises(EvidenceError, match="classification must be"):
        service.set_classification(session, c.id, "certain", "r")
    with pytest.raises(EvidenceError, match="timezone-aware"):
        service.set_classification(session, c.id, "inferred", "r", changed_at=datetime(2023, 1, 1))
    with pytest.raises(EvidenceError, match="unknown claim"):
        service.set_classification(session, "ghost", "inferred", "r")
    assert c.classification == "reported" and service.audit_trail(session, c.id) == []


def test_inferred_never_becomes_confirmed_without_an_extra_source_or_a_rationale(session: Session) -> None:
    c = claim(session, classification="inferred")
    with pytest.raises(EvidenceError, match="extra source or a reviewer rationale"):
        service.set_classification(session, c.id, "confirmed", "looks right")
    assert c.classification == "inferred"
    with pytest.raises(EvidenceError, match="must be new"):
        service.set_classification(session, c.id, "confirmed", "same source again", extra_source=link("p1", "para 9"))
    assert c.classification == "inferred" and len(service.sources_of(session, c.id)) == 1


def test_confirming_with_an_extra_source_adds_the_link(session: Session) -> None:
    c = claim(session, classification="inferred")
    service.set_classification(session, c.id, "confirmed", "second primary source agrees", extra_source=link("p2", "p. 4"))
    assert c.classification == "confirmed"
    assert {s.source_id for s in service.sources_of(session, c.id)} == {"p1", "p2"}


def test_confirming_with_a_reviewer_rationale_records_it_in_the_audit(session: Session) -> None:
    c = claim(session, classification="inferred")
    audit = service.set_classification(session, c.id, "confirmed", "upgrade", reviewer_rationale="checked against the raw log")
    assert c.classification == "confirmed" and "checked against the raw log" in audit.reason


def test_a_failed_extra_source_changes_nothing(session: Session) -> None:
    c = claim(session, classification="inferred")
    with pytest.raises(EvidenceError, match="unknown source"):
        service.set_classification(session, c.id, "confirmed", "r", extra_source=link("ghost"))
    assert c.classification == "inferred" and service.audit_trail(session, c.id) == []


def test_downgrading_is_allowed_with_a_reason(session: Session) -> None:
    c = claim(session, classification="inferred")
    service.set_classification(session, c.id, "confirmed", "r", reviewer_rationale="x")
    service.set_classification(session, c.id, "reported", "source retracted")
    assert [(a.from_classification, a.to_classification) for a in service.audit_trail(session, c.id)] == [
        ("inferred", "confirmed"), ("confirmed", "reported"),
    ]  # fmt: skip


def test_assumed_needs_a_rationale(session: Session) -> None:
    c = claim(session)
    with pytest.raises(EvidenceError, match="rationale"):
        service.set_classification(session, c.id, "assumed", "selected for the model")
    service.set_classification(session, c.id, "assumed", "selected for the model", reviewer_rationale="most precise end time")
    assert c.classification == "assumed"


def test_the_audit_trail_is_append_only(session: Session) -> None:
    c = claim(session)
    audit = service.set_classification(session, c.id, "inferred", "r")
    session.commit()
    audit.reason = "rewritten"
    with pytest.raises(AuditImmutableError):
        session.flush()
    session.rollback()
    session.delete(session.get(ClaimAudit, audit.id))
    with pytest.raises(AuditImmutableError):
        session.flush()
    session.rollback()
    del c
    assert session.execute(delete(ClaimAudit).where(ClaimAudit.id == -1)).rowcount == 0  # statements are not the guard


# --- timeline ---------------------------------------------------------------------------------------

def test_timeline_events_keep_the_original_time_and_zone_and_come_back_in_utc(session: Session) -> None:
    c = claim(session)
    est = timezone(timedelta(hours=-5))
    service.add_timeline_event(
        session, id="e1", incident_id="inc", time_utc=datetime(2023, 1, 11, 9, 7, tzinfo=est),
        original_time_text="9:07 a.m. EST", original_tz="EST", claim_id=c.id, entity_ids=["incident:x"],
    )  # fmt: skip
    (event,) = service.list_timeline(session, "inc")
    assert event.time_utc == datetime(2023, 1, 11, 14, 7, tzinfo=UTC) and event.time_utc.tzinfo is not None
    assert (event.original_time_text, event.original_tz, event.claim_id) == ("9:07 a.m. EST", "EST", "c1")


def test_timeline_ties_are_broken_by_event_id_in_code_point_order(session: Session) -> None:
    c = claim(session)
    t = datetime(2023, 1, 11, 13, 0, tzinfo=UTC)
    for eid in ("e2", "e10", "E9", "e1"):
        service.add_timeline_event(
            session, id=eid, incident_id="inc", time_utc=t, original_time_text="8 a.m.", original_tz="EST", claim_id=c.id
        )
    service.add_timeline_event(
        session, id="a", incident_id="inc", time_utc=t - timedelta(hours=1), original_time_text="7 a.m.",
        original_tz="EST", claim_id=c.id,
    )  # fmt: skip
    service.add_timeline_event(
        session, id="other", incident_id="elsewhere", time_utc=t, original_time_text="x", original_tz="EST", claim_id=c.id
    )  # fmt: skip
    assert [e.id for e in service.list_timeline(session, "inc")] == ["a", "E9", "e1", "e10", "e2"]


def test_timeline_validation(session: Session) -> None:
    c = claim(session)
    ok = {"id": "e", "incident_id": "inc", "time_utc": NOW, "original_time_text": "t", "original_tz": "EST", "claim_id": c.id}
    with pytest.raises(EvidenceError, match="timezone-aware"):
        service.add_timeline_event(session, **{**ok, "time_utc": datetime(2023, 1, 1)})  # type: ignore[arg-type]
    with pytest.raises(EvidenceError, match="original time text"):
        service.add_timeline_event(session, **{**ok, "original_tz": " "})  # type: ignore[arg-type]
    with pytest.raises(EvidenceError, match="unknown claim"):
        service.add_timeline_event(session, **{**ok, "claim_id": "ghost"})  # type: ignore[arg-type]


def test_duplicate_ids_are_rejected(session: Session) -> None:
    c = claim(session)
    with pytest.raises(EvidenceError, match="already exists"):
        claim(session)
    with pytest.raises(EvidenceError, match="already exists"):
        service.add_source(session, id="p1", title="t", publisher="p", url="u", source_type="primary")
    service.add_timeline_event(session, id="e", incident_id="inc", time_utc=NOW, original_time_text="t", original_tz="EST", claim_id=c.id)
    with pytest.raises(EvidenceError, match="already exists"):
        service.add_timeline_event(session, id="e", incident_id="inc", time_utc=NOW, original_time_text="t", original_tz="EST", claim_id=c.id)


# --- seed loader (schema only; the real seed has its own tests) -----------------------------------------

def write_seed(tmp: Path, **override: object) -> Path:
    seed: dict[str, object] = {
        "incident_id": "inc",
        "sources": [{"id": "p1", "title": "T", "publisher": "P", "url": "https://example.org", "source_type": "primary"}],
        "claims": [{
            "id": "c1", "text": "A claim.", "classification": "reported", "confidence": "high",
            "sources": [{"source_id": "p1", "locator": "para 1", "excerpt": "short"}],
        }],
        "timeline": [{
            "id": "e1", "time_utc": "2023-01-11T12:15:00Z", "original_time_text": "7:15 a.m. EST",
            "original_tz": "EST", "claim_id": "c1",
        }],
    }  # fmt: skip
    seed.update(override)
    path = tmp / "seed.yaml"
    path.write_text(yaml.safe_dump(seed, sort_keys=False), encoding="utf-8")
    return path


def test_seed_loader_goes_through_the_service(session: Session, tmp_path: Path) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        seed = load_seed(s, write_seed(tmp_path))
        assert seed.incident_id == "inc"
        assert s.get(Claim, "c1").status == "accepted"  # type: ignore[union-attr]
        assert len(service.list_timeline(s, "inc")) == 1


def test_seed_schema_rejects_bad_input(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        read_seed(write_seed(tmp_path, surprise=1))
    with pytest.raises(ValidationError):
        read_seed(write_seed(tmp_path, claims=[{"id": "c", "text": "t", "classification": "reported", "confidence": "high", "sources": []}]))
    with pytest.raises(ValidationError):  # a seed claim cannot start as confirmed
        read_seed(write_seed(tmp_path, claims=[{"id": "c", "text": "t", "classification": "confirmed", "confidence": "high",
                                                 "sources": [{"source_id": "p1", "locator": "l", "excerpt": "e"}]}]))  # fmt: skip


def test_seed_with_an_unknown_source_or_long_excerpt_is_refused(tmp_path: Path) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    bad_source = [{"id": "c1", "text": "t", "classification": "reported", "confidence": "high",
                   "sources": [{"source_id": "ghost", "locator": "l", "excerpt": "e"}]}]  # fmt: skip
    with Session(engine) as s, pytest.raises(EvidenceError, match="unknown source"):
        load_seed(s, write_seed(tmp_path, claims=bad_source))
    long = [{"id": "c1", "text": "t", "classification": "reported", "confidence": "high",
             "sources": [{"source_id": "p1", "locator": "l", "excerpt": "x" * 400}]}]  # fmt: skip
    with Session(engine) as s, pytest.raises(EvidenceError, match="limited to 300"):
        load_seed(s, write_seed(tmp_path, claims=long))
