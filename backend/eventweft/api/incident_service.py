"""The incident, its sources, claims and timeline, as the API returns them (design section 9).

The routes in `app.py` and the MCP tools (`eventweft/mcp/tools.py`) both call these functions, so the two always return the
same values. The code was moved here unchanged from the route handlers; the responses are byte-identical to before.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select

from eventweft.api.context import ApiContext
from eventweft.evidence.models import Claim, Source


def incident_summary(ctx: ApiContext) -> dict[str, Any]:
    cfg = ctx.config
    sel = cfg.ground_stop.selected
    window = cfg.validation.summary_window_utc
    with ctx.evidence_session() as session:
        claims = [c for c in session.scalars(select(Claim).where(Claim.incident_id == cfg.incident_id)) if "ground stop" in c.text.lower()]
        ground_stop_claims = sorted(c.id for c in claims)
    candidates = []
    for c in cfg.ground_stop.candidates:
        candidates.append(
            {
                "label": c.label, "source_id": c.source_id,
                "start": None if c.start is None else c.start.model_dump(mode="json"),
                "end": None if c.end is None else c.end.model_dump(mode="json"),
            }
        )
    return {
        "id": cfg.incident_id,
        "title": ctx.incident_title(),
        "date": str(cfg.days.incident),
        "domain": cfg.domain,
        "config_state": ctx.config_state,
        "summary_window_utc": None if isinstance(window, str) else {"start": window.start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": window.end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")},
        "ground_stop": {
            "selected": {
                "start_utc": None if isinstance(sel.start_utc, str) or sel.start_utc is None else sel.start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end_utc": None if isinstance(sel.end_utc, str) or sel.end_utc is None else sel.end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "classification": sel.classification, "rationale": sel.rationale,
            },
            "candidates": candidates,
            "claim_ids": ground_stop_claims,
        },
        "links": {"claims": f"/incidents/{cfg.incident_id}/claims", "timeline": f"/incidents/{cfg.incident_id}/timeline",
                  "network": f"/incidents/{cfg.incident_id}/network?level=airport", "validation": "/validation"},
    }  # fmt: skip


def sources_json(ctx: ApiContext) -> list[dict[str, Any]]:
    with ctx.evidence_session() as session:
        return [
            {"id": s.id, "title": s.title, "publisher": s.publisher, "url": s.url, "source_type": s.source_type,
             "published_on": None if s.published_on is None else s.published_on.isoformat(),
             "retrieved_on": None if s.retrieved_on is None else s.retrieved_on.isoformat()}  # fmt: skip
            for s in session.scalars(select(Source).order_by(Source.id))
        ]


def claims_json(ctx: ApiContext, incident_id: str) -> list[dict[str, Any]]:
    out = []
    with ctx.evidence_session() as session:
        for c in session.scalars(select(Claim).where(Claim.incident_id == incident_id).order_by(Claim.id)):
            links = []
            for link in ctx.evidence.sources_of(session, c.id):
                s = session.get(Source, link.source_id)
                assert s is not None
                links.append({"source_id": s.id, "title": s.title, "publisher": s.publisher, "url": s.url,
                              "source_type": s.source_type, "locator": link.locator, "excerpt": link.excerpt,
                              "dataset_ref": link.dataset_ref})  # fmt: skip
            out.append({"id": c.id, "text": c.text, "classification": c.classification, "confidence": c.confidence,
                        "status": c.status, "valid_time": c.valid_time, "entity_ids": c.entity_ids,
                        "uncertainty_note": c.uncertainty_note, "rationale": c.rationale, "sources": links})  # fmt: skip
    return out


def timeline_json(ctx: ApiContext, incident_id: str) -> list[dict[str, Any]]:
    with ctx.evidence_session() as session:
        return [
            {"id": e.id, "time_utc": e.time_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "original_time_text": e.original_time_text,
             "original_tz": e.original_tz, "entity_ids": e.entity_ids, "claim_id": e.claim_id, "title": e.title}  # fmt: skip
            for e in ctx.evidence.list_timeline(session, incident_id)
        ]
