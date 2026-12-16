"""Network and database isolation for the test suite.

The refusal tests replace the real psycopg driver entry point with a tripwire,
so a passing test proves the guard refused the target *before* any connection
attempt; no protected development port is ever contacted.
"""

import os
import socket

import openai
import psycopg
import pytest
from pytest_socket import SocketBlockedError, SocketConnectBlockedError
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

import db_isolation


def test_external_tcp_connection_is_blocked():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        with pytest.raises(SocketConnectBlockedError):
            client.connect(("192.0.2.10", 443))


def test_localhost_dns_remains_available():
    assert socket.getaddrinfo("127.0.0.1", 5436)


def test_live_marker_is_registered(pytestconfig):
    assert any(
        str(marker).startswith("live:")
        for marker in pytestconfig.getini("markers")
    )


@pytest.fixture
def driver_tripwire(monkeypatch):
    """Record any call that gets past the guard to the real psycopg driver."""
    calls = []

    def tripwire(cls, conninfo="", **kwargs):
        calls.append((conninfo, sorted(kwargs)))
        raise AssertionError("guard let a connection reach the driver")

    monkeypatch.setattr(db_isolation, "original_psycopg_connect", tripwire)
    return calls


@pytest.mark.parametrize("port", [5432, 5433, 5434, 5435, 5437])
def test_sqlalchemy_refuses_development_ports_before_connecting(port, driver_tripwire, monkeypatch):
    monkeypatch.setenv("GH_TEST_PROTECTED_PORTS", "5437")
    engine = create_engine(
        f"postgresql+psycopg://grievancehub_user:secret@127.0.0.1:{port}/grievancehub"
    )
    try:
        monkeypatch.setattr(engine.dialect, "connect", lambda *a, **kw: pytest.fail("dialect connected"))
        with pytest.raises(db_isolation.DatabaseIsolationError, match="protected development port"):
            engine.connect()
    finally:
        engine.dispose()
    assert driver_tripwire == []


@pytest.mark.parametrize("port", [5432, 5433, 5434, 5435, 5437])
def test_direct_psycopg_refuses_development_ports_before_connecting(port, driver_tripwire, monkeypatch):
    monkeypatch.setenv("GH_TEST_PROTECTED_PORTS", "5437")
    with pytest.raises(db_isolation.DatabaseIsolationError, match="protected development port"):
        psycopg.connect(
            host="127.0.0.1", port=port, dbname="grievancehub",
            user="grievancehub_user", password="secret",
        )
    assert driver_tripwire == []


def test_direct_psycopg_without_port_uses_refused_default(driver_tripwire):
    with pytest.raises(db_isolation.DatabaseIsolationError, match="5432"):
        psycopg.connect("host=localhost dbname=grievancehub_test user=u password=p")
    assert driver_tripwire == []


def test_service_style_connection_is_refused(driver_tripwire):
    with pytest.raises(db_isolation.DatabaseIsolationError, match="service"):
        psycopg.connect("service=grievancehub")
    assert driver_tripwire == []


def test_without_test_database_url_every_postgres_target_is_refused():
    with pytest.raises(db_isolation.DatabaseIsolationError, match="TEST_DATABASE_URL"):
        db_isolation.check_connection_target(
            None, host="127.0.0.1", port=5436, dbname="grievancehub_test"
        )


@pytest.mark.parametrize(("variable", "value"), [("PGHOSTADDR", "192.0.2.10"), ("PGSERVICE", "other")])
@pytest.mark.parametrize("client", ["psycopg", "sqlalchemy"])
def test_inherited_destination_never_reaches_driver(variable, value, client, driver_tripwire, monkeypatch):
    monkeypatch.setenv(variable, value)
    url = "postgresql+psycopg://tester@127.0.0.1:5436/isolated_test"
    with pytest.raises(db_isolation.DatabaseIsolationError, match=variable):
        if client == "psycopg":
            psycopg.connect(host="127.0.0.1", port=5436, dbname="isolated_test", user="tester")
        else:
            engine = create_engine(url)
            try:
                engine.connect()
            finally:
                engine.dispose()
    assert driver_tripwire == []


