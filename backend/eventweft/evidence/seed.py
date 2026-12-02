"""Load `data/seed/evidence.yaml` through the evidence service, so seed data obeys the same rules as any claim."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from eventweft.config import REPO_ROOT
from eventweft.evidence import service
from eventweft.evidence.service import SourceLink

SEED_PATH = REPO_ROOT / "data" / "seed" / "evidence.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SeedSource(_Strict):
    id: str
    title: str
    publisher: str
    url: str
    source_type: Literal["primary", "secondary"]
    published_on: date | None = None
    retrieved_on: date | None = None


class SeedLink(_Strict):
    source_id: str
    locator: str
    excerpt: str | None = None
    dataset_ref: str | None = None


class SeedClaim(_Strict):
    id: str
    text: str
    classification: Literal["reported", "inferred", "assumed", "hypothetical"]
    confidence: Literal["high", "medium", "low"]
    status: Literal["proposed", "accepted", "rejected"] = "accepted"
    valid_time: str | None = None
    entity_ids: list[str] = Field(default_factory=list)
    uncertainty_note: str | None = None
    rationale: str | None = None
    sources: list[SeedLink] = Field(min_length=1)


class SeedEvent(_Strict):
    id: str
    time_utc: AwareDatetime
    original_time_text: str
    original_tz: str
    entity_ids: list[str] = Field(default_factory=list)
    claim_id: str
    title: str | None = Field(default=None, max_length=60)  # a short heading for the event


class Seed(_Strict):
    incident_id: str
    sources: list[SeedSource]
    claims: list[SeedClaim]
    timeline: list[SeedEvent]


def read_seed(path: Path = SEED_PATH) -> Seed:
    return Seed.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def load_seed(session: Session, path: Path = SEED_PATH) -> Seed:
    seed = read_seed(path)
    for s in seed.sources:
        service.add_source(
            session, id=s.id, title=s.title, publisher=s.publisher, url=s.url,
            source_type=s.source_type, published_on=s.published_on, retrieved_on=s.retrieved_on,
        )  # fmt: skip
    for c in seed.claims:
        service.create_claim(
            session, id=c.id, incident_id=seed.incident_id, text=c.text, classification=c.classification,
            confidence=c.confidence, status=c.status, valid_time=c.valid_time, entity_ids=c.entity_ids,
            uncertainty_note=c.uncertainty_note, rationale=c.rationale,
            sources=[SourceLink(l.source_id, l.locator, l.excerpt, l.dataset_ref) for l in c.sources],
        )  # fmt: skip
    for e in seed.timeline:
        service.add_timeline_event(
            session, id=e.id, incident_id=seed.incident_id, time_utc=e.time_utc,
            original_time_text=e.original_time_text, original_tz=e.original_tz,
            entity_ids=e.entity_ids, claim_id=e.claim_id, title=e.title,
        )  # fmt: skip
    session.flush()
    return seed
