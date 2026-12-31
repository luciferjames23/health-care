"""
Tests for POST /api/razorpay/webhook. Signatures are computed here and the database is an
in-memory store with commit/rollback: nothing touches the network or Postgres.

Run from backend/:  python -m pytest tests/test_razorpay_webhook.py -q
"""
import copy
import hashlib
import hmac
import json
import re
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config.config import Config
from routers.razorpay_webhook import router
from services import razorpay_webhook_service as rws

SECRET = "whsec_unit_test_secret"
LINK_ID = "plink_TEST1"
ORDER_ID = "order_TEST2"
PAY_ID = "pay_TEST1"
PHONE, EMAIL, NAME = "+919812345678", "patient@example.com", "Asha Example"


# ─── In-memory database ────────────────────────────────────────────────────────

class FakeDb:
    def __init__(self):
        self.payments = {}
        self.events = {}
        self.commits = 0
        self.connections = 0
        self.locks = 0
        self.fail_on = None  # SQL prefix that raises

    def connect(self):
        self.connections += 1
        return FakeConn(self)


class FakeConn:
    def __init__(self, db):
        self.db = db
        self.rollback()

    def rollback(self):
        self.payments = copy.deepcopy(self.db.payments)
        self.events = copy.deepcopy(self.db.events)

    def commit(self):
        self.db.payments, self.db.events = self.payments, self.events
        self.db.commits += 1
        self.rollback()

    def close(self):
        pass

    def cursor(self, *args, **kwargs):
        return FakeCursor(self)


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rowcount = -1
        self.row = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def fetchone(self):
        return self.row

    def execute(self, sql, params=()):
        sql = " ".join(sql.split())
        if self.conn.db.fail_on and sql.startswith(self.conn.db.fail_on):
            raise RuntimeError(f"db error quoting {PHONE}")

        if sql.startswith("INSERT INTO razorpay_webhook_events"):
            columns = ("event_id", "event_type", "gateway_link_id", "gateway_order_id",
                       "gateway_payment_id", "amount_paise")
            event = dict(zip(columns, params), result="needs_review", payment_id=None)
            self.rowcount = 0 if event["event_id"] in self.conn.events else 1
            self.conn.events.setdefault(event["event_id"], event)
        elif sql.startswith("UPDATE razorpay_webhook_events"):
            payment_id, result, note, event_id = params
            self.conn.events[event_id].update(payment_id=payment_id, result=result, note=note)
            self.rowcount = 1
        elif sql.startswith("SELECT"):
            column = re.search(r"WHERE (\w+) = %s FOR UPDATE$", sql).group(1)
            self.conn.db.locks += 1
            self.row = next((dict(r) for r in self.conn.payments.values() if r[column] == params[0]), None)
        elif sql.startswith("UPDATE payments"):
            assert "updated_at = CURRENT_TIMESTAMP" in sql
            assert sql.endswith("WHERE id = %s AND payment_status = 'PENDING'")
            row = self.conn.payments[params[-1]]
            self.rowcount = int(row["payment_status"] == "PENDING")
            if self.rowcount:
                if "payment_status = 'SUCCESS'" in sql:
                    row.update(payment_status="SUCCESS", gateway_status="paid", gateway_payment_id=params[0])
                else:
                    row.update(gateway_status=params[0])
                row["updates"] += 1
        else:
            raise AssertionError(f"unexpected SQL: {sql}")


def _row(pid, status="PENDING", amount="499.50", **extra):
    return {"id": pid, "amount": Decimal(amount), "currency": "INR", "payment_status": status,
            "gateway_status": "link_created", "gateway_link_id": None, "gateway_order_id": None,
            "gateway_payment_id": None, "patient_id": 7, "checkout_context": None, "updates": 0, **extra}


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    fake.payments = {
        1: _row(1, gateway_link_id=LINK_ID),
        2: _row(2, gateway_order_id=ORDER_ID, gateway_status="created"),
    }
    monkeypatch.setattr(rws.db_config, "get_db_connection", fake.connect)
    monkeypatch.setattr(Config, "RAZORPAY_WEBHOOK_SECRET", SECRET)
    # What a refund does is tested in test_razorpay_refund.py; here only when one is started.
    fake.refund, fake.alert, fake.start = MagicMock(return_value=9), MagicMock(), MagicMock()
    monkeypatch.setattr(rws.refunds, "open_extra_payment_refund", fake.refund)
    monkeypatch.setattr(rws.refunds, "refund_unusable_payment_in_background", fake.start)
    monkeypatch.setattr(rws.refunds, "alert_staff", fake.alert)
    monkeypatch.setattr(rws.refunds, "is_known_gateway_payment",
                        lambda cur, pay_id: any(r["gateway_payment_id"] == pay_id for r in fake.payments.values()))
    return fake


