"""Fail-closed database isolation for the test suite.

Shared by ``conftest.py`` (which installs the guards) and the negative tests in
``test_network_isolation.py`` (which prove them). PostgreSQL connections are
allowed only to the database named by ``TEST_DATABASE_URL``; everything else is
refused before a connection is attempted, whether it comes through SQLAlchemy
or directly through psycopg.
"""

from __future__ import annotations

import os

from sqlalchemy.engine import URL, make_url

# Development and restored databases conventionally run on these local ports.
# The disposable test database (docker-compose.test.yml) uses 5436 instead.
DEFAULT_PROTECTED_PORTS = frozenset({5432, 5433, 5434, 5435})
LIBPQ_DEFAULT_PORT = 5432
TEST_OPENAI_API_KEY = "sk-test-not-a-real-key"

MIGRATION_ROUNDTRIP_OPT_IN_ENV = "GH_TEST_ALLOW_MIGRATION_ROUNDTRIP"
EXPECTED_SYSTEM_IDENTIFIER_ENV = "GH_TEST_EXPECTED_PG_SYSTEM_IDENTIFIER"
IDENTITY_SQL = (
    "select system_identifier::text, current_database(), current_user "
    "from pg_catalog.pg_control_system()"
)

_LIBPQ_TARGET_KEYS = ("host", "hostaddr", "port", "dbname", "user", "password", "service")


class DatabaseIsolationError(RuntimeError):
    """A test tried to reach a database other than the dedicated test database."""


def protected_ports() -> frozenset[int]:
    raw = os.environ.get("GH_TEST_PROTECTED_PORTS")
    if not raw or not raw.strip():
        return DEFAULT_PROTECTED_PORTS
    extra = set()
    for token in raw.split(","):
        port = token.strip()
        if not (port.isascii() and port.isdecimal() and len(port) <= 5 and 1 <= int(port) <= 65535):
            raise ValueError("GH_TEST_PROTECTED_PORTS requires comma-separated ports from 1 to 65535.")
        extra.add(int(port))
    return DEFAULT_PROTECTED_PORTS.union(extra)


def validate_test_database_url(raw_url: str) -> URL:
    """Return the URL only if it unambiguously names a disposable test database."""
    if not raw_url or not raw_url.strip():
        raise ValueError("TEST_DATABASE_URL must not be empty.")
    try:
        url = make_url(raw_url)
    except Exception as exc:
        raise ValueError("Invalid TEST_DATABASE_URL.") from exc
    if url.get_backend_name() != "postgresql":
        raise ValueError("TEST_DATABASE_URL must target PostgreSQL.")
    if not (url.database or "").endswith("_test"):
        raise ValueError("TEST_DATABASE_URL must name a database ending in _test.")
    if not url.host:
        raise ValueError("TEST_DATABASE_URL must name an explicit host.")
    if url.port is None:
        raise ValueError("TEST_DATABASE_URL must name an explicit port.")
    if url.port in protected_ports():
        raise ValueError(
            f"TEST_DATABASE_URL uses protected development port {url.port}."
        )
    return url


def approved_postgres_target(raw_url: str) -> tuple[URL, str]:
    url = validate_test_database_url(raw_url)
    if (url.host, url.port, url.database, url.username) != (
        "127.0.0.1", 5436, "grievancehub_test", "grievancehub_test"
    ) or url.query:
        raise DatabaseIsolationError("Expected the approved loopback endpoint, database and role.")
    pin = os.environ.get(EXPECTED_SYSTEM_IDENTIFIER_ENV, "").strip()
    if not (pin.isascii() and pin.isdecimal()):
        raise DatabaseIsolationError(f"{EXPECTED_SYSTEM_IDENTIFIER_ENV} requires a numeric server ID.")
    return url, pin


def verify_connection_identity(dbapi_connection, expected: URL, pin: str) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(IDENTITY_SQL)
        row = cursor.fetchone()
        if row is None:
            raise DatabaseIsolationError("PostgreSQL server identity unavailable.")
        system_identifier, database, user = row
        check_server_identity(
            expected, expected_system_identifier=pin, system_identifier=system_identifier,
            database=database, user=user,
        )
    finally:
        cursor.close()
        dbapi_connection.rollback()


