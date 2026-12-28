"""
Tests for the Razorpay payment-order layer. The Razorpay client is mocked and the
database is replaced with an in-memory store: nothing touches the network or Postgres.

Run from backend/:  python -m pytest tests/test_payment_gateway_service.py -q
"""
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth_helper import get_current_user
from config.config import Config
from routers import payment_gateway as router_module
from services import payment_gateway_service as pgs


class FakeConn:
    def __init__(self):
        self.commits = 0
        self.closed = False

    def cursor(self, *args, **kwargs):
        cur = MagicMock()
        cur.__enter__.return_value = cur
        cur.__exit__.return_value = False
        return cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def store(monkeypatch):
    rows = {
        1: {
            "id": 1, "payment_reference": "PAYBAL202612181030001234", "patient_id": 7,
            "appointment_id": 3, "bill_id": None, "amount": Decimal("499.50"), "currency": "INR",
            "payment_status": "PENDING", "gateway": None, "gateway_order_id": None,
            "gateway_payment_id": None, "gateway_status": None,
            "booking_id": "BK1001", "patient_code": "PAT0007",
        },
        2: {
            "id": 2, "payment_reference": "PAY2", "patient_id": 7, "appointment_id": None,
            "bill_id": 11, "amount": Decimal("300.00"), "currency": "INR",
            "payment_status": "SUCCESS", "gateway": None, "gateway_order_id": None,
            "gateway_payment_id": None, "gateway_status": None,
            "booking_id": None, "patient_code": "PAT0007",
        },
    }
    conns = []

    def fake_conn():
        c = FakeConn()
        conns.append(c)
        return c

    def fake_fetch(cur, payment_id, for_update=False):
        row = rows.get(payment_id)
        return dict(row) if row else None

    def fake_save(cur, payment_id, order_id):
        assert rows[payment_id]["gateway_order_id"] is None
        rows[payment_id].update(gateway="razorpay", gateway_order_id=order_id, gateway_status="created")

    monkeypatch.setattr(pgs.db_config, "get_db_connection", fake_conn)
    monkeypatch.setattr(pgs, "_fetch_payment", fake_fetch)
    monkeypatch.setattr(pgs, "_save_gateway_order", fake_save)
    monkeypatch.setattr(Config, "PAYMENT_MODE", "razorpay")
    monkeypatch.setattr(Config, "RAZORPAY_KEY_ID", "rzp_test_dummykey")
    monkeypatch.setattr(Config, "RAZORPAY_KEY_SECRET", "dummysecret")
    rows["_conns"] = conns
    return rows


@pytest.fixture
def rzp(monkeypatch):
    client = MagicMock()
    client.order.create.return_value = {"id": "order_TEST123", "status": "created", "amount": 49950}
    monkeypatch.setattr(pgs, "get_razorpay_client", lambda: client)
    return client


def test_create_order_success(store, rzp):
    result = pgs.create_order_for_payment(1)

    assert result["created"] is True
    assert result["gateway_order_id"] == "order_TEST123"
    assert result["gateway"] == "razorpay"
    assert result["gateway_status"] == "created"
    assert result["amount_paise"] == 49950

    rzp.order.create.assert_called_once()
    data = rzp.order.create.call_args.kwargs["data"]
    assert data["amount"] == 49950 and isinstance(data["amount"], int)
    assert data["currency"] == "INR"
    assert data["receipt"] == "1"
    assert data["notes"] == {
        "payment_id": "1", "payment_reference": "PAYBAL202612181030001234",
        "booking_id": "BK1001", "patient_code": "PAT0007",
    }
    assert store[1]["gateway_order_id"] == "order_TEST123"
    assert store["_conns"][-1].commits == 1
    assert store["_conns"][-1].closed


def test_duplicate_call_returns_same_order(store, rzp):
    first = pgs.create_order_for_payment(1)
    second = pgs.create_order_for_payment(1)

    assert second["gateway_order_id"] == first["gateway_order_id"] == "order_TEST123"
    assert second["created"] is False
    assert rzp.order.create.call_count == 1


def test_non_pending_payment_rejected(store, rzp):
    with pytest.raises(pgs.PaymentNotPendingError):
        pgs.create_order_for_payment(2)
    rzp.order.create.assert_not_called()
    assert store[2]["gateway_order_id"] is None


