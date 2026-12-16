"""Public HTTPS acquisition: validate each hop and bind DNS to the connection.

Administrative imports use local file acquisition for private materials. Remote
imports cannot reach private services, and do not inherit environment proxies.
"""
import http.client
from ipaddress import ip_address
import socket
import ssl
from typing import Any
from urllib.request import Request
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, build_opener


def validate_source_url(url: str) -> None:
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port not in {None, 443}
            or any(ord(char) < 33 for char in url)):
        raise ValueError("Source URLs require public HTTPS on port 443 without credentials.")


def public_destination(host: str, port: int) -> str:
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses or any(not ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("Source destination must be publicly routable.")
    return str(addresses[0][4][0])


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    _context: ssl.SSLContext
    def connect(self) -> None:
        address = public_destination(self.host, self.port)
        # No second DNS lookup: TLS still verifies the original publisher name.
        sock = socket.create_connection((address, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


class _PublicHTTPSHandler(HTTPSHandler):
    _context: ssl.SSLContext | None

    def https_open(self, request: Request) -> http.client.HTTPResponse:
        validate_source_url(request.full_url)
        return self.do_open(_PublicHTTPSConnection, request, context=self._context)


class _PublicRedirectHandler(HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, request: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Request | None:
        validate_source_url(newurl)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def open_source_url(url: str, *, timeout: float) -> http.client.HTTPResponse:
    validate_source_url(url)
    opener = build_opener(ProxyHandler({}), _PublicHTTPSHandler(), _PublicRedirectHandler())
    return opener.open(url, timeout=timeout)