def test_only_the_exact_test_database_is_accepted():
    expected = make_url("postgresql+psycopg://tester:pw@127.0.0.1:5436/grievancehub_test")
    db_isolation.check_connection_target(
        expected, host="127.0.0.1", port=5436, dbname="grievancehub_test", user="tester"
    )
    for target in (
        {"host": "localhost", "port": 5436, "dbname": "grievancehub_test", "user": "tester"},
        {"host": "127.0.0.1", "port": 5437, "dbname": "grievancehub_test", "user": "tester"},
        {"host": "127.0.0.1", "port": 5436, "dbname": "grievancehub", "user": "tester"},
        {"host": "127.0.0.1", "port": 5436, "dbname": "grievancehub_test", "user": "other"},
    ):
        with pytest.raises(db_isolation.DatabaseIsolationError):
            db_isolation.check_connection_target(expected, **target)


@pytest.mark.parametrize(
    ("raw_url", "reason"),
    [
        ("", "empty"),
        ("sqlite:///grievancehub_test.db", "PostgreSQL"),
        ("postgresql+psycopg://u:p@127.0.0.1:5436/grievancehub", "_test"),
        ("postgresql+psycopg://u:p@127.0.0.1/grievancehub_test", "explicit port"),
        ("postgresql+psycopg://u:p@/grievancehub_test", "explicit host"),
        ("postgresql+psycopg://u:p@127.0.0.1:5432/grievancehub_test", "protected"),
        ("postgresql+psycopg://u:p@127.0.0.1:5435/gh_integration_test", "protected"),
    ],
)
def test_unsafe_test_database_urls_are_rejected(raw_url, reason):
    with pytest.raises(ValueError, match=reason):
        db_isolation.validate_test_database_url(raw_url)


def test_dedicated_test_database_url_is_accepted():
    url = db_isolation.validate_test_database_url(
        "postgresql+psycopg://tester:pw@127.0.0.1:5436/grievancehub_test"
    )
    assert (url.host, url.port, url.database) == ("127.0.0.1", 5436, "grievancehub_test")


@pytest.mark.parametrize("extra", [None, "", "5437, 5438"])
def test_port_configuration_only_adds_protections(monkeypatch, extra):
    if extra is None:
        monkeypatch.delenv("GH_TEST_PROTECTED_PORTS", raising=False)
    else:
        monkeypatch.setenv("GH_TEST_PROTECTED_PORTS", extra)
    ports = {5432, 5433, 5434, 5435}
    if extra:
        ports.update({5437, 5438})
    assert db_isolation.protected_ports() == ports


@pytest.mark.parametrize("extra", ["abc", "-1", "0", "65536", "5437,,5438", "5437,"])
def test_invalid_protected_port_configuration_refuses_valid_target(monkeypatch, extra):
    monkeypatch.setenv("GH_TEST_PROTECTED_PORTS", extra)
    with pytest.raises(ValueError, match="GH_TEST_PROTECTED_PORTS"):
        db_isolation.validate_test_database_url("postgresql://tester@127.0.0.1:5436/isolated_test")


def test_real_provider_key_is_replaced_by_placeholder():
    assert os.environ["OPENAI_API_KEY"] == db_isolation.TEST_OPENAI_API_KEY


def test_ai_provider_client_cannot_reach_external_host():
    client = openai.OpenAI(
        api_key=db_isolation.TEST_OPENAI_API_KEY,
        base_url="https://192.0.2.10/v1",
        max_retries=0,
        timeout=5,
    )
    with pytest.raises(openai.APIConnectionError) as caught:
        client.models.list()

    chain, error = [], caught.value
    while error is not None:
        chain.append(error)
        error = error.__cause__ or error.__context__
    assert any(
        isinstance(item, (SocketBlockedError, SocketConnectBlockedError))
        for item in chain
    )
