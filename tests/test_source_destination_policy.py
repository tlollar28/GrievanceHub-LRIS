import socket
from urllib.request import Request

import pytest

from app.services import source_http


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "10.1.2.3", "169.254.169.254", "192.168.1.1", "0.0.0.0", "::ffff:127.0.0.1"])
def test_private_resolution_refused_before_connect(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("restricted connection attempted"))
    with pytest.raises(ValueError, match="publicly routable"):
        source_http._PublicHTTPSConnection("publisher.example").connect()


def test_pins_resolved_address_but_verifies_publisher_hostname(monkeypatch):
    calls = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))])
    marker = object()
    monkeypatch.setattr(socket, "create_connection", lambda address, timeout: calls.append(address) or marker)
    class TLS:
        def wrap_socket(self, sock, *, server_hostname):
            assert sock is marker
            calls.append(server_hostname)
            return marker
    connection = source_http._PublicHTTPSConnection("publisher.example")
    connection._context = TLS()
    connection.connect()
    assert calls == [("1.1.1.1", 443), "publisher.example"]


@pytest.mark.parametrize("url", ["http://example.com", "https://user:pass@example.com", "https://example.com:8443", "file:///private"])
def test_redirect_rejects_unsupported_target(url):
    with pytest.raises(ValueError):
        source_http._PublicRedirectHandler().redirect_request(Request("https://example.com"), None, 302, "", {}, url)


def test_https_redirect_to_loopback_is_rejected_at_connection(monkeypatch):
    request = source_http._PublicRedirectHandler().redirect_request(
        Request("https://example.com"), None, 302, "", {}, "https://127.0.0.1/private")
    assert request.full_url == "https://127.0.0.1/private"
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("redirect reached loopback"))
    with pytest.raises(ValueError):
        source_http._PublicHTTPSConnection("127.0.0.1").connect()
