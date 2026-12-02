"""Immutable Scenario, RunRecord, ModelParameter, and ValidationRecord tables (design section 3, requirements 7.5 to 7.8, 8.9).

Rows are written once. An UPDATE or DELETE on any of these tables, through an ORM object or an
ORM-enabled statement, raises ImmutableRecordError. Raw SQL is outside this guard; production
databases should also carry a trigger (not part of v0.1). Timestamps are stored as UTC and always
come back timezone-aware.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Integer, String, event, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, object_session
from sqlalchemy.orm.session import ORMExecuteState

from eventweft.dbtypes import UTCDateTime
from eventweft.runs.serialization import canonical_json


class ImmutableRecordError(RuntimeError):
    """A stored scenario, run record, or model parameter was changed or deleted."""


class Base(DeclarativeBase):
    pass


def new_id() -> str:
    return uuid.uuid4().hex


class Scenario(Base):
    """`shock_overrides` is {"set": [shock, ...], "remove": [shock id, ...]}, applied on top of the parent's shocks."""

    __tablename__ = "scenario"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("scenario.id"), nullable=True)
    name: Mapped[str] = mapped_column(String)
    shock_overrides: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class RunRecord(Base):
    __tablename__ = "run_record"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    scenario_id: Mapped[str] = mapped_column(ForeignKey("scenario.id"))
    config_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    dataset_sha256s: Mapped[dict[str, str]] = mapped_column(JSON)
    engine_version: Mapped[str] = mapped_column(String)
    git_commit: Mapped[str | None] = mapped_column(String, nullable=True)
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)  # null for deterministic runs
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    initial_conditions_path: Mapped[str] = mapped_column(String)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON)
    results_path: Mapped[str] = mapped_column(String)
    limitations: Mapped[list[str]] = mapped_column(JSON)


class ModelParameter(Base):
    __tablename__ = "model_parameter"
    __table_args__ = (
        CheckConstraint("classification in ('inferred', 'assumed')", name="ck_model_parameter_classification"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    value: Mapped[Any] = mapped_column(JSON)
    unit: Mapped[str | None] = mapped_column(String, nullable=True)
    classification: Mapped[str] = mapped_column(String)  # inferred for calibrated values, assumed for rules
    method_or_rationale: Mapped[str] = mapped_column(String)
    config_sha256: Mapped[str | None] = mapped_column(String, nullable=True)


class ValidationRecord(Base):
    """One validation output (design 8.1, requirement 8.9): the two runs it compares, the control days used, the metric
    definitions, and the results file. The run ids point into the frozen run database; they are not foreign keys
    because that database is a separate, read-only file."""

    __tablename__ = "validation_record"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    variant: Mapped[str] = mapped_column(String)
    outage_run_id: Mapped[str] = mapped_column(String)
    no_outage_run_id: Mapped[str] = mapped_column(String)
    control_day_decisions: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    metric_definitions: Mapped[dict[str, Any]] = mapped_column(JSON)
    results_path: Mapped[str] = mapped_column(String)
    results_sha256: Mapped[str] = mapped_column(String)
    config_sha256: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


IMMUTABLE_TABLES = (Scenario, RunRecord, ModelParameter, ValidationRecord)


def _guard_update(_mapper: object, _connection: object, target: object) -> None:
    session = object_session(target)
    if session is not None and session.is_modified(target, include_collections=False):
        raise ImmutableRecordError(f"{type(target).__name__} rows cannot be updated")


def _guard_delete(_mapper: object, _connection: object, target: object) -> None:
    raise ImmutableRecordError(f"{type(target).__name__} rows cannot be deleted")


for _model in IMMUTABLE_TABLES:
    event.listen(_model, "before_update", _guard_update)
    event.listen(_model, "before_delete", _guard_delete)

@event.listens_for(Session, "do_orm_execute")
def _guard_statements(state: ORMExecuteState) -> None:
    if (state.is_update or state.is_delete) and any(m.class_ in IMMUTABLE_TABLES for m in state.all_mappers):
        raise ImmutableRecordError("UPDATE and DELETE statements on run tables are not allowed")


def record_bytes(row: Base) -> bytes:
    """Canonical bytes of one stored row, for byte-identity checks."""
    values: dict[str, Any] = {}
    for column in inspect(row).mapper.column_attrs:
        value = getattr(row, column.key)
        values[column.key] = value.isoformat() if isinstance(value, datetime) else value
    return canonical_json({"table": row.__tablename__, "row": values})


def add_model_parameter(
    session: Session,
    *,
    name: str,
    value: Any,
    unit: str | None,
    classification: str,
    method_or_rationale: str,
    config_sha256: str | None = None,
    parameter_id: str | None = None,
) -> ModelParameter:
    if classification not in ("inferred", "assumed"):
        raise ValueError("a model parameter is `inferred` (calibrated) or `assumed` (a rule)")
    if not method_or_rationale.strip():
        raise ValueError("a model parameter needs a calibration method or a rationale")
    row = ModelParameter(
        id=parameter_id or new_id(),
        name=name,
        value=value,
        unit=unit,
        classification=classification,
        method_or_rationale=method_or_rationale,
        config_sha256=config_sha256,
    )
    session.add(row)
    session.flush()
    return row
