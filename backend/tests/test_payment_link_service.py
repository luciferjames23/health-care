"""
Tests for Razorpay Payment Links in payment_gateway_service. The Razorpay client is a
MagicMock and the database is an in-memory store: nothing touches the network or Postgres.

Run from backend/:  python -m pytest tests/test_payment_link_service.py -q
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import requests

from config.config import Config
from services import payment_gateway_service as pgs

try:
    from razorpay.errors import BadRequestError
except ImportError:  # SDK not installed: same class name is all the service inspects
    class BadRequestError(Exception):
        pass


NOW = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
LINK_URL = "https://rzp.io/rzp/TEST123"


class FakeConn:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self, *args, **kwargs):
        cur = MagicMock()
        cur.__enter__.return_value = cur
        cur.__exit__.return_value = False
        return cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def _row(pid, status="PENDING", amount="499.50", **extra):
    row = {
        "id": pid, "payment_reference": f"PAY20261218{pid:04d}", "patient_id": 7,
        "appointment_id": None, "bill_id": None, "amount": Decimal(amount), "currency": "INR",
        "payment_status": status, "gateway": None, "gateway_order_id": None,
        "gateway_payment_id": None, "gateway_status": None,
        "gateway_link_id": None, "gateway_link_url": None, "gateway_link_expires_at": None,
        "booking_id": None, "patient_code": "PAT0007",
    }
    row.update(extra)
    return row


@pytest.fixture
def store(monkeypatch):
    rows = {
        1: _row(1),
        2: _row(2, status="SUCCESS"),
        3: _row(3, status="CANCELLED", gateway="razorpay", gateway_link_id="plink_OLD3",
                gateway_link_url=LINK_URL, gateway_link_expires_at=NOW + timedelta(minutes=10),
                gateway_status="link_created"),
    }
    conns = []
    saved = []

    def fake_conn():
        c = FakeConn()
        conns.append(c)
        return c

    def fake_fetch(cur, payment_id, for_update=False):
        row = rows.get(payment_id)
        return dict(row) if row else None

    def fake_save_link(cur, payment_id, link_id, url, expires_at):
        assert rows[payment_id]["gateway_link_id"] is None  # mirrors WHERE gateway_link_id IS NULL
        saved.append(payment_id)
        rows[payment_id].update(gateway="razorpay", gateway_link_id=link_id, gateway_link_url=url,
                                gateway_link_expires_at=expires_at, gateway_status="link_created")

    def fake_set_status(cur, payment_id, gateway_status):
        rows[payment_id]["gateway_status"] = gateway_status

    monkeypatch.setattr(pgs.db_config, "get_db_connection", fake_conn)
    monkeypatch.setattr(pgs, "_fetch_payment", fake_fetch)
    monkeypatch.setattr(pgs, "_save_gateway_link", fake_save_link)
    monkeypatch.setattr(pgs, "_set_link_status", fake_set_status)
    monkeypatch.setattr(pgs, "_now", lambda: NOW)
    monkeypatch.setattr(Config, "PAYMENT_MODE", "razorpay")
    monkeypatch.setattr(Config, "RAZORPAY_KEY_ID", "rzp_test_dummykey")
    monkeypatch.setattr(Config, "RAZORPAY_KEY_SECRET", "dummysecret")
    rows["_conns"] = conns
    rows["_saved"] = saved
    return rows


def _link(link_id="plink_TEST123", amount=49950, status="created", reference_id="1", expire_by=None):
    return {
        "id": link_id, "short_url": LINK_URL, "status": status, "amount": amount,
        "reference_id": reference_id,
        "expire_by": expire_by if expire_by is not None else int(NOW.timestamp()) + 20 * 60,
        "customer": {}, "notes": {"payment_id": reference_id},
    }


@pytest.fixture
def rzp(monkeypatch):
    client = MagicMock()
    client.payment_link.create.return_value = _link()
    monkeypatch.setattr(pgs, "get_razorpay_client", lambda: client)
    return client


# ─── create_payment_link_for_payment ──────────────────────────────────────────

def test_create_link_success_and_request_shape(store, rzp, caplog):
    caplog.set_level("DEBUG")
    result = pgs.create_payment_link_for_payment(1)

    assert result["created"] is True
    assert result["gateway_link_id"] == "plink_TEST123"
    assert result["gateway_link_url"] == LINK_URL
    assert result["gateway_status"] == "link_created"
    assert result["payment_status"] == "PENDING"
    assert result["amount_paise"] == 49950
    assert result["gateway_link_expires_at"] == NOW + timedelta(minutes=20)

    rzp.payment_link.create.assert_called_once()
    data = rzp.payment_link.create.call_args.kwargs["data"]
    assert data["amount"] == 49950 and isinstance(data["amount"], int)
    assert data["currency"] == "INR"
    assert data["accept_partial"] is False
    assert data["reference_id"] == "1"
    assert data["description"] == "Hospital payment"
    assert data["notify"] == {"sms": False, "email": False}
    assert data["reminder_enable"] is False
    assert "customer" not in data
    assert data["expire_by"] == int(NOW.timestamp()) + 20 * 60
    # Internal references only: no patient code, booking, phone or medical text.
    assert data["notes"] == {"payment_id": "1", "payment_reference": "PAY202612180001"}
    assert "PAT0007" not in str(data)

    assert store[1]["gateway_link_id"] == "plink_TEST123"
    assert store[1]["payment_status"] == "PENDING"  # payment_status is never changed here
    assert store["_conns"][-1].commits == 1 and store["_conns"][-1].closed
    # Neither secrets nor the full response/URL are logged.
    assert "dummysecret" not in caplog.text and LINK_URL not in caplog.text


def test_amount_always_from_db(store, rzp):
    store[1]["amount"] = Decimal("800")
    rzp.payment_link.create.return_value = _link(amount=80000)
    assert pgs.create_payment_link_for_payment(1)["amount_paise"] == 80000
    assert rzp.payment_link.create.call_args.kwargs["data"]["amount"] == 80000


def test_second_call_returns_same_link_without_razorpay(store, rzp):
    first = pgs.create_payment_link_for_payment(1)
    second = pgs.create_payment_link_for_payment(1)

    assert second["created"] is False
    assert second["gateway_link_id"] == first["gateway_link_id"] == "plink_TEST123"
    assert second["gateway_link_url"] == LINK_URL
    assert rzp.payment_link.create.call_count == 1
    assert store["_saved"] == [1]


def test_link_inside_reuse_margin_is_not_returned(store, rzp):
    store[1].update(gateway_link_id="plink_OLD", gateway_link_url=LINK_URL,
                    gateway_link_expires_at=NOW + timedelta(seconds=59))
    with pytest.raises(pgs.PaymentLinkExpiredError):
        pgs.create_payment_link_for_payment(1)
    rzp.payment_link.create.assert_not_called()
    assert store[1]["gateway_link_id"] == "plink_OLD"


def test_link_just_outside_margin_is_reused(store, rzp):
    store[1].update(gateway_link_id="plink_OLD", gateway_link_url=LINK_URL,
                    gateway_link_expires_at=NOW + timedelta(seconds=61))
    assert pgs.create_payment_link_for_payment(1)["gateway_link_id"] == "plink_OLD"
    rzp.payment_link.create.assert_not_called()


def test_expired_link_raises_and_keeps_row(store, rzp):
    store[1].update(gateway_link_id="plink_OLD", gateway_link_url=LINK_URL,
                    gateway_link_expires_at=NOW - timedelta(minutes=5))
    with pytest.raises(pgs.PaymentLinkExpiredError):
        pgs.create_payment_link_for_payment(1)
    rzp.payment_link.create.assert_not_called()
    assert store["_saved"] == []


def test_naive_expiry_timestamp_treated_as_utc(store, rzp):
    store[1].update(gateway_link_id="plink_OLD", gateway_link_url=LINK_URL,
                    gateway_link_expires_at=(NOW + timedelta(minutes=10)).replace(tzinfo=None))
    assert pgs.create_payment_link_for_payment(1)["created"] is False


@pytest.mark.parametrize("pid", [2, 3])
def test_non_pending_refused_even_with_existing_link(store, rzp, pid):
    with pytest.raises(pgs.PaymentNotPendingError):
        pgs.create_payment_link_for_payment(pid)
    rzp.payment_link.create.assert_not_called()


def test_missing_payment(store, rzp):
    with pytest.raises(pgs.PaymentNotFoundError):
        pgs.create_payment_link_for_payment(999)


def test_mock_mode_disables_links(store, rzp, monkeypatch):
    monkeypatch.setattr(Config, "PAYMENT_MODE", "mock")
    with pytest.raises(pgs.PaymentGatewayDisabledError):
        pgs.create_payment_link_for_payment(1)
    with pytest.raises(pgs.PaymentGatewayDisabledError):
        pgs.cancel_payment_link(3)
    rzp.payment_link.create.assert_not_called()
    rzp.payment_link.cancel.assert_not_called()


def test_live_keys_refused(store, rzp, monkeypatch):
    monkeypatch.setattr(Config, "RAZORPAY_KEY_ID", "rzp_live_abc")
    with pytest.raises(pgs.PaymentGatewayConfigError):
        pgs.create_payment_link_for_payment(1)
    rzp.payment_link.create.assert_not_called()


def test_expiry_below_razorpay_minimum_rejected(store, rzp):
    with pytest.raises(ValueError):
        pgs.create_payment_link_for_payment(1, expire_minutes=15)
    rzp.payment_link.create.assert_not_called()


def test_razorpay_error_wrapped_without_details(store, rzp, caplog):
    rzp.payment_link.create.side_effect = RuntimeError("response body with dummysecret")
    with pytest.raises(pgs.RazorpayGatewayError) as exc:
        pgs.create_payment_link_for_payment(1)
    assert "dummysecret" not in str(exc.value) and "dummysecret" not in caplog.text
    assert exc.value.__cause__ is None
    assert store[1]["gateway_link_id"] is None
    rzp.payment_link.all.assert_not_called()  # not a duplicate-reference error


@pytest.mark.parametrize("bad", [
    {"id": "plink_X"},                                        # no short_url
    {"short_url": LINK_URL},                                  # no id
    {"id": "order_X", "short_url": LINK_URL},                 # not a payment link id
    {"id": "plink_X", "short_url": "http://rzp.io/insecure"},  # not https
    None,
])
def test_unusable_response_not_saved(store, rzp, bad):
    rzp.payment_link.create.return_value = bad
    with pytest.raises(pgs.RazorpayGatewayError):
        pgs.create_payment_link_for_payment(1)
    assert store[1]["gateway_link_id"] is None


def test_save_failure_logs_orphan_link_id_only(store, rzp, monkeypatch, caplog):
    def broken_save(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(pgs, "_save_gateway_link", broken_save)

    with pytest.raises(RuntimeError):
        pgs.create_payment_link_for_payment(1)
    assert "plink_TEST123" in caplog.text
    assert LINK_URL not in caplog.text and "dummysecret" not in caplog.text
    assert store["_conns"][-1].commits == 0


def test_duplicate_reference_recovers_existing_link(store, rzp):
    rzp.payment_link.create.side_effect = BadRequestError("reference_id already exists")
    rzp.payment_link.all.return_value = {"payment_links": [
        _link(link_id="plink_OTHER", reference_id="99"),
        _link(link_id="plink_EARLIER"),
    ]}

    result = pgs.create_payment_link_for_payment(1)

    rzp.payment_link.all.assert_called_once_with({"reference_id": "1"})
    assert result["created"] is True
    assert result["gateway_link_id"] == "plink_EARLIER"
    assert store[1]["gateway_link_id"] == "plink_EARLIER"


@pytest.mark.parametrize("found", [
    _link(link_id="plink_EARLIER", status="cancelled"),
    _link(link_id="plink_EARLIER", amount=10000),
])
def test_duplicate_reference_unusable_link_not_saved(store, rzp, found):
    rzp.payment_link.create.side_effect = BadRequestError("reference_id already exists")
    rzp.payment_link.all.return_value = {"payment_links": [found]}
    with pytest.raises(pgs.RazorpayGatewayError):
        pgs.create_payment_link_for_payment(1)
    assert store[1]["gateway_link_id"] is None


def test_duplicate_reference_recovered_link_already_expiring(store, rzp):
    rzp.payment_link.create.side_effect = BadRequestError("reference_id already exists")
    rzp.payment_link.all.return_value = {"payment_links": [
        _link(link_id="plink_EARLIER", expire_by=int(NOW.timestamp()) + 30),
    ]}
    with pytest.raises(pgs.PaymentLinkExpiredError):
        pgs.create_payment_link_for_payment(1)
    assert store[1]["gateway_link_id"] is None


def test_duplicate_reference_not_found(store, rzp):
    rzp.payment_link.create.side_effect = BadRequestError("reference_id already exists")
    rzp.payment_link.all.return_value = {"payment_links": []}
    with pytest.raises(pgs.RazorpayGatewayError):
        pgs.create_payment_link_for_payment(1)


def test_other_bad_request_is_not_treated_as_duplicate(store, rzp):
    rzp.payment_link.create.side_effect = BadRequestError("The amount must be at least INR 1.00")
    with pytest.raises(pgs.RazorpayGatewayError):
        pgs.create_payment_link_for_payment(1)
    rzp.payment_link.all.assert_not_called()


def test_get_payment_status_includes_link(store, rzp):
    pgs.create_payment_link_for_payment(1)
    status = pgs.get_payment_status(1)
    assert status["gateway_link_id"] == "plink_TEST123"
    assert status["payment_status"] == "PENDING"


# ─── cancel_payment_link ──────────────────────────────────────────────────────

def test_cancel_without_link_does_not_call_razorpay(store, rzp):
    result = pgs.cancel_payment_link(1)
    assert result["cancelled"] is False and result["reason"] == "no_link"
    rzp.payment_link.cancel.assert_not_called()


def test_cancel_success(store, rzp):
    result = pgs.cancel_payment_link(3)
    rzp.payment_link.cancel.assert_called_once_with("plink_OLD3")
    assert result == {"payment_id": 3, "gateway_link_id": "plink_OLD3", "cancelled": True,
                      "gateway_status": "link_cancelled", "already": False}
    assert store[3]["gateway_status"] == "link_cancelled"
    assert store[3]["payment_status"] == "CANCELLED"  # payment_status untouched
    assert store["_conns"][-1].commits == 1


def test_cancel_is_idempotent(store, rzp):
    pgs.cancel_payment_link(3)
    again = pgs.cancel_payment_link(3)
    assert again["already"] is True
    assert rzp.payment_link.cancel.call_count == 1


@pytest.mark.parametrize("remote_status,expected", [("cancelled", "link_cancelled"), ("expired", "link_expired")])
def test_cancel_refused_but_link_already_closed(store, rzp, remote_status, expected):
    rzp.payment_link.cancel.side_effect = BadRequestError("cannot cancel")
    rzp.payment_link.fetch.return_value = {"id": "plink_OLD3", "status": remote_status}
    assert pgs.cancel_payment_link(3)["gateway_status"] == expected
    assert store[3]["gateway_status"] == expected


def test_cancel_refused_because_paid(store, rzp):
    rzp.payment_link.cancel.side_effect = BadRequestError("cannot cancel")
    rzp.payment_link.fetch.return_value = {"id": "plink_OLD3", "status": "paid"}
    with pytest.raises(pgs.PaymentLinkAlreadyPaidError):
        pgs.cancel_payment_link(3)
    assert store[3]["gateway_status"] == "link_created"


def test_cancel_when_razorpay_down(store, rzp, caplog):
    rzp.payment_link.cancel.side_effect = RuntimeError("timeout dummysecret")
    rzp.payment_link.fetch.side_effect = RuntimeError("timeout dummysecret")
    with pytest.raises(pgs.RazorpayGatewayError) as exc:
        pgs.cancel_payment_link(3)
    assert "dummysecret" not in str(exc.value) and "dummysecret" not in caplog.text
    assert store[3]["gateway_status"] == "link_created"


def test_duplicate_reference_recovered_link_expired_at_razorpay(store, rzp):
    # Creation timed out earlier but reached Razorpay; the retry comes after the expiry.
    rzp.payment_link.create.side_effect = BadRequestError("reference_id already exists")
    rzp.payment_link.all.return_value = {"payment_links": [_link(link_id="plink_EARLIER", status="expired")]}
    with pytest.raises(pgs.PaymentLinkExpiredError):
        pgs.create_payment_link_for_payment(1)
    assert store[1]["gateway_link_id"] is None


@pytest.mark.parametrize("status", ["link_cancelled", "link_expired"])
def test_closed_link_is_not_reused(store, rzp, status):
    store[1].update(gateway_link_id="plink_OLD", gateway_link_url=LINK_URL, gateway_status=status,
                    gateway_link_expires_at=NOW + timedelta(minutes=10))
    with pytest.raises(pgs.PaymentLinkExpiredError):
        pgs.create_payment_link_for_payment(1)


# ─── Timeout (real Razorpay SDK client, HTTP transport replaced) ──────────────

def _duplicate_reference_response():
    res = requests.Response()
    res.status_code = 400
    res._content = b'{"error": {"code": "BAD_REQUEST_ERROR", "description": "reference_id already exists"}}'
    return res


@pytest.mark.parametrize("call,pid,first_response,http_calls", [
    (lambda: pgs.create_payment_link_for_payment(1), 1, None, 1),
    (lambda: pgs.create_payment_link_for_payment(1), 1, _duplicate_reference_response, 2),  # lookup times out
    (lambda: pgs.cancel_payment_link(3), 3, None, 2),                                       # cancel, then fetch
    (lambda: pgs.create_order_for_payment(1), 1, None, 1),
    (lambda: pgs.get_payment_status(4, refresh=True), 4, None, 1),
], ids=["link-create", "link-lookup", "link-cancel", "order-create", "order-fetch"])
def test_timeout_leaves_row_unchanged_and_releases_lock(store, monkeypatch, caplog, call, pid, first_response, http_calls):
    pytest.importorskip("razorpay")
    store[4] = _row(4, gateway="razorpay", gateway_order_id="order_X")
    timeouts = []

    def fake_send(self, request, **kwargs):
        timeouts.append(kwargs["timeout"])
        if first_response and len(timeouts) == 1:
            return first_response()
        raise requests.exceptions.ReadTimeout("secret response content")
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fake_send)
    before = dict(store[pid])

    with pytest.raises(pgs.RazorpayGatewayError) as exc:
        call()

    assert timeouts == [10] * http_calls
    assert "secret" not in str(exc.value) and "secret" not in caplog.text
    assert len(str(exc.value)) < 100 and exc.value.__cause__ is None
    assert store[pid] == before
    conn = store["_conns"][-1]
    assert conn.commits == 0 and conn.closed
    if not pid == 4:  # order fetch is read only and holds no lock
        assert conn.rollbacks >= 1  # transaction ended: the FOR UPDATE row lock is released