@pytest.fixture
def confirmed(monkeypatch):
    hook = MagicMock()
    monkeypatch.setattr(rws, "on_payment_confirmed", hook)
    return hook


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


# ─── Payloads ──────────────────────────────────────────────────────────────────

def _payment(order_id="order_OF_LINK", amount=49950, pay_id=PAY_ID, **extra):
    return {"entity": {"id": pay_id, "order_id": order_id, "amount": amount, "currency": "INR",
                       "contact": PHONE, "email": EMAIL, "notes": {"name": NAME}, **extra}}


def link_event(event="payment_link.paid", link_id=LINK_ID, reference="1", **payment):
    body = {"payment_link": {"entity": {"id": link_id, "reference_id": reference,
                                        "customer": {"name": NAME, "contact": PHONE}}}}
    if event == "payment_link.paid":
        body["payment"] = _payment(**payment)
    return {"event": event, "payload": body}


def payment_event(event="payment.captured", order_id=ORDER_ID, **payment):
    return {"event": event, "payload": {"payment": _payment(order_id=order_id, **payment)}}


def order_event(receipt="2", **payment):
    return {"event": "order.paid", "payload": {
        "payment": _payment(order_id=ORDER_ID, **payment),
        "order": {"entity": {"id": ORDER_ID, "receipt": receipt}}}}


def sign(body: bytes, secret=SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def send(client, payload, event_id="evt_1", body=None, signature=None):
    raw = json.dumps(payload).encode()
    headers = {"X-Razorpay-Signature": signature if signature is not None else sign(raw)}
    if event_id:
        headers["X-Razorpay-Event-Id"] = event_id
    return client.post("/api/razorpay/webhook", content=body or raw, headers=headers)


def assert_result(resp, result):
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "result": result}


# ─── Signature and body ────────────────────────────────────────────────────────

def test_paid_link_marks_success_and_calls_hook_once_after_commit(client, db, confirmed):
    seen = []
    confirmed.side_effect = lambda pid: seen.append((db.payments[pid]["payment_status"], db.commits))

    assert_result(send(client, link_event()), "processed")

    row = db.payments[1]
    assert (row["payment_status"], row["gateway_status"], row["gateway_payment_id"]) == ("SUCCESS", "paid", PAY_ID)
    confirmed.assert_called_once_with(1)
    assert seen == [("SUCCESS", 1)]
    assert db.locks == 1
    event = db.events["evt_1"]
    assert event["payment_id"] == 1 and event["amount_paise"] == 49950 and event["result"] == "processed"
    assert db.payments[2]["updates"] == 0


@pytest.mark.parametrize("signature", ["", "0" * 64, "é", sign(b"{}", "other-secret")])
def test_bad_signature_is_400_and_processes_nothing(client, db, confirmed, signature):
    signature = signature.encode("utf-8")
    assert send(client, link_event(), signature=signature).status_code == 400
    assert db.connections == 0
    confirmed.assert_not_called()


def test_missing_signature_header_is_400(client, db):
    assert client.post("/api/razorpay/webhook", content=b"{}").status_code == 400
    assert db.connections == 0


@pytest.mark.parametrize("secret", ["", "  ", None])
def test_missing_secret_is_503_and_processes_nothing(client, db, monkeypatch, secret):
    monkeypatch.setattr(Config, "RAZORPAY_WEBHOOK_SECRET", secret)
    raw = json.dumps(link_event()).encode()
    assert send(client, link_event(), signature=sign(raw, "")).status_code == 503
    assert db.connections == 0


def test_tampered_body_rejected(client, db):
    raw = json.dumps(link_event()).encode()
    resp = send(client, None, body=raw.replace(b"49950", b"49951"), signature=sign(raw))
    assert resp.status_code == 400
    assert db.connections == 0


@pytest.mark.parametrize("raw", [b"not json", b"[1]", b"\xff\xfe"])
def test_signed_but_unusable_body_is_400(client, db, raw):
    assert send(client, None, body=raw, signature=sign(raw)).status_code == 400
    assert db.connections == 0


# ─── Idempotency ───────────────────────────────────────────────────────────────

