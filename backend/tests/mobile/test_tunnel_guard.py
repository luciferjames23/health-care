"""Tests for mobile_api/tunnel_guard.py. Offline: uses a tiny app, never imports main.py (DB)."""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BACKEND_DIR)

from mobile_api.tunnel_guard import TunnelGuardMiddleware  # noqa: E402

NGROK = "abc123.ngrok-free.app"


def build_app(**guard_kwargs):
    app = FastAPI()

    @app.get("/api/appointments")
    def appointments():
        return {"route": "appointments"}

    @app.get("/api/mobile/v1/hospital/config")
    def hospital_config():
        return {"route": "config"}

    @app.get("/api/whatsapp/webhook")
    def webhook_verify():
        return {"route": "webhook"}

    @app.post("/api/whatsapp/webhook")
    def webhook_post():
        return {"route": "webhook-post"}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/healthz")
    def healthz():
        return {"status": "nope"}

    app.add_middleware(TunnelGuardMiddleware, **guard_kwargs)
    return app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("TUNNEL_HOST_SUFFIXES", raising=False)
    monkeypatch.delenv("TUNNEL_ALLOWED_PREFIXES", raising=False)
    return TestClient(build_app())


def assert_blocked(resp):
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith("application/json")
    assert resp.json() == {"error_code": "NOT_FOUND", "message": "Not found"}


def test_tunnel_host_blocks_dashboard_api(client):
    assert_blocked(client.get("/api/appointments", headers={"Host": NGROK}))


def test_tunnel_host_allows_mobile_api(client):
    resp = client.get("/api/mobile/v1/hospital/config", headers={"Host": NGROK})
    assert resp.status_code == 200
    assert resp.json() == {"route": "config"}


def test_localhost_unchanged(client):
    for host in ("localhost:8000", "127.0.0.1:8000", "192.168.1.20:8000", "testserver"):
        resp = client.get("/api/appointments", headers={"Host": host})
        assert resp.status_code == 200, host
        assert resp.json() == {"route": "appointments"}


def test_webhook_allowed_through_tunnel(client):
    assert client.get("/api/whatsapp/webhook", headers={"Host": NGROK}).json() == {"route": "webhook"}
    assert client.post("/api/whatsapp/webhook", headers={"Host": NGROK}).json() == {"route": "webhook-post"}


def test_health_allowed_but_not_lookalike_paths(client):
    assert client.get("/health", headers={"Host": NGROK}).status_code == 200
    assert_blocked(client.get("/healthz", headers={"Host": NGROK}))
    assert_blocked(client.get("/api/mobile/v1x", headers={"Host": NGROK}))


def test_docs_blocked_through_tunnel(client):
    assert_blocked(client.get("/docs", headers={"Host": NGROK}))
    assert_blocked(client.get("/openapi.json", headers={"Host": NGROK}))


def test_dot_dot_segments_blocked(client):
    assert_blocked(client.get("/api/mobile/v1/../../appointments", headers={"Host": NGROK}))


def test_x_forwarded_host_detected_even_with_local_host(client):
    # e.g. ngrok --host-header=rewrite: Host is localhost but X-Forwarded-Host is the tunnel.
    resp = client.get(
        "/api/appointments",
        headers={"Host": "localhost:8000", "X-Forwarded-Host": "x.trycloudflare.com"},
    )
    assert_blocked(resp)


def test_host_matching_is_case_and_port_insensitive(client):
    assert_blocked(client.get("/api/appointments", headers={"Host": "ABC.NGROK.IO:443"}))
    assert_blocked(client.get("/api/appointments", headers={"Host": "ngrok.io"}))


def test_suffix_must_match_on_label_boundary(client):
    # "evilngrok.io" is not "*.ngrok.io"
    resp = client.get("/api/appointments", headers={"Host": "evilngrok.io"})
    assert resp.status_code == 200


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("TUNNEL_HOST_SUFFIXES", ".example-tunnel.dev")
    monkeypatch.setenv("TUNNEL_ALLOWED_PREFIXES", "/health")
    c = TestClient(build_app())
    assert_blocked(c.get("/api/mobile/v1/hospital/config", headers={"Host": "a.example-tunnel.dev"}))
    assert c.get("/health", headers={"Host": "a.example-tunnel.dev"}).status_code == 200
    # default suffixes no longer apply
    assert c.get("/api/appointments", headers={"Host": NGROK}).status_code == 200


def test_main_registers_guard():
    with open(os.path.join(BACKEND_DIR, "main.py"), encoding="utf-8") as fh:
        source = fh.read()
    assert "from mobile_api.tunnel_guard import TunnelGuardMiddleware" in source
    assert "app.add_middleware(TunnelGuardMiddleware)" in source
