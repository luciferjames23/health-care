"""Tests for the mobile API skeleton: /hospital/config and the error format.

Offline: builds a small app with the mobile router; never imports main.py (DB).
"""
import os
import sys

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BACKEND_DIR)

from mobile_api.errors import MobileError, MobileRoute  # noqa: E402
from mobile_api.router import router as mobile_router  # noqa: E402

HOSPITAL_ENV = ("HOSPITAL_NAME", "HOSPITAL_LOGO_URL", "HOSPITAL_PRIMARY_COLOR", "HOSPITAL_SUPPORT_PHONE",
                "HOSPITAL_EMERGENCY_PHONE", "HOSPITAL_ADDRESS", "HOSPITAL_MAP_URL", "HOSPITAL_VISITING_HOURS",
                "HOSPITAL_OPD_HOURS", "HOSPITAL_FACILITIES")
BASE = "/api/mobile/v1"


class EchoIn(BaseModel):
    phone: str
    count: int


def build_app():
    app = FastAPI()

    # Extra mobile-style routes to exercise the error format (registered before the
    # catch-all by mounting on their own router with the same prefix).
    probe = APIRouter(prefix=BASE + "/_probe", route_class=MobileRoute)

    @probe.post("/echo")
    def echo(body: EchoIn):
        return body

    @probe.get("/raise-mobile")
    def raise_mobile():
        raise MobileError(409, "SLOT_TAKEN", "This slot is no longer available")

    @probe.get("/crash")
    def crash():
        raise RuntimeError("db password=secret leaked?")

    app.include_router(probe)
    app.include_router(mobile_router)

    # A non-mobile route on the same app: must keep FastAPI's default formats.
    @app.post("/api/other")
    def other(body: EchoIn):
        return body

    return app


@pytest.fixture
def client(monkeypatch):
    for name in HOSPITAL_ENV:
        monkeypatch.delenv(name, raising=False)
    return TestClient(build_app(), raise_server_exceptions=False)


def assert_error(resp, status, code):
    assert resp.status_code == status
    body = resp.json()
    assert set(body) == {"error_code", "message"}
    assert body["error_code"] == code
    assert isinstance(body["message"], str) and body["message"]
    return body


def test_config_defaults(client):
    resp = client.get(BASE + "/hospital/config")
    assert resp.status_code == 200
    body = resp.json()
    contact = {"support_phone", "emergency_phone", "address", "map_url", "visiting_hours", "opd_hours"}
    assert set(body) == {"name", "logo_url", "primary_color", "languages", "facilities"} | contact
    assert all(body[name] is None for name in contact) and body["facilities"] == []
    assert body["name"] == "Hospital"
    assert body["logo_url"] is None
    assert body["primary_color"] == "#0F766E"
    assert body["support_phone"] is None
    assert [lang["code"] for lang in body["languages"]] == ["en", "ta", "hi", "te", "ml", "kn", "ur"]
    assert all(lang["name"] for lang in body["languages"])


def test_config_reads_env(client, monkeypatch):
    monkeypatch.setenv("HOSPITAL_NAME", "City Care")
    monkeypatch.setenv("HOSPITAL_LOGO_URL", "https://example.org/logo.png")
    monkeypatch.setenv("HOSPITAL_PRIMARY_COLOR", "#123456")
    monkeypatch.setenv("HOSPITAL_SUPPORT_PHONE", "+910000000000")
    body = client.get(BASE + "/hospital/config").json()
    assert body["name"] == "City Care"
    assert body["logo_url"] == "https://example.org/logo.png"
    assert body["primary_color"] == "#123456"
    assert body["support_phone"] == "+910000000000"


def test_contact_details(client, monkeypatch):
    values = {"HOSPITAL_EMERGENCY_PHONE": "044 0000 0000", "HOSPITAL_ADDRESS": "1 Example Street",
              "HOSPITAL_MAP_URL": "https://maps.example.org/?q=1,2", "HOSPITAL_VISITING_HOURS": "4 pm to 7 pm",
              "HOSPITAL_OPD_HOURS": "9 am to 5 pm", "HOSPITAL_FACILITIES": "Pharmacy, , Laboratory ,"}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    body = client.get(BASE + "/hospital/config").json()
    assert body["facilities"] == ["Pharmacy", "Laboratory"]
    for name in set(values) - {"HOSPITAL_FACILITIES"}:
        assert body[name.removeprefix("HOSPITAL_").lower()] == values[name]


@pytest.mark.parametrize("value", ["", "  ", "+91XXXXXXXXXX", "undefined", "1", "javascript:alert(1)", "http://example.org"])
def test_unusable_numbers_and_links_count_as_missing(client, monkeypatch, value):
    for name in ("HOSPITAL_EMERGENCY_PHONE", "HOSPITAL_SUPPORT_PHONE", "HOSPITAL_MAP_URL"):
        monkeypatch.setenv(name, value)
    body = client.get(BASE + "/hospital/config").json()
    assert (body["emergency_phone"], body["support_phone"], body["map_url"]) == (None, None, None)


def test_empty_env_values_fall_back_to_defaults(client, monkeypatch):
    monkeypatch.setenv("HOSPITAL_NAME", "  ")
    monkeypatch.setenv("HOSPITAL_LOGO_URL", "")
    body = client.get(BASE + "/hospital/config").json()
    assert body["name"] == "Hospital"
    assert body["logo_url"] is None


def test_config_is_public(client):
    assert client.get(BASE + "/hospital/config").status_code == 200  # no Authorization header


@pytest.mark.parametrize("method", ["get", "post", "put", "delete"])
def test_unknown_route_under_prefix_uses_error_format(client, method):
    resp = getattr(client, method)(BASE + "/does/not/exist")
    assert_error(resp, 404, "NOT_FOUND")


def test_prefix_root_uses_error_format(client):
    assert_error(client.get(BASE + "/"), 404, "NOT_FOUND")


def test_validation_error_format_does_not_echo_input(client):
    resp = client.post(BASE + "/_probe/echo", json={"phone": "123456", "count": "not-a-number"})
    body = assert_error(resp, 422, "VALIDATION_ERROR")
    assert body["message"].startswith("count:")
    assert "not-a-number" not in body["message"]


def test_missing_body_is_validation_error(client):
    assert_error(client.post(BASE + "/_probe/echo"), 422, "VALIDATION_ERROR")


def test_mobile_error_passthrough(client):
    body = assert_error(client.get(BASE + "/_probe/raise-mobile"), 409, "SLOT_TAKEN")
    assert body["message"] == "This slot is no longer available"


def test_unexpected_error_is_generic_and_hides_details(client):
    body = assert_error(client.get(BASE + "/_probe/crash"), 500, "INTERNAL_ERROR")
    assert "secret" not in body["message"]


def test_non_mobile_routes_keep_default_formats(client):
    resp = client.post("/api/other", json={"phone": "1"})
    assert resp.status_code == 422
    assert "detail" in resp.json() and "error_code" not in resp.json()
    resp = client.get("/api/unknown")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not Found"}


def test_main_mounts_mobile_router():
    with open(os.path.join(BACKEND_DIR, "main.py"), encoding="utf-8") as fh:
        source = fh.read()
    assert "from mobile_api.router import router as mobile_api_router" in source
    assert source.count("app.include_router(mobile_api_router)") == 1
