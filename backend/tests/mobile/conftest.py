"""Shared fixtures for mobile API tests. Offline: no PostgreSQL, no WhatsApp, no main.py."""
import os
import sys

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)
TESTS_MOBILE_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_MOBILE_DIR not in sys.path:
    sys.path.insert(0, TESTS_MOBILE_DIR)

from fakes import Clock, FakeDB, install  # noqa: E402


class FakeWhatsApp:
    """Stands in for voice.whatsapp_client. Default: real mode, sender supports components."""

    def __init__(self):
        self.mock = False
        self.sent = []
        self.succeed = True

    def is_mock_mode(self):
        return self.mock

    def send_template_message(self, to_number, template_name="hospital_patient_welcome", language_code="en",
                              components=None):
        self.sent.append({"to": to_number, "template": template_name, "language": language_code,
                          "components": components})
        return {"success": self.succeed}


@pytest.fixture
def fake_db(monkeypatch):
    db = FakeDB()
    install(monkeypatch, db)
    return db


@pytest.fixture
def clock(monkeypatch):
    from mobile_api.services import otp_service, registration_service, token_service

    c = Clock()
    monkeypatch.setattr(otp_service, "_now", c)
    monkeypatch.setattr(token_service, "_now", c)
    monkeypatch.setattr(registration_service, "_now", c)
    return c


@pytest.fixture
def whatsapp(monkeypatch):
    from mobile_api.services import otp_service

    wa = FakeWhatsApp()
    monkeypatch.setattr(otp_service, "_whatsapp_client", lambda: wa)
    return wa


@pytest.fixture
def mobile_env(monkeypatch):
    for name in ("DEV_FIXED_OTP", "ENVIRONMENT", "MOBILE_OTP_TEMPLATE_NAME", "SELF_REGISTRATION_ENABLED"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_earlier_otp_requests():
    """The per-IP counts live in memory and every TestClient has the same address."""
    from mobile_api.services import ip_rate_limit

    ip_rate_limit.reset()


@pytest.fixture
def client(fake_db, clock, whatsapp, mobile_env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from mobile_api.router import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def push_events(monkeypatch):
    """Tests never reach the Expo push service. Appointment changes are recorded as (kind, appointment id)
    instead of being sent in a background thread."""
    import requests
    from mobile_api.services import push_notifications

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to call the real push service")

    monkeypatch.setattr(requests, "post", refuse)
    recorded = []
    monkeypatch.setattr(push_notifications, "appointment_changed", lambda kind, appointment_id:
                        recorded.append((kind, appointment_id)))
    return recorded
