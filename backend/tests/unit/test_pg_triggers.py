"""PostgreSQL triggers that reject UPDATE, DELETE and TRUNCATE on the immutable tables (task 13.3).

The statement checks need a PostgreSQL server and skip cleanly when none is reachable. To run them with docker-compose:

    docker compose up -d db
    $env:TEST_DATABASE_URL = "postgresql+psycopg://eventweft:<POSTGRES_PASSWORD>@localhost:5432/eventweft"   # PowerShell
    export TEST_DATABASE_URL=postgresql+psycopg://eventweft:<POSTGRES_PASSWORD>@localhost:5432/eventweft    # bash
    cd backend && python -m pytest tests/unit/test_pg_triggers.py -v

User and database come from `.env`. The test works in a throwaway schema and drops it, so it leaves your data alone.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from eventweft.runs.records import Base, ModelParameter, RunRecord, Scenario, ValidationRecord
from eventweft.runs.triggers import TRIGGER_TABLES, installed_triggers, install_triggers, trigger_statements

pytestmark = pytest.mark.runs

NOW = datetime(2026, 12, 2, tzinfo=UTC)


# --- the SQL itself (no server needed) -----------------------------------------------------------------------------

def test_one_trigger_per_immutable_table() -> None:
    assert TRIGGER_TABLES == ("scenario", "run_record", "model_parameter", "validation_record")
    sql = "\n".join(trigger_statements())
    for table in TRIGGER_TABLES:
        assert f"ON {table} FOR EACH STATEMENT" in sql
    assert sql.count("CREATE TRIGGER") == 4 and "BEFORE UPDATE OR DELETE OR TRUNCATE" in sql
    assert "RAISE EXCEPTION" in sql and "restrict_violation" in sql


def test_installing_on_sqlite_is_refused() -> None:
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        install_triggers(create_engine("sqlite://"))


# --- against a server --------------------------------------------------------------------------------------------------

def _url() -> str | None:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    return url if url and url.startswith("postgresql") else None


CONNECT_TIMEOUT_S = 2  # every connection this module opens gives up after this long


@pytest.fixture(scope="session")
def pg_url() -> str:
    """The server URL, checked once per session. When it is not set or not reachable within CONNECT_TIMEOUT_S, every test
    that needs a server is skipped at once (pytest keeps the first skip of a session fixture), so there is one wait, not one
    per test."""
    url = _url()
    if url is None:
        pytest.skip("no PostgreSQL: set TEST_DATABASE_URL (docker compose up -d db; see this file's docstring)")
    probe = create_engine(url, connect_args={"connect_timeout": CONNECT_TIMEOUT_S})
    try:
        with probe.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        pytest.skip(f"PostgreSQL is not reachable within {CONNECT_TIMEOUT_S} s: {type(error).__name__}")
    finally:
        probe.dispose()
    return url


@pytest.fixture
def pg(pg_url: str) -> Iterator[Engine]:
    schema = f"ew_test_{uuid.uuid4().hex[:10]}"
    admin = create_engine(pg_url, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": CONNECT_TIMEOUT_S})
    with admin.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(
        pg_url, connect_args={"connect_timeout": CONNECT_TIMEOUT_S, "options": f"-c search_path={schema}"}
    )
    Base.metadata.create_all(engine)
    install_triggers(engine)
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()

def add_rows(engine: Engine) -> None:
    with Session(engine) as s:
        s.add(Scenario(id="s1", parent_id=None, name="S_no_outage", shock_overrides={"set": [], "remove": []}, created_at=NOW))
        s.flush()
        s.add(RunRecord(
            id="r1", scenario_id="s1", config_sha256=None, dataset_sha256s={}, engine_version="0.1.1", git_commit=None, seed=None,
            started_at=NOW, initial_conditions_path="i", parameters={}, results_path="r", limitations=[],
        ))  # fmt: skip
        s.add(ModelParameter(id="p1", name="t0", value=1, unit=None, classification="assumed", method_or_rationale="x"))
        s.add(ValidationRecord(
            id="v1", variant="baseline", outage_run_id="o", no_outage_run_id="n", control_day_decisions=[], metric_definitions={},
            results_path="p", results_sha256="0" * 64, config_sha256="1" * 64, created_at=NOW,
        ))  # fmt: skip
        s.commit()


def test_the_triggers_are_installed_and_installing_again_is_harmless(pg: Engine) -> None:
    assert installed_triggers(pg) == sorted(TRIGGER_TABLES)
    install_triggers(pg)
    assert installed_triggers(pg) == sorted(TRIGGER_TABLES)


def test_inserting_still_works(pg: Engine) -> None:
    add_rows(pg)
    with pg.connect() as c:
        counts = {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in TRIGGER_TABLES}
    assert counts == {t: 1 for t in TRIGGER_TABLES}


@pytest.mark.parametrize("table", TRIGGER_TABLES)
@pytest.mark.parametrize("statement", ["UPDATE {t} SET id = id", "UPDATE {t} SET id = 'x' WHERE id = 'no-such-row'", "DELETE FROM {t}", "DELETE FROM {t} WHERE id = 'no-such-row'", "TRUNCATE {t} CASCADE"])
def test_raw_sql_edits_fail_and_change_nothing(pg: Engine, table: str, statement: str) -> None:
    add_rows(pg)
    with pytest.raises(DBAPIError, match="immutable"):
        with pg.begin() as connection:
            connection.execute(text(statement.format(t=table)))
    with pg.connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 1


def test_a_failed_edit_does_not_block_the_next_insert(pg: Engine) -> None:
    add_rows(pg)
    with pytest.raises(DBAPIError):
        with pg.begin() as connection:
            connection.execute(text("UPDATE scenario SET name = 'changed'"))
    with Session(pg) as s:
        s.add(Scenario(id="s2", parent_id="s1", name="S_outage", shock_overrides={"set": [], "remove": []}, created_at=NOW))
        s.commit()
        assert s.get(Scenario, "s1").name == "S_no_outage"  # type: ignore[union-attr]


def test_the_table_that_is_not_listed_is_still_editable(pg: Engine) -> None:
    with pg.begin() as connection:
        connection.execute(text("CREATE TABLE scratch (id text primary key)"))
        connection.execute(text("INSERT INTO scratch VALUES ('a')"))
        connection.execute(text("UPDATE scratch SET id = 'b'"))
        connection.execute(text("DELETE FROM scratch"))