def test_duplicate_event_ignored(client, db, confirmed):
    send(client, link_event())
    before = copy.deepcopy((db.payments, db.events))
    assert_result(send(client, link_event()), "duplicate")
    assert (db.payments, db.events) == before
    confirmed.assert_called_once()


def test_missing_event_id_still_deduplicates(client, db, confirmed):
    assert_result(send(client, link_event(), event_id=None), "processed")
    assert_result(send(client, link_event(), event_id=None), "duplicate")
    confirmed.assert_called_once()


@pytest.mark.parametrize("fail_on", ["SELECT", "UPDATE payments", "UPDATE razorpay_webhook_events"])
def test_processing_error_is_500_and_event_can_be_retried(client, db, confirmed, caplog, fail_on):
    db.fail_on = fail_on
    resp = send(client, link_event())
    assert resp.status_code == 500
    assert PHONE not in resp.text and PHONE not in caplog.text
    assert db.events == {}
    assert db.payments[1]["payment_status"] == "PENDING"
    confirmed.assert_not_called()

    db.fail_on = None
    assert_result(send(client, link_event()), "processed")
    assert db.payments[1]["payment_status"] == "SUCCESS"
    confirmed.assert_called_once_with(1)


def test_hook_failure_does_not_undo_or_retry_the_payment(client, db, confirmed):
    confirmed.side_effect = RuntimeError("boom")
    assert_result(send(client, link_event()), "processed")
    assert db.payments[1]["payment_status"] == "SUCCESS"


# ─── Success events ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("payload", [payment_event(), order_event()])
def test_order_events_mark_success(client, db, confirmed, payload):
    assert_result(send(client, payload), "processed")
    assert db.payments[2]["payment_status"] == "SUCCESS"
    confirmed.assert_called_once_with(2)


@pytest.mark.parametrize("payment", [
    {"amount": 49949}, {"amount": 49951}, {"amount": None}, {"amount": "49950"},
    {"currency": "USD"}, {"pay_id": None},
])
def test_payment_details_mismatch_needs_review(client, db, confirmed, payment):
    assert_result(send(client, link_event(**payment)), "needs_review")
    assert db.payments[1]["updates"] == 0
    assert db.events["evt_1"]["result"] == "needs_review"
    confirmed.assert_not_called()
    # Refunded when it is known what was paid, else left to staff.
    refundable = payment in ({"amount": 49949}, {"amount": 49951})
    assert db.refund.call_count == db.start.call_count == int(refundable)
    assert db.alert.call_count == int(not refundable)


@pytest.mark.parametrize("change", [
    {"payment_status": "CANCELLED"},
    {"payment_status": "FAILED"},
    {"payment_status": "REFUNDED"},
    {"gateway_status": "link_expired"},
    {"gateway_status": "link_cancelled"},
])
def test_payment_for_a_closed_row_needs_review(client, db, confirmed, change):
    db.payments[1].update(change)
    before = copy.deepcopy(db.payments)
    assert_result(send(client, link_event()), "needs_review")
    assert db.payments == before
    assert db.events["evt_1"]["payment_id"] == 1 and db.events["evt_1"]["note"]
    confirmed.assert_not_called()
    assert db.refund.call_args.args[2:4] == (PAY_ID, 49950)
    db.start.assert_called_once_with(9)


def test_repeat_event_for_the_recorded_payment_is_ignored(client, db, confirmed):
    assert_result(send(client, payment_event()), "processed")
    before = copy.deepcopy(db.payments)
    assert_result(send(client, order_event(), event_id="evt_2"), "ignored")
    assert db.payments == before
    assert db.events["evt_2"]["payment_id"] == 2
    assert db.events["evt_2"]["note"] == "repeat of already recorded payment"
    confirmed.assert_called_once_with(2)


@pytest.mark.parametrize("stored,incoming", [
    (PAY_ID, "pay_SECOND"),
    (None, PAY_ID),  # paid outside Razorpay: no gateway payment id on the row
    (None, None),    # two missing ids are not a match
])
def test_second_payment_for_a_paid_row_needs_review(client, db, confirmed, stored, incoming):
    db.payments[1].update(payment_status="SUCCESS", gateway_payment_id=stored)
    before = copy.deepcopy(db.payments)
    assert_result(send(client, link_event(pay_id=incoming)), "needs_review")
    assert db.payments == before
    assert db.events["evt_1"]["payment_id"] == 1
    assert db.events["evt_1"]["note"] .startswith("second payment for an already paid row")
    assert db.refund.call_count == int(bool(incoming))
    confirmed.assert_not_called()