def check_connection_target(
    expected: URL | None,
    *,
    host: object,
    port: object,
    dbname: object,
    user: object = None,
) -> None:
    """Raise unless the connection parameters match the dedicated test database."""
    for variable in ("PGHOSTADDR", "PGSERVICE"):
        if os.environ.get(variable):
            raise DatabaseIsolationError(
                f"PostgreSQL test connection refused: inherited {variable} can redirect the connection."
            )
    actual_port = int(port) if port not in (None, "") else LIBPQ_DEFAULT_PORT
    target = f"{host or '<default>'}:{actual_port}/{dbname or '<default>'}"
    if actual_port in protected_ports():
        raise DatabaseIsolationError(
            f"PostgreSQL test connection refused ({target}): protected development port."
        )
    if expected is None:
        raise DatabaseIsolationError(
            f"PostgreSQL test connection refused ({target}): configure "
            "TEST_DATABASE_URL with a dedicated _test database."
        )
    if (
        str(host or "") != str(expected.host or "")
        or actual_port != expected.port
        or str(dbname or "") != str(expected.database or "")
        or (expected.username is not None and str(user or "") != expected.username)
    ):
        raise DatabaseIsolationError(
            f"PostgreSQL test connection refused ({target}): destination differs "
            "from TEST_DATABASE_URL."
        )


def check_server_identity(
    expected: URL,
    *,
    expected_system_identifier: str | None,
    system_identifier: object,
    database: object,
    user: object,
) -> None:
    """Raise unless a live connection is the pinned disposable test server."""
    if not (expected_system_identifier or "").strip():
        raise DatabaseIsolationError(
            f"{EXPECTED_SYSTEM_IDENTIFIER_ENV} is required to pin the disposable server."
        )
    if str(system_identifier) != expected_system_identifier.strip():
        raise DatabaseIsolationError(
            "PostgreSQL server identity refused: system_identifier differs from "
            f"{EXPECTED_SYSTEM_IDENTIFIER_ENV}."
        )
    if str(database) != str(expected.database) or (
        expected.username is not None and str(user) != expected.username
    ):
        raise DatabaseIsolationError(
            f"PostgreSQL server identity refused: connected as {user}@{database}."
        )


def refuse_unexpected_rows(row_counts: dict[str, int]) -> None:
    """Raise if any table already holds rows; never clear them to proceed."""
    occupied = sorted((table, count) for table, count in row_counts.items() if count)
    if occupied:
        raise DatabaseIsolationError(
            f"Refusing to run against existing data in {occupied}; "
            "recreate the disposable database instead of deleting rows."
        )


def install_sqlalchemy_guard(expected: URL | None) -> None:
    from sqlalchemy import Engine, event

    @event.listens_for(Engine, "do_connect")
    def _refuse_unsafe_postgres_connection(dialect, _record, _cargs, cparams):
        if dialect.name != "postgresql":
            return
        check_connection_target(
            expected,
            host=cparams.get("host"),
            port=cparams.get("port"),
            dbname=cparams.get("dbname") or cparams.get("database"),
            user=cparams.get("user"),
        )


# The unguarded driver entry point, kept so negative tests can replace it with a
# tripwire and prove that refused connections never reach the driver.
original_psycopg_connect = None


def install_psycopg_guard(expected: URL | None) -> None:
    """Guard direct psycopg use, which SQLAlchemy listeners cannot see."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    global original_psycopg_connect
    if original_psycopg_connect is not None:
        return
    original_psycopg_connect = psycopg.Connection.connect.__func__

    def guarded_connect(cls, conninfo: str = "", **kwargs):
        target = {k: v for k, v in kwargs.items() if k in _LIBPQ_TARGET_KEYS and v is not None}
        params = conninfo_to_dict(make_conninfo(conninfo, **target))
        if params.get("service") or params.get("hostaddr"):
            raise DatabaseIsolationError(
                "PostgreSQL test connection refused: service/hostaddr targets are not allowed."
            )
        check_connection_target(
            expected,
            host=params.get("host"),
            port=params.get("port"),
            dbname=params.get("dbname"),
            user=params.get("user"),
        )
        return original_psycopg_connect(cls, conninfo, **kwargs)

    psycopg.Connection.connect = classmethod(guarded_connect)
    # psycopg.connect is bound to the original classmethod when psycopg is imported.
    psycopg.connect = psycopg.Connection.connect
