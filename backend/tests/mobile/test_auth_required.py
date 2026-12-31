"""Every mobile route except the public ones must answer 401 without a valid token.

The routes are read from the app itself, so a new endpoint is covered without editing this file.
"""
import re

import pytest
from fastapi import FastAPI

from mobile_api.router import PREFIX, router

# Contract endpoints marked "Auth: no" (#1-4). /auth/logout (#5) needs a token.
PUBLIC = {
    ("GET", f"{PREFIX}/hospital/config"),
    ("POST", f"{PREFIX}/auth/otp/request"),
    ("POST", f"{PREFIX}/auth/otp/verify"),
    ("POST", f"{PREFIX}/auth/refresh"),
}
# Needs a registration token, not a session: see test_registration.py.
REGISTER = ("POST", f"{PREFIX}/auth/register")
CONTRACT_ENDPOINTS = 29


def all_endpoints():
    app = FastAPI()
    app.include_router(router)
    return sorted((method.upper(), path) for path, item in app.openapi()["paths"].items() for method in item)


ENDPOINTS = all_endpoints()
PROTECTED = [e for e in ENDPOINTS if e not in PUBLIC and e != REGISTER]


def call(client, method, path, **kwargs):
    return client.request(method, re.sub(r"\{\w+\}", "1", path), **kwargs)


def assert_unauthorized(response):
    assert response.status_code == 401, response.text
    assert response.json()["error_code"] == "UNAUTHORIZED"


def test_the_list_of_endpoints_is_complete():
    assert len(ENDPOINTS) == CONTRACT_ENDPOINTS
    assert PUBLIC <= set(ENDPOINTS)
    assert all(path.startswith(PREFIX + "/") for _, path in ENDPOINTS)


@pytest.mark.parametrize("method,path", PROTECTED)
def test_protected_endpoint_needs_a_token(client, fake_db, method, path):
    assert_unauthorized(call(client, method, path))
    assert_unauthorized(call(client, method, path, json={}))  # 401 comes before body validation
    assert_unauthorized(call(client, method, path, headers={"Authorization": "Bearer not-a-token"}))
    assert (fake_db.commits, fake_db.rollbacks) == (0, 0)


@pytest.mark.parametrize("method,path", sorted(PUBLIC))
def test_public_endpoint_is_reachable_without_a_token(client, method, path):
    response = call(client, method, path)
    assert response.status_code == (200 if method == "GET" else 422), response.text


def test_no_endpoint_is_hidden_from_the_list():
    """include_in_schema=False would hide a route from the check above. Only the 404 fallback may."""
    import pathlib

    import mobile_api
    files = pathlib.Path(mobile_api.__file__).parent.rglob("*.py")
    hidden = [f.name for f in files for _ in re.findall(r"include_in_schema\s*=\s*False", f.read_text("utf-8"))]
    assert hidden == ["router.py"]
