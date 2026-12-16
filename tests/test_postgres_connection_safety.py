"""Regression tests for PostgreSQL connection safety during pytest."""

import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.database.session import get_engine


def test_unsafe_postgres_connection_is_refused_before_connect():
    if get_engine().url.get_backend_name() != "postgresql":
        pytest.skip("Application database is not configured for PostgreSQL")

    unsafe_engine = create_engine(
        get_engine().url.set(database="grievancehub_development")
    )

    try:
        with pytest.raises(
            RuntimeError,
            match="PostgreSQL test connection refused",
        ):
            with unsafe_engine.connect():
                pytest.fail("Unsafe database connection was permitted")
    finally:
        unsafe_engine.dispose()


def test_configured_database_uses_test_target():
    test_url = os.environ.get("TEST_DATABASE_URL")

    if test_url is None:
        pytest.skip("Dedicated PostgreSQL test database not configured")

    expected = make_url(test_url)

    assert get_engine().url.get_backend_name() == "postgresql"
    assert get_engine().url.database == expected.database
    assert get_engine().url.host == expected.host
    assert get_engine().url.port == expected.port
    assert get_engine().url.username == expected.username
