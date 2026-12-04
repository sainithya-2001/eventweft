"""The EVENTWEFT MCP server: the investigation as read-only tools (design section 6).

    python -m eventweft.mcp          stdio transport; Kiro starts it from .kiro/settings/mcp.json

Eleven tools, each marked read-only. None creates scenarios, runs or validation records, or edits evidence, configuration
or frozen files. The context is created on the first tool call, so the server answers `initialize` and `tools/list` at
once. An expected failure (unknown id, unknown value, a missing optional artifact) is returned as `{"error": message}`.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

if TYPE_CHECKING:
    from eventweft.mcp.context import ReadOnlyContext

# The data layer (pandas, the API modules) is imported on the first tool call, not at start, so the server answers
# `initialize` and `tools/list` without waiting for it.

Classification = Literal["confirmed", "reported", "inferred", "assumed", "hypothetical"]
SourceType = Literal["primary", "secondary"]
PositionUnknown = Literal["included", "excluded"]
LabelName = Literal["observed", "modelled", "attributed_model", "attributed_data", "not_attributed", "residual", "m_over_d"]

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

INSTRUCTIONS = """EVENTWEFT investigates the January 11, 2023 FAA NOTAM outage and nationwide ground stop. These tools read the
committed evidence, the frozen simulation runs and the validation results. They change nothing.
When you answer: cite claim ids and their sources (publisher, title, locator, quote); keep every number's label
(observed, modelled, attributed_model, attributed_data, not_attributed, residual) next to it; say "reproduced",
"attributed" or "modelled", and never present a value as a proven effect of the outage. M is the modelled excess, D the
observed excess over the control days, R = D - M what the model does not reproduce."""

TOOL_NAMES = (
    "list_claims", "get_claim", "find_conflicts", "get_timeline", "get_ground_stop_candidates", "get_validation_summary",
    "compare_response_variants", "get_airport", "get_tail", "verify_frozen_run", "explain_label",
)  # fmt: skip


class ContextHolder:
    """Creates the read-only context on first use and deletes its temporary directory on close."""

    def __init__(self, make: Callable[[], ReadOnlyContext] | None = None) -> None:
        self._make = make
        self._ctx: ReadOnlyContext | None = None
        self._lock = threading.Lock()

    def get(self) -> ReadOnlyContext:
        with self._lock:
            if self._ctx is None:
                if self._make is None:
                    from eventweft.mcp.context import ReadOnlyContext

                    self._make = ReadOnlyContext
                self._ctx = self._make()
            return self._ctx

    def close(self) -> None:
        with self._lock:
            if self._ctx is not None:
                self._ctx.close()
                self._ctx = None

    def call(self, fn: Callable[[ReadOnlyContext], dict[str, Any]], key: str | None = None) -> dict[str, Any]:
        """Run a tool. With a `key`, the result is kept until a committed file changes (see `ReadOnlyContext.refresh`)."""
        from eventweft.api.context import DataIntegrityError
        from eventweft.mcp.tools import ToolInputError

        try:
            ctx = self.get()
            ctx.refresh()
            return fn(ctx) if key is None else ctx.memo(key, lambda: fn(ctx))
        except (ToolInputError, LookupError, DataIntegrityError) as error:
            message = error.args[0] if error.args and isinstance(error.args[0], str) else str(error)
            return {"error": message}


def build_server(holder: ContextHolder | None = None) -> tuple[MCPServer, ContextHolder]:
    h = holder or ContextHolder()
    server = MCPServer("eventweft", instructions=INSTRUCTIONS)

    @server.tool(
        name="list_claims",
        annotations=READ_ONLY,
        description=(
            "List the evidence claims about the incident, ordered by claim id. Each claim has its text, classification "
            "(confirmed, reported, inferred, assumed, hypothetical), confidence, valid time, uncertainty note and its sources: "
            "source id, title, publisher, URL, source type, locator and the quoted excerpt. Optional filters: classification, "
            "and source_type (primary or secondary: keeps claims with at least one source of that type). Cite claims by id "
            "with their source and locator. No numbers."
        ),
    )
    def list_claims(
        classification: Annotated[Classification | None, Field(description="Keep only claims with this classification.")] = None,
        source_type: Annotated[SourceType | None, Field(description="Keep only claims with at least one source of this type.")] = None,
    ) -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(lambda ctx: tools.list_claims(ctx, classification, source_type), f"list_claims:{classification}:{source_type}")

    @server.tool(
        name="get_claim",
        annotations=READ_ONLY,
        description=(
            "One evidence claim by id (for example C02), in the same shape as list_claims, with the ids of the timeline "
            "events it supports. An unknown id returns an error that lists the valid ids."
        ),
    )
    def get_claim(claim_id: Annotated[str, Field(description="Claim id, for example C02.")]) -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(lambda ctx: tools.get_claim(ctx, claim_id), f"get_claim:{claim_id}")

    @server.tool(
        name="find_conflicts",
        annotations=READ_ONLY,
        description=(
            "Where the sources disagree about the ground stop. For the start and the end, compares the candidate readings "
            "in the replay configuration. Where they differ it returns each reading with its source, original wording, "
            "precision, note, UTC reading and the claims that state it, the gap between the readings in minutes "
            "(label modelled: both readings are run as model inputs), and the reading the model selected with its "
            "classification (assumed) and rationale. Boundaries where all candidates agree are listed separately. "
            "Cite the claim ids and sources."
        ),
    )
    def find_conflicts() -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(tools.find_conflicts, "find_conflicts")

    @server.tool(
        name="get_timeline",
        annotations=READ_ONLY,
        description=(
            "The incident timeline in chronological UTC order (ties by event id). Each event has its UTC time, the time as "
            "the source stated it, the source's time zone, entity ids and the id of the claim that supports it. A time "
            "marked (statement) is when a statement was published. No numbers."
        ),
    )
    def get_timeline() -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(tools.get_timeline, "get_timeline")

    @server.tool(
        name="get_ground_stop_candidates",
        annotations=READ_ONLY,
        description=(
            "The ground-stop candidates from the replay configuration: for each source, the start and end wording, "
            "precision, UTC reading and approximation note; the selected start and end used by the model, classified "
            "assumed, with the rationale; the ids of the claims about the ground stop; and the summary window. Minute "
            "values are model readings of the wording, not source facts."
        ),
    )
    def get_ground_stop_candidates() -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(tools.get_ground_stop_candidates, "get_ground_stop_candidates")

    @server.tool(
        name="get_validation_summary",
        annotations=READ_ONLY,
        description=(
            "How the frozen model compares with the observed flights for one variant, over the summary window. Returns, "
            "for total excess departure delay minutes and for minutes per scheduled departure: observed and control mean "
            "(observed), D (attributed_data: incident day minus the control mean), M (attributed_model: the model's "
            "outage run minus its no-outage run), E = M - D, R = D - M and the percentage error E / D (residual); the "
            "incident-day cohort counts (observed); peak and recovery hours; the airports with the largest and smallest "
            "|R|; control-day decisions and the limitations. variant: baseline (default), ground_stop_S2, rate_p90, "
            "rate_p99, rate_peak, staggered_ewr_atl. position_unknown: included (default) or excluded, for flights whose "
            "aircraft position is unknown. Variants are not ranked."
        ),
    )
    def get_validation_summary(
        variant: Annotated[str, Field(description="Validation variant; baseline unless asked about a sensitivity variant.")] = "baseline",
        position_unknown: Annotated[PositionUnknown, Field(description="Include or exclude flights whose aircraft position is unknown.")] = "included",
    ) -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(lambda ctx: tools.get_validation_summary(ctx, variant, position_unknown), f"get_validation_summary:{variant}:{position_unknown}")

    @server.tool(
        name="compare_response_variants",
        annotations=READ_ONLY,
        description=(
            "What if the response had been different? Compares each frozen response variant (a different ground-stop "
            "window or release, same rate table) with the baseline, using the same model: the shift in minutes, the "
            "variant's M (attributed_model), the difference baseline M minus variant M and its share of baseline M "
            "(modelled), and for an earlier lift the difference per minute of earlier release (modelled). Also the "
            "baseline share M / D (derived label m_over_d) with its M and D. These are modelled estimates of direction "
            "and scale, not observed outcomes. The same numbers as the What-if panel on the Simulation & Validation page."
        ),
    )
    def compare_response_variants() -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(tools.compare_response_variants, "compare_response_variants")

    @server.tool(
        name="get_airport",
        annotations=READ_ONLY,
        description=(
            "One airport on the incident day, by IATA code (any case): scheduled departures and arrivals, cancelled and "
            "diverted departures (observed), departures whose aircraft position is unknown (modelled), the departure "
            "rate per hour (modelled; a throughput proxy from the calibration days, not capacity) with its classification, "
            "and, from the baseline validation record with position-unknown flights included, the airport's observed "
            "values, D (attributed_data), M (attributed_model) and R, E and percentage error (residual), in total minutes "
            "and per scheduled departure, with cohort counts. Per-flight lists are left out; flights_url names the API "
            "endpoint that serves them."
        ),
    )
    def get_airport(iata: Annotated[str, Field(description="Airport IATA code, for example ATL.")]) -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(lambda ctx: tools.get_airport(ctx, iata), f"get_airport:{iata.strip().upper()}")

    @server.tool(
        name="get_tail",
        annotations=READ_ONLY,
        description=(
            "One aircraft's rotation chain on the incident day, by tail number (any case), in scheduled order. Each flight "
            "has its observed times and departure delay (observed, BTS) and its simulated departure, delay (modelled) and "
            "delay components (attributed_model) in the frozen no-outage and outage runs, with its position status. "
            "Needs the regenerable run artifacts; without them it returns an error with the regeneration command."
        ),
    )
    def get_tail(tail: Annotated[str, Field(description="Tail number, for example N216NN.")]) -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(lambda ctx: tools.get_tail(ctx, tail), f"get_tail:{tail.strip().upper()}")

    @server.tool(
        name="verify_frozen_run",
        annotations=READ_ONLY,
        description=(
            "Re-run one frozen run from its stored record and stored initial conditions, in memory, and report whether "
            "the new result is byte-identical to the stored result, with the stored, re-run and recorded SHA-256 and "
            "whether the stored result matches the frozen record. Writes nothing outside a temporary directory. Takes "
            "about a minute. run_id must be a run in data/frozen/baseline_2023.json; an unknown id returns the list."
        ),
    )
    def verify_frozen_run(run_id: Annotated[str, Field(description="A frozen run id from data/frozen/baseline_2023.json.")]) -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(lambda ctx: tools.verify_frozen_run(ctx, run_id))  # never cached: re-running is the point

    @server.tool(
        name="explain_label",
        annotations=READ_ONLY,
        description=(
            "What a number label means, which numbers carry it, and the wording to use and to avoid when describing such "
            "a number. Labels: observed, modelled, attributed_model, attributed_data, not_attributed, residual, and the "
            "derived ratio m_over_d (M / D)."
        ),
    )
    def explain_label(label: Annotated[LabelName, Field(description="The label to explain.")]) -> dict[str, Any]:
        from eventweft.mcp import tools

        return h.call(lambda _ctx: tools.explain_label(label))

    return server, h
