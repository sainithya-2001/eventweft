"""Evidence rules (design section 3, requirements 1.5, 1.6, 2.x; steering: evidence integrity).

- A claim with no source is rejected: `create_claim` needs at least one valid source link.
- `Claim.classification` is written only here: at creation and in `set_classification`, which
  writes a ClaimAudit row. Any other assignment raises ClassificationWriteError.
- A claim never starts as `confirmed`. Moving to `confirmed` needs an extra source or a reviewer
  rationale, so an `inferred` claim never becomes `confirmed` silently.
- A claim classified `assumed` needs a rationale (the model's selection among disagreeing sources).
- Excerpts are short and always come with a locator. Full articles are never stored.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from eventweft.evidence.models import (
    CLASSIFICATIONS,
    CONFIDENCES,
    MAX_EXCERPT_CHARS,
    SOURCE_TYPES,
    STATUSES,
    Claim,
    ClaimAudit,
    ClaimSource,
    Source,
    TimelineEvent,
    classification_writes_allowed,
)


class EvidenceError(ValueError):
    """An evidence rule was broken."""


@dataclass(frozen=True)
class SourceLink:
    """How a claim rests on a source: a short excerpt (or a dataset reference) and where to find it."""

    source_id: str
    locator: str
    excerpt: str | None = None
    dataset_ref: str | None = None


def _blank(value: str | None) -> bool:
    return value is None or not value.strip()


def add_source(
    session: Session,
    *,
    id: str,
    title: str,
    publisher: str,
    url: str,
    source_type: str,
    retrieved_on: date | None = None,
    published_on: date | None = None,
) -> Source:
    if source_type not in SOURCE_TYPES:
        raise EvidenceError(f"source_type must be one of {SOURCE_TYPES}")
    for name, value in (("id", id), ("title", title), ("publisher", publisher), ("url", url)):
        if _blank(value):
            raise EvidenceError(f"a source needs a {name}")
    if session.get(Source, id) is not None:
        raise EvidenceError(f"source {id!r} already exists")
    row = Source(id=id, title=title, publisher=publisher, url=url, source_type=source_type,
                 published_on=published_on, retrieved_on=retrieved_on)
    session.add(row)
    session.flush()
    return row


def _link_row(session: Session, claim_id: str, link: SourceLink) -> ClaimSource:
    if session.get(Source, link.source_id) is None:
        raise EvidenceError(f"unknown source {link.source_id!r}")
    if _blank(link.locator):
        raise EvidenceError(f"a link to {link.source_id!r} needs a locator")
    if _blank(link.excerpt) and _blank(link.dataset_ref):
        raise EvidenceError(f"a link to {link.source_id!r} needs an excerpt or a dataset reference")
    if link.excerpt is not None and len(link.excerpt) > MAX_EXCERPT_CHARS:
        raise EvidenceError(f"excerpts are limited to {MAX_EXCERPT_CHARS} characters; store a locator, not the article")
    return ClaimSource(
        claim_id=claim_id, source_id=link.source_id, locator=link.locator,
        excerpt=link.excerpt, dataset_ref=link.dataset_ref,
    )  # fmt: skip


def create_claim(
    session: Session,
    *,
    id: str,
    incident_id: str,
    text: str,
    classification: str,
    confidence: str,
    sources: Sequence[SourceLink],
    status: str = "proposed",
    valid_time: str | None = None,
    entity_ids: Sequence[str] = (),
    uncertainty_note: str | None = None,
    rationale: str | None = None,
) -> Claim:
    """Create a claim with its source links in one step. A claim without a source is rejected."""
    if not sources:
        raise EvidenceError("a claim needs at least one source")
    if session.get(Claim, id) is not None:
        raise EvidenceError(f"claim {id!r} already exists")
    if _blank(text):
        raise EvidenceError("a claim needs text")
    if classification not in CLASSIFICATIONS:
        raise EvidenceError(f"classification must be one of {CLASSIFICATIONS}")
    if classification == "confirmed":
        raise EvidenceError("a claim cannot start as confirmed; use set_classification with an extra source or a rationale")
    if classification == "assumed" and _blank(rationale):
        raise EvidenceError("an assumed claim needs a rationale")
    if confidence not in CONFIDENCES:
        raise EvidenceError(f"confidence must be one of {CONFIDENCES}")
    if status not in STATUSES:
        raise EvidenceError(f"status must be one of {STATUSES}")
    keys = [(s.source_id, s.locator) for s in sources]
    if len(set(keys)) != len(keys):
        raise EvidenceError("the same source and locator is linked twice")
    links = [_link_row(session, id, s) for s in sources]  # validates every source before anything is written
    with classification_writes_allowed():
        claim = Claim(
            id=id, incident_id=incident_id, text=text, classification=classification, status=status,
            valid_time=valid_time, entity_ids=list(entity_ids), confidence=confidence,
            uncertainty_note=uncertainty_note, rationale=rationale,
        )  # fmt: skip
    session.add(claim)
    session.flush()
    session.add_all(links)
    session.flush()
    return claim


def set_status(session: Session, claim_id: str, status: str) -> Claim:
    if status not in STATUSES:
        raise EvidenceError(f"status must be one of {STATUSES}")
    claim = _claim(session, claim_id)
    if status == "accepted" and not sources_of(session, claim_id):
        raise EvidenceError("a claim without a source cannot be accepted")
    claim.status = status
    session.flush()
    return claim


def set_classification(
    session: Session,
    claim_id: str,
    to_classification: str,
    reason: str,
    *,
    extra_source: SourceLink | None = None,
    reviewer_rationale: str | None = None,
    changed_at: datetime | None = None,
) -> ClaimAudit:
    """The only way to change a claim's classification. Always writes an audit row."""
    if to_classification not in CLASSIFICATIONS:
        raise EvidenceError(f"classification must be one of {CLASSIFICATIONS}")
    if _blank(reason):
        raise EvidenceError("a classification change needs a reason")
    when = changed_at or datetime.now(UTC)
    if when.tzinfo is None:
        raise EvidenceError("changed_at must be timezone-aware")
    claim = _claim(session, claim_id)
    before = claim.classification
    if before == to_classification:
        raise EvidenceError(f"claim {claim_id!r} is already {before}")
    if to_classification == "confirmed":
        if extra_source is None and _blank(reviewer_rationale):
            raise EvidenceError("moving to confirmed needs an extra source or a reviewer rationale")
        if extra_source is not None:
            if any(s.source_id == extra_source.source_id for s in sources_of(session, claim_id)):
                raise EvidenceError(f"{extra_source.source_id!r} already supports this claim; an extra source must be new")
            session.add(_link_row(session, claim_id, extra_source))
    if to_classification == "assumed" and _blank(reviewer_rationale) and _blank(claim.rationale):
        raise EvidenceError("an assumed claim needs a rationale")
    with classification_writes_allowed():
        claim.classification = to_classification
    audit_reason = reason if _blank(reviewer_rationale) else f"{reason} | reviewer rationale: {reviewer_rationale}"
    audit = ClaimAudit(
        claim_id=claim_id, from_classification=before, to_classification=to_classification,
        reason=audit_reason, changed_at=when,
    )  # fmt: skip
    session.add(audit)
    session.flush()
    return audit


