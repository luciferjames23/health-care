"""Tunnel guard: limit what is reachable through a public tunnel (ngrok / Cloudflare).

When a request arrives with a Host or X-Forwarded-Host that ends with one of
TUNNEL_HOST_SUFFIXES, only paths under TUNNEL_ALLOWED_PREFIXES and the exact
routes in TUNNEL_EXACT_ROUTES are served; everything else gets a 404 JSON response. Requests addressed to localhost,
127.0.0.1 or a LAN address never match a tunnel suffix and pass untouched.

Written as a pure ASGI middleware (not BaseHTTPMiddleware) so it does not
interfere with streaming responses or background tasks of other routes.
"""
import json
import os
from typing import Iterable, List, Tuple

DEFAULT_TUNNEL_HOST_SUFFIXES = ".ngrok-free.app,.ngrok-free.dev,.ngrok.io,.ngrok.app,.trycloudflare.com"
DEFAULT_TUNNEL_ALLOWED_PREFIXES = "/api/mobile/v1,/api/whatsapp/webhook,/health"

# Served for exactly this method and path, whatever TUNNEL_ALLOWED_PREFIXES says. The
# Razorpay webhook has no login: its handler refuses any request without a valid signature.
TUNNEL_EXACT_ROUTES = frozenset({("POST", "/api/razorpay/webhook")})

_NOT_FOUND_BODY = json.dumps({"error_code": "NOT_FOUND", "message": "Not found"}).encode("utf-8")


def _split_csv(value: str) -> List[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _hostname(raw: str) -> str:
    """Lower-case host without port; tolerates '[::1]:8000' style IPv6 hosts."""
    host = (raw or "").strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def _is_tunnel_host(hosts: Iterable[str], suffixes: Tuple[str, ...]) -> bool:
    for raw in hosts:
        host = _hostname(raw)
        if not host:
            continue
        for suffix in suffixes:
            bare = suffix.lstrip(".")
            if host == bare or host.endswith("." + bare):
                return True
    return False


def _configured_suffixes(value: str = None) -> Tuple[str, ...]:
    if value is None:
        value = os.getenv("TUNNEL_HOST_SUFFIXES", DEFAULT_TUNNEL_HOST_SUFFIXES)
    return tuple(s.lower() for s in _split_csv(value))


def _request_hosts(scope) -> List[str]:
    hosts: List[str] = []
    for name, value in scope.get("headers") or []:
        if name in (b"host", b"x-forwarded-host"):
            # X-Forwarded-Host may hold a comma-separated chain; check every entry.
            hosts.extend(value.decode("latin-1").split(","))
    return hosts


def arrived_through_tunnel(scope) -> bool:
    """Same rule as the guard, for code that treats tunnel requests differently."""
    return _is_tunnel_host(_request_hosts(scope), _configured_suffixes())


def _path_allowed(path: str, prefixes: Tuple[str, ...]) -> bool:
    # Match on a path-segment boundary so "/healthz" or "/api/mobile/v1x" are not allowed.
    if ".." in path.split("/"):
        return False
    for prefix in prefixes:
        prefix = prefix.rstrip("/") or "/"
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _exact_route_allowed(scope) -> bool:
    return scope.get("type") == "http" and (scope.get("method"), scope.get("path")) in TUNNEL_EXACT_ROUTES


class TunnelGuardMiddleware:
    def __init__(self, app, host_suffixes: str = None, allowed_prefixes: str = None):
        self.app = app
        self.host_suffixes = _configured_suffixes(host_suffixes)
        self.allowed_prefixes = tuple(
            _split_csv(
                allowed_prefixes if allowed_prefixes is not None
                else os.getenv("TUNNEL_ALLOWED_PREFIXES", DEFAULT_TUNNEL_ALLOWED_PREFIXES)
            )
        )

    async def __call__(self, scope, receive, send):
        if scope.get("type") not in ("http", "websocket") or not self.host_suffixes:
            await self.app(scope, receive, send)
            return

        if not _is_tunnel_host(_request_hosts(scope), self.host_suffixes):
            await self.app(scope, receive, send)
            return

        if _exact_route_allowed(scope) or _path_allowed(scope.get("path") or "", self.allowed_prefixes):
            await self.app(scope, receive, send)
            return

        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return

        await send({
            "type": "http.response.start",
            "status": 404,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(_NOT_FOUND_BODY)).encode("ascii")),
            ],
        })
        await send({"type": "http.response.body", "body": _NOT_FOUND_BODY})