def test_missing_payment_not_found(store, rzp):
    with pytest.raises(pgs.PaymentNotFoundError):
        pgs.create_order_for_payment(999)


def test_missing_keys_error(store, monkeypatch):
    # Uses the real get_razorpay_client: it must fail on missing keys before importing the SDK.
    monkeypatch.setattr(Config, "RAZORPAY_KEY_ID", "")
    monkeypatch.setattr(Config, "RAZORPAY_KEY_SECRET", "")

    with pytest.raises(pgs.PaymentGatewayConfigError) as exc:
        pgs.create_order_for_payment(1)
    assert "RAZORPAY_KEY_ID" in str(exc.value) and "RAZORPAY_KEY_SECRET" in str(exc.value)
    assert store[1]["gateway_order_id"] is None


def test_live_keys_refused(store, rzp, monkeypatch):
    monkeypatch.setattr(Config, "RAZORPAY_KEY_ID", "rzp_live_abc")
    with pytest.raises(pgs.PaymentGatewayConfigError):
        pgs.create_order_for_payment(1)
    rzp.order.create.assert_not_called()


def test_mock_mode_disables_orders(store, rzp, monkeypatch):
    monkeypatch.setattr(Config, "PAYMENT_MODE", "mock")
    with pytest.raises(pgs.PaymentGatewayDisabledError):
        pgs.create_order_for_payment(1)
    rzp.order.create.assert_not_called()


def test_razorpay_error_wrapped_without_details(store, rzp, caplog):
    rzp.order.create.side_effect = RuntimeError("secret-ish response body dummysecret")
    with pytest.raises(pgs.RazorpayGatewayError) as exc:
        pgs.create_order_for_payment(1)
    assert "dummysecret" not in str(exc.value)
    assert "dummysecret" not in caplog.text
    assert exc.value.__cause__ is None
    assert store[1]["gateway_order_id"] is None


def test_rupees_to_paise():
    assert pgs.rupees_to_paise(Decimal("499.50")) == 49950
    assert pgs.rupees_to_paise("1234.565") == 123457  # half-up, no float error
    assert pgs.rupees_to_paise(Decimal("1.00")) == 100
    with pytest.raises(pgs.InvalidPaymentAmountError):
        pgs.rupees_to_paise(Decimal("0.50"))
    with pytest.raises(pgs.InvalidPaymentAmountError):
        pgs.rupees_to_paise(None)


def test_get_payment_status_stored_and_refresh(store, rzp):
    pgs.create_order_for_payment(1)
    rzp.order.fetch.return_value = {"id": "order_TEST123", "status": "attempted", "amount": 49950,
                                    "amount_paid": 0, "amount_due": 49950, "currency": "INR",
                                    "attempts": 1, "notes": {"payment_id": "1"}}

    stored = pgs.get_payment_status(1)
    assert stored["payment_status"] == "PENDING"
    assert stored["gateway_order_id"] == "order_TEST123"
    assert "gateway_order" not in stored
    rzp.order.fetch.assert_not_called()

    refreshed = pgs.get_payment_status(1, refresh=True)
    assert refreshed["gateway_order"]["status"] == "attempted"
    assert "notes" not in refreshed["gateway_order"]


# ─── Router ────────────────────────────────────────────────────────────────────

def _client(role="ADMIN"):
    app = FastAPI()
    app.include_router(router_module.router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": 1, "role": role}
    return TestClient(app)


def test_router_create_and_status(store, rzp):
    c = _client()
    r = c.post("/api/payments/1/razorpay-order")
    assert r.status_code == 200 and r.json()["gateway_order_id"] == "order_TEST123"
    assert c.get("/api/payments/1/status").json()["gateway_status"] == "created"
    assert c.post("/api/payments/2/razorpay-order").status_code == 409
    assert c.post("/api/payments/999/razorpay-order").status_code == 404


def test_router_rejects_patient_role(store, rzp):
    r = _client(role="PATIENT").post("/api/payments/1/razorpay-order")
    assert r.status_code == 403
    rzp.order.create.assert_not_called()
