"""Loopback-only HTTP boundary for single-operator deployments.

Proxy forwarding headers are deliberately ignored. Run Uvicorn with
--no-proxy-headers and bind 127.0.0.1. This is not user authentication.
"""
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Scope, Receive, Send


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class LocalBoundaryMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        peer = (scope.get("client") or ("", 0))[0]
        # TestClient is an in-process ASGI transport, never a network peer.
        in_process = peer == "testclient"
        headers = {key.lower(): value.decode("latin-1") for key, value in scope["headers"]}
        try:
            host = urlsplit("http://" + headers.get(b"host", "")).hostname or ""
            origin = headers.get(b"origin")
            origin_url = urlsplit(origin) if origin else None
            allowed = (_loopback(peer) or in_process) and (
                _loopback(host) or (in_process and host == "testserver"))
            if origin_url is not None:
                allowed = allowed and origin_url.scheme in {"http", "https"} and _loopback(origin_url.hostname or "")
            allowed = allowed and headers.get(b"sec-fetch-site") != "cross-site"
        except ValueError:
            allowed = False
        if not allowed:
            await JSONResponse(status_code=403, content={"detail": "Local access required."})(scope, receive, send)
            return
        await self.app(scope, receive, send)
