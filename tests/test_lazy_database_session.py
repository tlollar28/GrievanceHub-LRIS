"""Verify that database initialization is lazy and uses real engines."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import session as database_session


def test_app_import_does_not_create_database_engine():
    code = """
from app.database import session as db

assert db._engine is None

import app.main

assert db._engine is None
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_engine_is_created_once(monkeypatch):
    real_engine = create_engine("sqlite://")
    factory = Mock(return_value=real_engine)

    monkeypatch.setattr(database_session, "_engine", None)
    monkeypatch.setattr(database_session, "create_db_engine", factory)

    try:
        assert database_session.get_engine() is real_engine
        assert database_session.get_engine() is real_engine
        factory.assert_called_once_with()

        assert isinstance(database_session.SessionLocal, sessionmaker)

        with database_session.SessionLocal() as db:
            assert db.get_bind() is real_engine

        with database_session.SessionLocal.begin() as db:
            assert db.get_bind() is real_engine
    finally:
        real_engine.dispose()


def test_explicit_session_bind_is_preserved(monkeypatch):
    real_engine = create_engine("sqlite://")

    def reject_default_engine():
        raise AssertionError("Unexpected default engine creation")

    monkeypatch.setattr(
        database_session, "get_engine", reject_default_engine
    )

    try:
        with database_session.SessionLocal(bind=real_engine) as db:
            assert db.get_bind() is real_engine
    finally:
        real_engine.dispose()


def test_parallel_first_use_constructs_one_engine(monkeypatch):
    real_engine = create_engine("sqlite://")
    factory = Mock(return_value=real_engine)

    monkeypatch.setattr(database_session, "_engine", None)
    monkeypatch.setattr(database_session, "create_db_engine", factory)

    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            engines = list(executor.map(
                lambda _: database_session.get_engine(),
                range(32),
            ))

        assert all(engine is real_engine for engine in engines)
        factory.assert_called_once_with()
    finally:
        real_engine.dispose()
