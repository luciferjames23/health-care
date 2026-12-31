"""Per-IP limit on POST /auth/otp/request."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mobile_api.services import ip_rate_limit

URL = "/api/mobile/v1/auth/otp/request"
TUNNEL = "demo.ngrok-free.app"
LIMIT = 20


class Ticker:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def ticker(monkeypatch):
    t = Ticker()
    monkeypatch.setattr(ip_rate_limit, "_clock", t)
    return t


@pytest.fixture
def ask(client, ticker, monkeypatch):
    """Unregistered phones without self-registration: an allowed request answers 404, a limited one 429."""
    monkeypatch.setenv("SELF_REGISTRATION_ENABLED", "false")

    def send(peer="10.0.0.5", forwarded=None, host=None, body=None, **headers):
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        if forwarded is not None:
            headers["X-Forwarded-For"] = forwarded
        if host:
            headers["Host"] = host
        http = TestClient(client.app, raise_server_exceptions=False, client=(peer, 50000))
        return http.post(URL, json={"phone": "+919810000001"} if body is None else body, headers=headers)
    return send


def use_up(ask, **kwargs):
    assert {ask(**kwargs).status_code for _ in range(LIMIT)} == {404}


def assert_limited(response):
    assert response.status_code == 429, response.text
    assert response.json() == {"error_code": "RATE_LIMITED",
                               "message": "Too many codes requested. Please try again later."}


def test_request_21_is_refused_and_other_addresses_are_not_affected(ask):
    use_up(ask)
    assert_limited(ask())
    assert ask(peer="10.0.0.6").status_code == 404


def test_spoofed_forwarded_for_from_a_non_tunnel_host_is_ignored(ask):
    for i in range(LIMIT):
        assert ask(forwarded=f"203.0.113.{i}").status_code == 404
    assert_limited(ask(forwarded="203.0.113.99"))
    assert_limited(ask(forwarded="203.0.113.99", host="evil-ngrok-free.app.example.com"))


def test_spoofed_forwarded_for_cannot_use_up_another_address(ask):
    use_up(ask, forwarded="10.0.0.6")
    assert ask(peer="10.0.0.6").status_code == 404


def test_tunnel_requests_are_counted_by_the_first_forwarded_address(ask):
    use_up(ask, peer="127.0.0.1", host=TUNNEL, forwarded="203.0.113.1, 10.1.1.1")
    assert_limited(ask(peer="127.0.0.1", host=TUNNEL, forwarded="203.0.113.1"))
    assert ask(peer="127.0.0.1", host=TUNNEL, forwarded="203.0.113.2, 203.0.113.1").status_code == 404
    assert ask(peer="127.0.0.1").status_code == 404


def test_tunnel_named_in_x_forwarded_host(ask):
    use_up(ask, peer="127.0.0.1", forwarded="203.0.113.1", X_Forwarded_Host=TUNNEL)
    assert_limited(ask(peer="127.0.0.2", forwarded="203.0.113.1", X_Forwarded_Host=TUNNEL))


def test_tunnel_suffixes_come_from_the_same_setting_as_the_guard(ask, monkeypatch):
    monkeypatch.setenv("TUNNEL_HOST_SUFFIXES", ".tunnel.example")
    use_up(ask, forwarded="203.0.113.1", host="a.tunnel.example")
    assert_limited(ask(forwarded="203.0.113.1", host="a.tunnel.example"))
    assert ask(forwarded="203.0.113.1", host=TUNNEL).status_code == 404  # counted as 10.0.0.5


@pytest.mark.parametrize("forwarded", [None, "", "not-an-ip", "unknown, 203.0.113.1"])
def test_tunnel_without_a_usable_address_falls_back_to_the_connection(ask, forwarded):
    use_up(ask, host=TUNNEL, forwarded=forwarded)
    assert_limited(ask(host=TUNNEL, forwarded=forwarded))


def test_window_slides_and_refused_requests_do_not_extend_it(ask, ticker):
    assert ask().status_code == 404
    ticker.now += 1800
    for _ in range(LIMIT - 1):
        ask()
    assert_limited(ask())
    ticker.now += 1800  # the first request is now an hour old
    assert ask().status_code == 404
    assert_limited(ask())


def test_malformed_requests_count_too(ask):
    for _ in range(LIMIT):
        assert ask(body={}).status_code == 422
    assert_limited(ask())


def test_other_routes_are_not_limited(client, ask):
    use_up(ask, peer="testclient")
    assert_limited(ask(peer="testclient"))
    assert client.get("/api/mobile/v1/hospital/config").status_code == 200
    assert client.post("/api/mobile/v1/auth/refresh", json={"refresh_token": "x" * 40}).status_code == 401


def test_a_limited_request_sends_and_stores_nothing(client, ask, fake_db, whatsapp):
    fake_db.add_patient(1, "+919810000001")
    for _ in range(LIMIT):
        ask(body={})
    commits = fake_db.commits
    assert_limited(ask())
    assert (fake_db.otps, whatsapp.sent, fake_db.commits) == ([], [], commits)


def test_memory_is_bounded(monkeypatch, ticker):
    monkeypatch.setattr(ip_rate_limit, "MAX_TRACKED_IPS", 3)
    for i in range(10):
        assert ip_rate_limit._allow(f"ip{i}")
    assert list(ip_rate_limit._hits) == ["ip7", "ip8", "ip9"]
    ticker.now += 3600
    ip_rate_limit._allow("new")
    assert list(ip_rate_limit._hits) == ["new"]


def test_openapi_shows_the_real_error_format():
    from mobile_api.router import router

    app = FastAPI()
    app.include_router(router)
    spec = app.openapi()
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            for status in ("400", "401", "403", "404", "409", "422", "429", "502"):
                schema = operation["responses"][status]["content"]["application/json"]["schema"]
                assert schema == {"$ref": "#/components/schemas/ErrorOut"}, (method, path, status)
    assert "HTTPValidationError" not in spec["components"]["schemas"]
