"""PostgreSQL triggers that reject UPDATE, DELETE and TRUNCATE on the immutable tables (task 13.3).

The ORM guards in `records.py` stop edits made through SQLAlchemy. These triggers stop everything else, raw SQL
included, for Scenario, RunRecord, ModelParameter and ValidationRecord. They are statement-level, so even an UPDATE or
DELETE that matches no row is refused. Installing is safe to repeat. SQLite has no equivalent here; the ORM guard is
the only protection there (see `python -m pytest tests/unit/test_pg_triggers.py` for the PostgreSQL test).
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from eventweft.runs.records import IMMUTABLE_TABLES

FUNCTION_NAME = "eventweft_reject_modification"
TRIGGER_NAME = "eventweft_immutable"
TRIGGER_TABLES: tuple[str, ...] = tuple(str(m.__tablename__) for m in IMMUTABLE_TABLES)

CREATE_FUNCTION = f"""
CREATE OR REPLACE FUNCTION {FUNCTION_NAME}() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'rows in this table are immutable'
        USING DETAIL = TG_OP || ' on ' || TG_TABLE_NAME || ' is not allowed', ERRCODE = 'restrict_violation';
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""


def trigger_statements() -> list[str]:
    """The SQL that installs the function and one trigger per immutable table."""
    statements = [CREATE_FUNCTION.strip()]
    for table in TRIGGER_TABLES:
        statements.append(f"DROP TRIGGER IF EXISTS {TRIGGER_NAME} ON {table}")
        statements.append(
            f"CREATE TRIGGER {TRIGGER_NAME} BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION {FUNCTION_NAME}()"
        )
    return statements


def install_triggers(engine: Engine) -> None:
    """Create the function and triggers on a PostgreSQL database whose tables already exist."""
    if engine.dialect.name != "postgresql":
        raise RuntimeError(f"triggers are for PostgreSQL, not {engine.dialect.name}")
    with engine.begin() as connection:
        for statement in trigger_statements():
            connection.execute(text(statement))


def installed_triggers(engine: Engine) -> list[str]:
    """Names of the tables that have the immutability trigger in the current schema."""
    query = text(
        "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "WHERE t.tgname = :name AND NOT t.tgisinternal AND c.relnamespace = current_schema()::regnamespace "
        "ORDER BY c.relname"
    )
    with engine.connect() as connection:
        return [row[0] for row in connection.execute(query, {"name": TRIGGER_NAME})]
