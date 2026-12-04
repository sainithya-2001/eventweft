"""The curated evidence seed (task 8.3): `data/seed/evidence.yaml` loaded through the evidence service.

Checks the file against the approved claims, the rules of the evidence layer, and the ground-stop
candidates and sensitivity variant in the replay config.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eventweft.config import CONFIG_PATH, load_config
from eventweft.evidence import service
from eventweft.evidence.models import MAX_EXCERPT_CHARS, Base, Claim, ClaimAudit, ClaimSource, Source, TimelineEvent
from eventweft.evidence.seed import SEED_PATH, Seed, load_seed, read_seed

pytestmark = pytest.mark.evidence
SFO = "aviationpros-sfo-storm-2023-01-05"
REUTERS = "reuters-ice-storm-2023-02-01"
AFP = "afp-inquirer-snow-2023-01-25"

S1, S2 = "faa-nolen-testimony-2023-02-15", "faa-notam-statements-2023-01-11"
S3, S4 = "aopa-notam-outage-2023-01-11", "npr-notam-outage-2023-01-12"
INCIDENT = "faa-notam-2023-01-11"


@pytest.fixture(scope="module")
def seed() -> Seed:
    return read_seed(SEED_PATH)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        load_seed(s, SEED_PATH)
        s.commit()
        yield s
    engine.dispose()


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def excerpts(session: Session, source_id: str) -> list[str]:
    rows = session.scalars(select(ClaimSource).where(ClaimSource.source_id == source_id)).all()
    return [r.excerpt for r in rows if r.excerpt]


# --- the file as approved ------------------------------------------------------------------------

def test_sources(session: Session) -> None:
    rows = {s.id: s for s in session.scalars(select(Source))}
    assert set(rows) == {S1, S2, S3, S4, SFO, REUTERS, AFP}
    assert {k: v.source_type for k, v in rows.items()} == {
        S1: "primary", S2: "primary", S3: "secondary", S4: "secondary", SFO: "secondary", REUTERS: "secondary", AFP: "secondary",
    }  # fmt: skip
    assert rows[S1].title == "The Federal Aviation Administration's NOTAM System Failure and its Impacts on a Resilient National Airspace"
    assert rows[S1].published_on == date(2023, 2, 15)
    assert "Billy Nolen" in rows[S1].publisher and "Senate Committee on Commerce, Science, and Transportation" in rows[S1].publisher
    assert rows[S2].url == "https://www.faa.gov/newsroom/faa-statement-system-outage" and rows[S2].published_on == date(2023, 1, 11)
    assert rows[S3].title == "Notam outage halted air traffic" and "Jim Moore" in rows[S3].publisher
    assert rows[S3].url == "https://aopa.org/news-and-media/all-news/2023/january/11/notam-outage-halted-air-traffic"
    assert rows[S4].url == "https://www.npr.org/2023/01/12/1148480971/faa-notam-outage-ground-stop"
    assert rows[S4].title == "Here's the latest on the NOTAM outage that caused flight delays and cancellations"
    assert {r.retrieved_on for r in rows.values()} == {date(2026, 12, 1)}
    assert rows[S3].published_on == date(2023, 1, 11) and rows[S4].published_on == date(2023, 1, 12)


def test_the_approved_excerpts_are_verbatim(session: Session) -> None:
    got = {r.claim_id: (r.source_id, r.locator, r.excerpt) for r in session.scalars(select(ClaimSource))}
    nolen_locator = 'section "NOTAM Service Interruption and Response", paragraph 2'
    assert got["C01"] == (S1, nolen_locator, "I ordered a ground stop at approximately 7:15 a.m. EST")
    assert got["C02"] == (S1, nolen_locator, "I lifted the ground stop at 9:07 a.m. EST on January 11, 2023")
    assert got["C04"][2] == "The ground stop has been lifted."
    assert got["C07"] == (S3, "paragraph 4", "had removed notams posted after 1:05 p.m. Eastern time on January 10")
    npr = (S4, 'paragraph beginning "This NOTAM technology", before the "The outage raises concerns" subheading',
           "The FAA ordered a ground stop a little after 7 ET and ended it around 9.")  # fmt: skip
    assert got["C08"] == got["C09"] == npr


def test_claims_and_their_classification(session: Session) -> None:
    claims = {c.id: c for c in session.scalars(select(Claim))}
    assert sorted(claims) == [f"C0{i}" for i in range(1, 10)] + ["C10", "C11", "C12", "C13", "C14", "C15", "C16"]
    assert {c.classification for c in claims.values()} == {"reported"}  # nothing is confirmed
    assert {c.status for c in claims.values()} == {"accepted"}
    assert {c.id: c.confidence for c in claims.values()} == {
        "C01": "medium", "C02": "medium", "C03": "high", "C04": "medium", "C05": "high",
        "C06": "high", "C07": "medium", "C08": "medium", "C09": "medium", "C10": "medium",
        "C11": "medium", "C12": "medium", "C13": "high", "C14": "high", "C15": "medium", "C16": "medium",
    }  # fmt: skip
    assert session.scalars(select(ClaimAudit)).all() == []  # loading writes no reclassification
    assert {c.incident_id for c in claims.values()} == {INCIDENT}


def test_claim_valid_times(session: Session) -> None:
    times = {c.id: c.valid_time for c in session.scalars(select(Claim))}
    assert times == {
        "C01": "2023-01-11T12:15:00Z", "C02": "2023-01-11T14:07:00Z", "C03": "2023-01-11T13:15:00Z",
        "C04": "2023-01-11T13:50:00Z", "C05": "2023-01-11T12:15:00Z", "C06": "2023-01-20T00:15:00Z",
        "C07": "2023-01-10T18:05:00Z", "C08": None, "C09": None, "C10": "2023-01-04", "C11": "2023-02-01", "C12": "2023-01-25",
        "C13": "2023-01-11T23:30:00Z", "C14": "2023-02-15", "C15": "2023-01-11T14:07:00Z", "C16": "2023-01-11",
    }  # fmt: skip


def test_the_disagreement_between_the_end_times_is_stated(session: Session) -> None:
    notes = {c.id: c.uncertainty_note or "" for c in session.scalars(select(Claim))}
    assert "C04" in notes["C02"] and "C02" in notes["C04"]
    assert "approximate" in notes["C01"].lower()


# --- the rules of the evidence layer hold for every seed row --------------------------------------------

def test_every_claim_has_a_valid_short_sourced_excerpt(session: Session) -> None:
    for claim in session.scalars(select(Claim)):
        links = service.sources_of(session, claim.id)
        assert links, claim.id
        for link in links:
            assert session.get(Source, link.source_id) is not None
            assert link.locator.strip() and link.excerpt and len(link.excerpt) <= MAX_EXCERPT_CHARS


def test_timeline(session: Session) -> None:
    events = service.list_timeline(session, INCIDENT)
    assert [e.id for e in events] == ["tl-01", "tl-02", "tl-03", "tl-04", "tl-05", "tl-06", "tl-09", "tl-08", "tl-07"]  # by time; tl-09 and tl-06 tie
    assert [e.claim_id for e in events] == ["C07", "C05", "C01", "C03", "C04", "C02", "C15", "C13", "C06"]
    assert [e.time_utc for e in events] == sorted(e.time_utc for e in events)
    assert events[1].time_utc == events[2].time_utc  # a tie, broken by id
    assert all(e.time_utc.tzinfo is not None and e.time_utc.utcoffset().total_seconds() == 0 for e in events)  # type: ignore[union-attr]
    assert all(e.original_time_text.strip() and e.original_tz.strip() for e in events)
    assert events[5].original_time_text == "9:07 a.m. EST" and events[5].time_utc == datetime(2023, 1, 11, 14, 7, tzinfo=UTC)
    assert events[6].time_utc == events[5].time_utc  # the AOPA notice (C15) at 9:07 a.m. ties with the testimony (C02), broken by id
    assert events[7].time_utc == datetime(2023, 1, 11, 23, 30, tzinfo=UTC)  # 6:30 p.m. EST statement (C13)
    assert events[8].time_utc == datetime(2023, 1, 20, 0, 15, tzinfo=UTC)  # 7:15 p.m. EST on 2023-01-19


def test_timeline_events_have_short_titles(session: Session) -> None:
    titles = {e.id: e.title for e in service.list_timeline(session, INCIDENT)}
    assert titles == {
        "tl-01": "NOTAMs posted after 1:05 p.m. ET removed", "tl-02": "Ground stop ordered", "tl-03": "Ground stop ordered",
        "tl-04": "EWR/ATL resuming", "tl-05": "Ground stop lifted", "tl-06": "Ground stop lifted",
        "tl-07": "Preliminary review: files deleted", "tl-08": "Preliminary finding: damaged database file",
        "tl-09": "Ground stop lifted (notice posted, per AOPA)",
    }  # fmt: skip


def test_hour_level_claims_are_not_on_the_timeline(session: Session) -> None:
    on_timeline = {e.claim_id for e in session.scalars(select(TimelineEvent))}
    assert not {"C08", "C09"} & on_timeline


def test_timeline_times_match_the_claims_they_cite(session: Session) -> None:
    claims = {c.id: c for c in session.scalars(select(Claim))}
    for e in session.scalars(select(TimelineEvent)):
        assert e.time_utc == utc(claims[e.claim_id].valid_time)  # type: ignore[arg-type]


# --- the replay config cites this seed -------------------------------------------------------------------

def quoted(wording: str) -> str:
    """The quoted passage of a wording, or the wording itself."""
    found = re.findall(r'"([^"]+)"', wording)
    return found[0] if found else wording


def test_config_source_ids_exist_in_the_seed(session: Session, seed: Seed) -> None:
    cfg = load_config(CONFIG_PATH)
    ids = {s.id for s in seed.sources}
    for c in cfg.ground_stop.candidates:
        assert c.source_id in ids
    for r in cfg.sensitivity_variants.staggered_release:
        assert r.source_id in ids


def test_every_candidate_wording_appears_in_a_claim_excerpt_with_a_matching_time(session: Session) -> None:
    cfg = load_config(CONFIG_PATH)
    claims = {c.id: c for c in session.scalars(select(Claim))}
    checks = []
    for c in cfg.ground_stop.candidates:
        for boundary in (c.start, c.end):
            if boundary is not None:
                checks.append((c.source_id, boundary.wording, boundary.model_reading_utc))
    for r in cfg.sensitivity_variants.staggered_release:
        checks.append((r.source_id, r.wording, r.release_utc))
    assert len(checks) == 5
    for source_id, wording, reading in checks:
        matches = [
            link.claim_id
            for link in session.scalars(select(ClaimSource).where(ClaimSource.source_id == source_id))
            if link.excerpt and quoted(wording) in link.excerpt
        ]
        assert matches, f"no excerpt contains {quoted(wording)!r}"
        assert any(utc(claims[m].valid_time) == reading for m in matches), (wording, reading)  # type: ignore[arg-type]


def test_the_config_has_two_candidates_and_no_icao_candidate() -> None:
    cfg = load_config(CONFIG_PATH)
    assert [c.label for c in cfg.ground_stop.candidates] == ["S1 Nolen testimony", "S2 FAA statements"]
    assert "ICAO" not in CONFIG_PATH.read_text(encoding="utf-8")


def test_the_control_day_decisions_cite_seed_sources(seed: Seed) -> None:
    ids = {s.id for s in seed.sources}
    decisions = load_config(CONFIG_PATH).days.control_day_decisions
    for d in decisions:
        if d.decision in ("excluded", "flagged"):
            assert d.source_id in ids, d.day
    cited = {d.day.isoformat(): (d.decision, d.source_id) for d in decisions if d.source_id}
    assert cited == {"2023-01-04": ("excluded", SFO), "2023-01-25": ("flagged", AFP), "2023-02-01": ("excluded", REUTERS)}


def test_the_control_day_quotes_are_the_approved_ones(session: Session) -> None:
    assert excerpts(session, REUTERS) == ["Airlines canceled over 1,800 flights in the United States on Wednesday, after an ice storm hit states from Texas to West Virginia."]
    assert excerpts(session, AFP) == ["a weather system moved across the nation dropping snow and wreaking havoc on travel from St. Louis to Boston"]
    assert "403" in (session.get(Claim, "C11").uncertainty_note or "")  # type: ignore[union-attr]  # not checked against the page


def test_the_seed_loads_into_a_fresh_database_twice_independently(seed: Seed) -> None:
    for _ in range(2):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            loaded = load_seed(s, SEED_PATH)
            assert len(loaded.claims) == 16 and len(loaded.sources) == 7 and len(loaded.timeline) == 9  # C16 is date-only: no timeline entry
            assert len(loaded.claims) == len(seed.claims) and len(s.scalars(select(Claim)).all()) == len(seed.claims)
        engine.dispose()
