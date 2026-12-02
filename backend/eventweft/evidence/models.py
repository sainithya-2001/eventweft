"""Evidence tables (design section 3): Source, Claim, ClaimSource, ClaimAudit, TimelineEvent.

`Claim.classification` is written only by `evidence/service.py` (steering: evidence integrity). The
guard below raises on any other assignment, including a constructor argument.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from collections.abc import Iterator
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Date, ForeignKey, Integer, String, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.orm.session import ORMExecuteState

from eventweft.dbtypes import UTCDateTime

CLASSIFICATIONS = ("confirmed", "reported", "inferred", "assumed", "hypothetical")
STATUSES = ("proposed", "accepted", "rejected")
CONFIDENCES = ("high", "medium", "low")
SOURCE_TYPES = ("primary", "secondary")
MAX_EXCERPT_CHARS = 300  # short excerpts only, never full articles


class ClassificationWriteError(RuntimeError):
    """Claim.classification was assigned outside evidence/service.py."""


class Base(DeclarativeBase):
    pass


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


class Source(Base):
    __tablename__ = "evidence_source"
    __table_args__ = (CheckConstraint(_in("source_type", SOURCE_TYPES), name="ck_source_type"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    publisher: Mapped[str] = mapped_column(String)
    url: Mapped[str] = mapped_column(String)
    source_type: Mapped[str] = mapped_column(String)
    published_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    retrieved_on: Mapped[date | None] = mapped_column(Date, nullable=True)  # null when we have not retrieved it ourselves


class Claim(Base):
    __tablename__ = "evidence_claim"
    __table_args__ = (
        CheckConstraint(_in("classification", CLASSIFICATIONS), name="ck_claim_classification"),
        CheckConstraint(_in("status", STATUSES), name="ck_claim_status"),
        CheckConstraint(_in("confidence", CONFIDENCES), name="ck_claim_confidence"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)
    incident_id: Mapped[str] = mapped_column(String)
    text: Mapped[str] = mapped_column(String)
    classification: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    valid_time: Mapped[str | None] = mapped_column(String, nullable=True)
    entity_ids: Mapped[list[str]] = mapped_column(JSON)
    confidence: Mapped[str] = mapped_column(String)
    uncertainty_note: Mapped[str | None] = mapped_column(String, nullable=True)
    rationale: Mapped[str | None] = mapped_column(String, nullable=True)


class ClaimSource(Base):
    __tablename__ = "evidence_claim_source"
    __table_args__ = (
        CheckConstraint("excerpt is not null or dataset_ref is not null", name="ck_claim_source_has_basis"),
        CheckConstraint(f"excerpt is null or length(excerpt) <= {MAX_EXCERPT_CHARS}", name="ck_claim_source_short"),
    )
    claim_id: Mapped[str] = mapped_column(ForeignKey("evidence_claim.id"), primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("evidence_source.id"), primary_key=True)
    locator: Mapped[str] = mapped_column(String, primary_key=True)
    excerpt: Mapped[str | None] = mapped_column(String, nullable=True)
    dataset_ref: Mapped[str | None] = mapped_column(String, nullable=True)


class ClaimAudit(Base):
    __tablename__ = "evidence_claim_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("evidence_claim.id"))
    from_classification: Mapped[str] = mapped_column(String)
    to_classification: Mapped[str] = mapped_column(String)
    reason: Mapped[str] = mapped_column(String)
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime)


class TimelineEvent(Base):
    __tablename__ = "evidence_timeline_event"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    incident_id: Mapped[str] = mapped_column(String)
    time_utc: Mapped[datetime] = mapped_column(UTCDateTime)
    original_time_text: Mapped[str] = mapped_column(String)
    original_tz: Mapped[str] = mapped_column(String)
    entity_ids: Mapped[list[str]] = mapped_column(JSON)
    claim_id: Mapped[str] = mapped_column(ForeignKey("evidence_claim.id"))
    title: Mapped[str | None] = mapped_column(String, nullable=True)  # a short heading; the claim holds the statement


# --- the only door to Claim.classification ------------------------------------------

_writes_allowed: ContextVar[bool] = ContextVar("claim_classification_writes_allowed", default=False)


@contextmanager
def classification_writes_allowed() -> Iterator[None]:
    """Used by evidence/service.py around its own assignments. Nothing else should call this."""
    token = _writes_allowed.set(True)
    try:
        yield
    finally:
        _writes_allowed.reset(token)


@event.listens_for(Claim.classification, "set")
def _guard_classification(target: Claim, value: Any, oldvalue: Any, initiator: Any) -> None:
    if not _writes_allowed.get():
        raise ClassificationWriteError(
            "Claim.classification may only be written by evidence.service (create_claim, set_classification)"
        )

@event.listens_for(Session, "do_orm_execute")
def _guard_statements(state: ORMExecuteState) -> None:
    """Bulk UPDATE statements could rewrite classifications without an audit row, so they are refused."""
    if state.is_update and any(m.class_ is Claim for m in state.all_mappers):
        raise ClassificationWriteError("update claims through the evidence service, not with UPDATE statements")


class AuditImmutableError(RuntimeError):
    """A ClaimAudit row was changed or deleted. The audit trail is append-only."""


def _guard_audit(_mapper: object, _connection: object, target: object) -> None:
    raise AuditImmutableError("ClaimAudit rows are append-only")


event.listen(ClaimAudit, "before_update", _guard_audit)
event.listen(ClaimAudit, "before_delete", _guard_audit)
