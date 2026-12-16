"""Safety checks at the ordinary PostgreSQL fixture's entry point."""

import os
import sqlite3

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

import conftest
import db_isolation
from app.database import session


URL = "postgresql+psycopg://grievancehub_test@127.0.0.1:5436/grievancehub_test"


@pytest.fixture
def isolated_engine(monkeypatch):
    engine = create_engine(URL, creator=lambda: pytest.fail("unexpected driver connection"))
    monkeypatch.setenv("TEST_DATABASE_URL", URL)
    monkeypatch.setattr(session, "get_engine", lambda: engine)
    monkeypatch.setattr(command, "upgrade", lambda *_: pytest.fail("migration entry point reached"))
    try:
        yield engine
    finally:
        engine.dispose()


def test_missing_pin_refused_before_connect_or_upgrade(monkeypatch, isolated_engine):
    monkeypatch.delenv(db_isolation.EXPECTED_SYSTEM_IDENTIFIER_ENV, raising=False)
    with pytest.raises(db_isolation.DatabaseIsolationError, match="SYSTEM_IDENTIFIER"):
        next(conftest.migrated_postgres_engine.__wrapped__())


@pytest.fixture
def catalog(monkeypatch):
    # Emulate only the server observations. SQLAlchemy pool creation, reconnects,
    # revision reads and the fixture entry point all run normally.
    state = dict(identifier="123", database="grievancehub_test", role="grievancehub_test",
                 schema="public", revisions=["a5cf1e370bb2"])

    def connect():
        db = sqlite3.connect(":memory:")
        db.create_function("current_schema", 0, lambda: state["schema"])
        db.execute("attach ':memory:' as public")
        db.execute("create table identity (identifier, db, role)")
        db.execute("insert into identity values (?, ?, ?)",
                   (state["identifier"], state["database"], state["role"]))
        db.execute("create table public.cases (name)")
        db.execute("insert into public.cases values ('existing case')")
        if state["revisions"] is not None:
            db.execute("create table public.alembic_version (version_num)")
            db.executemany("insert into public.alembic_version values (?)",
                           [(rev,) for rev in state["revisions"]])
        db.commit()
        db.execute("pragma query_only=on")
        return db

    engine = create_engine("sqlite://", creator=connect)
    monkeypatch.setattr(engine, "url", make_url(URL))
    monkeypatch.setattr(session, "get_engine", lambda: engine)
    monkeypatch.setenv("TEST_DATABASE_URL", URL)
    monkeypatch.setenv(db_isolation.EXPECTED_SYSTEM_IDENTIFIER_ENV, "123")
    monkeypatch.setattr(db_isolation, "IDENTITY_SQL", "select identifier, db, role from identity")
    monkeypatch.setattr(command, "upgrade", lambda *_: pytest.fail("migration entry point reached"))
    try:
        yield state
    finally:
        engine.dispose()


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("identifier", "456", "system_identifier"),
    ("identifier", None, "system_identifier"),
    ("database", "other_test", "connected as"),
    ("role", "other", "connected as"),
    ("schema", "other", "active schema"),
    ("revisions", None, "Cannot read"),
    ("revisions", [], "Alembic heads"),
    ("revisions", ["older"], "Alembic heads"),
    ("revisions", ["a5cf1e370bb2", "older"], "Alembic heads"),
])
def test_refusal_before_upgrade(catalog, field, value, reason):
    catalog[field] = value
    with pytest.raises(db_isolation.DatabaseIsolationError, match=reason):
        next(conftest.migrated_postgres_engine.__wrapped__())


def test_existing_case_allowed_and_replacement_connection_verified(catalog):
    fixture = conftest.migrated_postgres_engine.__wrapped__()
    try:
        engine = next(fixture)
        with engine.connect() as connection:
            assert connection.scalar(text("select name from public.cases")) == "existing case"
        engine.dispose()
        catalog["identifier"] = "456"
        with pytest.raises(db_isolation.DatabaseIsolationError, match="system_identifier"):
            engine.connect()
    finally:
        fixture.close()


def test_ordinary_fixture_reaches_pinned_postgres(migrated_postgres_engine):
    with migrated_postgres_engine.connect() as connection:
        assert connection.execute(text(db_isolation.IDENTITY_SQL)).one() == (
            os.environ[db_isolation.EXPECTED_SYSTEM_IDENTIFIER_ENV].strip(),
            "grievancehub_test", "grievancehub_test",
        )