def _claim(session: Session, claim_id: str) -> Claim:
    claim = session.get(Claim, claim_id)
    if claim is None:
        raise EvidenceError(f"unknown claim {claim_id!r}")
    return claim


def sources_of(session: Session, claim_id: str) -> list[ClaimSource]:
    rows = session.scalars(select(ClaimSource).where(ClaimSource.claim_id == claim_id)).all()
    return sorted(rows, key=lambda r: (r.source_id, r.locator))


def audit_trail(session: Session, claim_id: str) -> list[ClaimAudit]:
    return sorted(
        session.scalars(select(ClaimAudit).where(ClaimAudit.claim_id == claim_id)).all(), key=lambda a: a.id
    )


# --- timeline -----------------------------------------------------------------------------------

def add_timeline_event(
    session: Session,
    *,
    id: str,
    incident_id: str,
    time_utc: datetime,
    original_time_text: str,
    original_tz: str,
    claim_id: str,
    entity_ids: Sequence[str] = (),
    title: str | None = None,
) -> TimelineEvent:
    """A timeline event keeps the UTC time, the time as the source stated it, and its zone as stated."""
    if time_utc.tzinfo is None:
        raise EvidenceError("time_utc must be timezone-aware")
    if _blank(original_time_text) or _blank(original_tz):
        raise EvidenceError("a timeline event keeps the original time text and zone")
    _claim(session, claim_id)
    if session.get(TimelineEvent, id) is not None:
        raise EvidenceError(f"timeline event {id!r} already exists")
    row = TimelineEvent(
        id=id, incident_id=incident_id, time_utc=time_utc.astimezone(UTC), original_time_text=original_time_text,
        original_tz=original_tz, entity_ids=list(entity_ids), claim_id=claim_id,
        title=None if _blank(title) else title,
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row


def list_timeline(session: Session, incident_id: str) -> list[TimelineEvent]:
    """Chronological UTC order, ties broken by event id (code point order, requirement 1.6)."""
    rows = session.scalars(select(TimelineEvent).where(TimelineEvent.incident_id == incident_id)).all()
    return sorted(rows, key=lambda e: (e.time_utc, e.id))
