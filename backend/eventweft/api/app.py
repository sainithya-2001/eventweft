"""FastAPI application (design section 9, requirements 12.1 to 12.3).

    uvicorn eventweft.api.app:app

Every numeric field in a response is `{"value": ..., "label": ...}` (see `labels.py`). The app starts and serves every
view from committed files alone. Optional, regenerable artifacts (`data/frozen/runs/`, `data/validation/`) are used when
present; a request that needs one that is missing gets a 404 that says how to regenerate it.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from eventweft import __version__
from eventweft.api import network_service, runs_service, validation_service
from eventweft.api.context import (
    REGENERATE_RUNS,
    ApiContext,
    ArtifactsMissing,
    DataIntegrityError,
    EncodedJSON,
)
from eventweft.api.labels import num
from eventweft.api.runs_service import ConflictError
from eventweft.runs.scenarios import ScenarioError


class HealthResponse(BaseModel):
    status: str
    version: str


class ValidationRequest(BaseModel):
    outage_run_id: str
    no_outage_run_id: str


def create_app(context: ApiContext | None = None) -> FastAPI:
    ctx = context or ApiContext()
    app = FastAPI(title="EVENTWEFT", version=__version__)
    app.state.ctx = ctx
    # Compresses every other response. A cached response is stored compressed and passes through unchanged.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)

    def send(request: Request, encoded: EncodedJSON) -> Response:
        gzip_ok = "gzip" in request.headers.get("accept-encoding", "").lower()
        headers = {"Vary": "Accept-Encoding"}
        if gzip_ok:
            headers["Content-Encoding"] = "gzip"
        return Response(encoded.gz if gzip_ok else encoded.raw, headers=headers, media_type="application/json")

    @app.exception_handler(ArtifactsMissing)
    async def _missing(_request: Request, error: ArtifactsMissing) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(error), "artifacts_missing": True})

    @app.exception_handler(LookupError)
    async def _lookup(_request: Request, error: LookupError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(error.args[0]) if error.args else "not found"})

    @app.exception_handler(ConflictError)
    async def _conflict(_request: Request, error: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(ScenarioError)
    async def _scenario(_request: Request, error: ScenarioError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(DataIntegrityError)
    async def _integrity(_request: Request, error: DataIntegrityError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": str(error)})

    def known_incident(incident_id: str) -> None:
        if incident_id != ctx.config.incident_id:
            raise HTTPException(status_code=404, detail=f"unknown incident {incident_id!r}")

    @app.get("/health")
    def health() -> HealthResponse:
        """Liveness probe used by docker-compose."""
        return HealthResponse(status="ok", version=__version__)

    # --- incidents, evidence, timeline -----------------------------------------------------------------------------

    def incident_summary() -> dict[str, Any]:
        cfg = ctx.config
        sel = cfg.ground_stop.selected
        window = cfg.validation.summary_window_utc
        with ctx.evidence_session() as session:
            from sqlalchemy import select

            from eventweft.evidence.models import Claim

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

    @app.get("/incidents")
    def incidents() -> list[dict[str, Any]]:
        return [incident_summary()]

    @app.get("/incidents/{incident_id}")
    def incident(incident_id: str) -> dict[str, Any]:
        known_incident(incident_id)
        return incident_summary()

    @app.get("/incidents/{incident_id}/sources")
    def sources(incident_id: str) -> list[dict[str, Any]]:
        known_incident(incident_id)
        from sqlalchemy import select

        from eventweft.evidence.models import Source

        with ctx.evidence_session() as session:
            return [
                {"id": s.id, "title": s.title, "publisher": s.publisher, "url": s.url, "source_type": s.source_type,
                 "published_on": None if s.published_on is None else s.published_on.isoformat(),
                 "retrieved_on": None if s.retrieved_on is None else s.retrieved_on.isoformat()}  # fmt: skip
                for s in session.scalars(select(Source).order_by(Source.id))
            ]

    @app.get("/incidents/{incident_id}/claims")
    def claims(incident_id: str) -> list[dict[str, Any]]:
        known_incident(incident_id)
        from sqlalchemy import select

        from eventweft.evidence.models import Claim, Source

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

    @app.get("/incidents/{incident_id}/timeline")
    def timeline(incident_id: str) -> list[dict[str, Any]]:
        known_incident(incident_id)
        with ctx.evidence_session() as session:
            return [
                {"id": e.id, "time_utc": e.time_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "original_time_text": e.original_time_text,
                 "original_tz": e.original_tz, "entity_ids": e.entity_ids, "claim_id": e.claim_id, "title": e.title}  # fmt: skip
                for e in ctx.evidence.list_timeline(session, incident_id)
            ]

    # --- network ---------------------------------------------------------------------------------------------------------

    @app.get("/incidents/{incident_id}/network")
    def network(request: Request, incident_id: str, level: Literal["airport"] = "airport") -> Response:
        known_incident(incident_id)
        key = ("network", incident_id, level, *ctx.network_key())
        return send(request, ctx.cached_response(key, lambda: network_service.network_json(ctx)))

    @app.get("/incidents/{incident_id}/network/airport/{iata}")
    def network_airport(request: Request, incident_id: str, iata: str) -> Response:
        known_incident(incident_id)
        code = iata.upper()
        try:
            runs: tuple[str, str] | None = runs_service.default_pair(ctx)
        except ArtifactsMissing:
            runs = None  # served without simulated values, with the regeneration note
        key = ("network_airport", incident_id, code, runs, *ctx.network_key())
        return send(request, ctx.cached_response(key, lambda: network_service.airport_json(ctx, code, runs)))

    @app.get("/incidents/{incident_id}/network/tail/{tail}")
    def network_tail(incident_id: str, tail: str, outage_run_id: str | None = None, no_outage_run_id: str | None = None) -> dict[str, Any]:
        known_incident(incident_id)
        return network_service.tail_json(ctx, tail, outage_run_id, no_outage_run_id)

    # --- scenarios and runs -----------------------------------------------------------------------------------------------

    @app.get("/scenarios")
    def scenarios() -> list[dict[str, Any]]:
        return runs_service.all_scenarios(ctx)

    @app.get("/runs/{run_id}")
    def run(run_id: str) -> dict[str, Any]:
        found = runs_service.run_json(ctx, run_id)
        if found is None:
            raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
        return found

    @app.post("/scenarios/{scenario_id}/runs", status_code=201)
    def execute(scenario_id: str) -> dict[str, Any]:
        return runs_service.execute_live(ctx, scenario_id)

    @app.post("/runs/{run_id}/verify")
    def verify(run_id: str) -> dict[str, Any]:
        """Re-run from the stored record and compare the bytes with the stored result."""
        return runs_service.verify_run(ctx, run_id)

    @app.get("/docs/limitations")
    def limitations_doc() -> dict[str, Any]:
        """docs/limitations.md as text, for the limitations panel."""
        path = ctx.paths.docs_dir / "limitations.md"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="docs/limitations.md is not present")
        content = path.read_bytes()
        return {"path": "docs/limitations.md", "sha256": hashlib.sha256(content).hexdigest(), "markdown": content.decode("utf-8")}

    @app.get("/runs/{run_id}/states")
    def states(run_id: str, airport: list[str] | None = Query(default=None)) -> dict[str, Any]:
        if runs_service.run_json(ctx, run_id) is None:
            raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
        result = ctx.run_result(run_id)  # ArtifactsMissing -> 404 with the regeneration message
        wanted = {a.upper() for a in airport} if airport else None
        out = []
        for r in result["resources"]:
            if wanted is not None and r["resource_id"] not in wanted:
                continue
            out.append(
                {
                    "airport": r["resource_id"], "label": "modelled",
                    "samples": [
                        {"time_utc": _iso(s["time"]), "state": s["state"], "queue_length": num(s["queue_length"], "modelled", "flights")}
                        for s in r["samples"]
                    ],
                    "recovery_times_utc": [None if t is None else _iso(t) for t in r["recovery_times"]],
                }
            )
        if wanted is not None and not out:
            raise HTTPException(status_code=404, detail=f"no resource states for {sorted(wanted)}")
        return {"run_id": run_id, "t0_utc": _iso(result["t0"]), "airports": out}

    # --- validation --------------------------------------------------------------------------------------------------------

    def validation_key(*parts: Any) -> tuple[Any, ...]:
        """Validation records are immutable, so their results SHA-256 plus the committed-data key is a complete key.
        Whether the full results are here changes what is served, so that is in the key too."""
        full = (ctx.paths.validation_dir / "validation.sqlite").is_file()
        return ("validation", *ctx.committed_key(), full, *parts)

    @app.get("/validation")
    def validation_list(request: Request) -> Response:
        """Every variant, in a fixed order (baseline first, then by name). There is no ranking and no filter."""
        index = validation_service.record_index(ctx)
        if not index:
            raise ArtifactsMissing("no validation records: results/validation_2023/ is not present; regenerate with python -m eventweft.validation.export")

        def build() -> dict[str, Any]:
            return {
                "ordering": "fixed: baseline first, then by variant name; not ranked by agreement",
                "metric_names": ["total excess departure delay minutes", "excess departure delay minutes per scheduled departure"],
                "records": [validation_service.summary_item(ctx, i) for i in index],
            }

        key = validation_key("list", tuple((i["record_id"], i["results_sha256"]) for i in index))
        return send(request, ctx.cached_response(key, build))

    def find_record(record_id: str) -> dict[str, Any]:
        item = next((i for i in validation_service.record_index(ctx) if i["record_id"] == record_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail=f"unknown validation record {record_id!r}")
        return item

    @app.get("/validation/{record_id}")
    def validation_detail(request: Request, record_id: str, panels: bool = True) -> Response:
        """`panels=false` leaves out the two panels' rows (they are most of the size); the rest is unchanged."""
        item = find_record(record_id)
        key = validation_key("detail", record_id, item["results_sha256"], panels)
        return send(request, ctx.cached_response(key, lambda: validation_service.record_json(ctx, item, panels=panels)))

    @app.get("/validation/{record_id}/airport-hours")
    def validation_airport_hours(request: Request, record_id: str, airport: str) -> Response:
        item = find_record(record_id)
        code = airport.upper()
        key = validation_key("airport_hours", record_id, item["results_sha256"], code)
        return send(request, ctx.cached_response(key, lambda: validation_service.airport_hours_json(ctx, item, code)))

    @app.get("/validation/{record_id}/panels")
    def validation_panels(request: Request, record_id: str, airport: str) -> Response:
        item = find_record(record_id)
        code = airport.upper()
        key = validation_key("panels", record_id, item["results_sha256"], code)
        return send(request, ctx.cached_response(key, lambda: validation_service.panels_json(ctx, item, code)))

    @app.post("/validation", status_code=201)
    def validation_create(body: ValidationRequest) -> dict[str, Any]:
        return validation_service.create_record(ctx, body.outage_run_id, body.no_outage_run_id)

    return app


def _iso(epoch: int) -> str:

    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


app = create_app()

__all__ = ["REGENERATE_RUNS", "app", "create_app"]