@pytest.mark.parametrize("payload", [
    link_event(reference="99"), link_event(reference=None),
    order_event(receipt="99"),
    payment_event(notes={"payment_id": "99"}),
])
def test_reference_mismatch_needs_review(client, db, confirmed, payload):
    assert_result(send(client, payload), "needs_review")
    assert db.payments[1]["updates"] == db.payments[2]["updates"] == 0
    confirmed.assert_not_called()
    db.refund.assert_not_called()  # whose payment it is cannot be trusted
    db.alert.assert_called_once()


@pytest.mark.parametrize("payload", [
    link_event(link_id="plink_UNKNOWN"),
    # reference_id and notes name payment 1, but no gateway id matches: not trusted.
    payment_event(order_id="order_UNKNOWN", notes={"payment_id": "1"}),
])
def test_unknown_payment_ignored(client, db, confirmed, payload):
    assert_result(send(client, payload), "ignored")
    assert db.events["evt_1"]["payment_id"] is None
    assert db.payments[1]["updates"] == 0
    confirmed.assert_not_called()


# ─── Failure, link status and other events ─────────────────────────────────────

def test_failed_keeps_pending_and_a_retry_can_succeed(client, db, confirmed):
    assert_result(send(client, payment_event("payment.failed", pay_id="pay_FAILED")), "processed")
    row = db.payments[2]
    assert (row["payment_status"], row["gateway_status"], row["gateway_payment_id"]) == ("PENDING", "failed", None)
    confirmed.assert_not_called()

    assert_result(send(client, payment_event(), event_id="evt_2"), "processed")
    assert db.payments[2]["payment_status"] == "SUCCESS"
    confirmed.assert_called_once_with(2)


def test_failed_after_captured_does_not_downgrade(client, db, confirmed):
    send(client, payment_event())
    before = copy.deepcopy(db.payments)
    assert_result(send(client, payment_event("payment.failed"), event_id="evt_2"), "ignored")
    assert db.payments == before


@pytest.mark.parametrize("event,status", [
    ("payment_link.expired", "link_expired"), ("payment_link.cancelled", "link_cancelled"),
])
def test_link_status_events(client, db, confirmed, event, status):
    assert_result(send(client, link_event(event)), "processed")
    assert (db.payments[1]["payment_status"], db.payments[1]["gateway_status"]) == ("PENDING", status)
    confirmed.assert_not_called()


@pytest.mark.parametrize("event", ["payment_link.expired", "payment_link.cancelled"])
def test_link_status_after_paid_changes_nothing(client, db, confirmed, event):
    send(client, link_event())
    before = copy.deepcopy(db.payments)
    assert_result(send(client, link_event(event), event_id="evt_2"), "ignored")
    assert db.payments == before


def test_failed_does_not_reopen_an_expired_link(client, db):
    db.payments[2]["gateway_status"] = "link_expired"
    assert_result(send(client, payment_event("payment.failed")), "ignored")
    assert db.payments[2]["gateway_status"] == "link_expired"


@pytest.mark.parametrize("payload", [{"event": "refund.created", "payload": {}}, {}, {"event": 5, "payload": []}])
def test_other_events_ignored(client, db, payload):
    assert_result(send(client, payload), "ignored")
    assert db.locks == 0


# ─── Privacy ───────────────────────────────────────────────────────────────────

def test_logs_and_event_rows_hold_no_secret_signature_or_customer_data(client, db, caplog, capsys):
    caplog.set_level("DEBUG")
    raw = json.dumps(link_event()).encode()
    send(client, link_event())
    send(client, link_event())
    send(client, link_event(), event_id="evt_2")
    send(client, link_event(), signature="bad-signature-value")
    send(client, payment_event("payment.failed"), event_id="evt_3")
    db.fail_on = "INSERT"
    send(client, link_event(), event_id="evt_4")

    assert "Payment 1 confirmed" in caplog.text  # the real stub ran
    out = capsys.readouterr()
    text = caplog.text + out.out + out.err + repr(db.events)
    for private in (SECRET, sign(raw), "bad-signature-value", PHONE, EMAIL, NAME, "reference_id", '"payload"'):
        assert private not in text


def test_main_mounts_the_webhook():
    from pathlib import Path
    source = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    assert "app.include_router(razorpay_webhook_router)" in source
