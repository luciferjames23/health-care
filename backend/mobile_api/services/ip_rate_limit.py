"""Per-IP limits for POST /auth/otp/request and /auth/register, on top of the per-phone limits.

Counts are kept in this process's memory: they restart at zero when the server restarts, and
each worker process counts separately.
"""
import ipaddress
import threading
import time
from collections import OrderedDict, deque

from fastapi import Request

from mobile_api import tunnel_guard
from mobile_api.errors import RATE_LIMITED, MobileError

MAX_REQUESTS = 20
WINDOW_SECONDS = 3600
MAX_TRACKED_IPS = 10_000  # bounds memory; the IP that has been quiet the longest is dropped first

_hits: "OrderedDict[str, deque]" = OrderedDict()  # ordered by each IP's latest counted request
_registrations: "OrderedDict[str, deque]" = OrderedDict()  # the same, for /auth/register
_lock = threading.Lock()


def _clock() -> float:
    return time.monotonic()


def client_ip(request: Request) -> str:
    """X-Forwarded-For can be written by anyone, so it is only read for requests through a tunnel,
    where the connection itself always comes from the tunnel program."""
    if tunnel_guard.arrived_through_tunnel(request.scope):
        first = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(first))
        except ValueError:
            pass  # missing or not an address
    return request.client.host if request.client else "unknown"


def _allow(ip: str, hits: "OrderedDict[str, deque]" = _hits) -> bool:
    now = _clock()
    with _lock:
        while hits and next(iter(hits.values()))[-1] <= now - WINDOW_SECONDS:
            hits.popitem(last=False)
        times = hits.get(ip)
        if times is None:
            if len(hits) >= MAX_TRACKED_IPS:
                hits.popitem(last=False)
            times = hits[ip] = deque()
        while times and times[0] <= now - WINDOW_SECONDS:
            times.popleft()
        if len(times) >= MAX_REQUESTS:
            return False  # refused requests are not counted, so waiting always helps
        times.append(now)
        hits.move_to_end(ip)
        return True


def reset() -> None:
    """For tests."""
    with _lock:
        _hits.clear()
        _registrations.clear()


def limit_otp_requests(request: Request) -> None:
    """Route dependency."""
    if not _allow(client_ip(request)):
        raise MobileError(429, RATE_LIMITED, "Too many codes requested. Please try again later.")


def limit_registrations(request: Request) -> None:
    """Route dependency."""
    if not _allow(client_ip(request), _registrations):
        raise MobileError(429, RATE_LIMITED, "Too many registrations. Please try again later.")
