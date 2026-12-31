"""
Tests for refunds through the Razorpay API (services/razorpay_refund_service.py), alone and
together with the webhook endpoint and the booking service.

The Razorpay client is a MagicMock with a small in-memory refund list; booking and messages are
replaced. By default the database is an in-memory stand-in. To run the same tests on the real SQL,
point RAZORPAY_REFUND_TEST_DSN at an EMPTY, THROWAWAY PostgreSQL database (tables are dropped).

Run from backend/:  python -m pytest tests/test_razorpay_refund.py -q
"""
import copy
import hashlib
import hmac
import json
import os
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config.config import Config
from routers.razorpay_webhook import router
from services import payment_gateway_service as pgs
from services import razorpay_booking_service as booking
from services import razorpay_refund_service as svc
from services import razorpay_webhook_service as rws

SECRET = "whsec_refund_test"
CODE = "WA_919876543210"
PAY_ID, LINK_ID = "pay_TEST1", "plink_TEST1"
DSN = os.getenv("RAZORPAY_REFUND_TEST_DSN")
CTX = {"type": "NEW_APPOINTMENT", "conversation_code": CODE, "language": "ENGLISH", "patient_id": 7,
       "dependent": None, "doctor_id": 3, "department_id": 2, "appointment_date": "2030-01-15",
       "appointment_time": "10:30", "reason": "x"}


# ─── In-memory database ───────────────────────────────────────────────────────

class FakeStore:
    def __init__(self):
        self.t = {"payments": {}, "refunds": {}, "alerts": [], "events": {}}
        self.fail_alerts = False

    def connect(self):
        return FakeConn(self)

    def payment(self, pid=1):
        return self.t["payments"].get(pid)

    def payments(self):
        return list(self.t["payments"].values())

    def refunds(self):
        return list(self.t["refunds"].values())

    def alerts(self):
        return self.t["alerts"]

    def make_due(self):
        for r in self.t["refunds"].values():
            r["due"] = True

    def add_payment(self, **values):
        pid = max(self.t["payments"], default=0) + 1
        self.t["payments"][pid] = {**PAYMENT, "id": pid, **values}
        return pid


PAYMENT = {"payment_reference": "PAYREF1", "patient_id": 7, "appointment_id": None, "bill_id": None,
           "amount": Decimal("800.00"), "currency": "INR", "payment_status": "PENDING", "payment_method": "UPI",
           "gateway": "razorpay", "gateway_payment_id": None, "gateway_link_id": LINK_ID,
           "gateway_order_id": None, "gateway_status": "link_created", "checkout_context": CTX,
           "booking_status": None, "booking_attempts": None, "booking_error": None}


class FakeConn:
    def __init__(self, store):
        self.store, self.before = store, copy.deepcopy(store.t)

    def cursor(self, *a, **k):
        return FakeCursor(self.store)

    def commit(self):
        self.before = copy.deepcopy(self.store.t)

    def rollback(self):
        self.store.t = copy.deepcopy(self.before)

    def close(self):
        self.rollback()


class FakeCursor:
    def __init__(self, store):
        self.store, self.rows, self.rowcount = store, [], 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def execute(self, sql, p=()):
        sql, t = " ".join(sql.split()), self.store.t
        pays, refs = t["payments"], t["refunds"]
        self.rows, self.rowcount = [], 1
        if sql.startswith(("SAVEPOINT", "ROLLBACK TO")):
            pass
        elif sql.startswith("SELECT id FROM payments WHERE gateway_payment_id = %s"):
            self.rows = [{"id": r["id"]} for r in pays.values() if r["gateway_payment_id"] == p[0]][:1]
        elif "FROM payments WHERE" in sql and "FOR UPDATE" in sql and sql.startswith("SELECT id"):
            column = sql.split(" WHERE ")[-1].split(" = ")[0]
            self.rows = [dict(r, patient_code="P7") for r in pays.values() if r.get(column) == p[0]][:1]
        elif sql.startswith("SELECT p.id FROM payments p"):
            self.rows = [{"id": r["id"]} for r in pays.values()
                         if r["payment_status"] == "SUCCESS" and not r["appointment_id"] and r["gateway_payment_id"]
                         and (r["booking_status"] == "FAILED" or (r["booking_attempts"] or 0) >= p[0])
                         and (r["checkout_context"] or {}).get("type") == p[1]
                         and not any(x["payment_id"] == r["id"] for x in refs.values())]
        elif sql.startswith("UPDATE payments SET payment_status = 'SUCCESS'"):
            pays[p[1]].update(payment_status="SUCCESS", gateway_status="paid", gateway_payment_id=p[0])
        elif sql.startswith("UPDATE payments SET payment_status = %s"):
            pays[p[1]]["payment_status"] = p[0]
        elif sql.startswith("UPDATE payments SET gateway_status = %s"):
            pays[p[1]]["gateway_status"] = p[0]
        elif sql.startswith("UPDATE payments SET booking_status = %s"):
            pays[p[4]].update(booking_status=p[0], booking_attempts=p[1], booking_error=p[2])
        elif sql.startswith("INSERT INTO payments") and "RETURNING id" in sql:
            pid = self.store.add_payment(payment_reference=p[0], patient_id=p[1], amount=p[2], gateway_payment_id=p[3],
                                         payment_status="SUCCESS", gateway_status="paid", gateway_link_id=None,
                                         checkout_context=json.loads(p[4]))
            self.rows = [{"id": pid}]
        elif sql.startswith("INSERT INTO payments"):
            self.store.add_payment(payment_reference=p[0], patient_id=p[1], amount=p[4], payment_status="REFUNDED",
                                   transaction_reference=p[5], gateway=None, gateway_link_id=None, checkout_context=None)
        elif sql.startswith("INSERT INTO refunds"):
            assert "ON CONFLICT (gateway_payment_id) WHERE refund_kind = 'AUTO' DO NOTHING" in sql
            if p[8] == "AUTO" and any(r["refund_kind"] == "AUTO" and r["gateway_payment_id"] == p[7] for r in refs.values()):
                return
            rid = len(refs) + 1
            refs[rid] = dict(zip(("refund_reference", "payment_id", "patient_id", "appointment_id", "bill_id",
                                  "refund_amount", "refund_reason", "gateway_payment_id", "refund_kind",
                                  "conversation_code"), p), refund_id=rid, status="PENDING", gateway="razorpay",
                             gateway_refund_id=None, gateway_status=None, attempts=0, last_error=None, due=False)
            self.rows = [dict(refs[rid])]
        elif sql.startswith("SELECT COALESCE(SUM(refund_amount)"):
            mine = [r for r in refs.values() if r["payment_id"] == p[0]]
            self.rows = [{"done": sum(r["refund_amount"] for r in mine if r["status"] == "SUCCESS"),
                          "pending": sum(r["refund_amount"] for r in mine if r["status"] == "PENDING"
                                         or (r["status"] == "FAILED" and r["refund_kind"] == "AUTO"))}]
        elif sql.startswith("SELECT refund_id, refund_reference") and "WHERE refund_id = %s" in sql:
            self.rows = [dict(refs[p[0]])] if p[0] in refs else []
        elif sql.startswith("SELECT refund_id, refund_reference"):
            found = [r for r in refs.values() if r["gateway_payment_id"] == p[0] and (
                r["gateway_refund_id"] == p[1] or r["refund_reference"] == p[2] or r["status"] == "FAILED"
                or (r["refund_kind"] == "AUTO" and r["status"] == "PENDING" and not r["gateway_refund_id"]))]
            found.sort(key=lambda r: (r["gateway_refund_id"] != p[1], r["refund_reference"] != p[2]))
            self.rows = [dict(r) for r in found[:1]]
        elif sql.startswith("SELECT refund_id FROM refunds"):
            self.rows = [{"refund_id": r["refund_id"]} for r in refs.values() if r["status"] == "PENDING" and r["due"]]
        elif sql.startswith("SELECT r.refund_id"):
            r = refs[p[0]]
            self.rows = [{**r, "payment_status": pays[r["payment_id"]]["payment_status"]}]
        elif sql.startswith("UPDATE refunds SET attempts = %s"):
            refs[p[3]].update(attempts=p[0], last_error=p[1], due=False)
        elif sql.startswith("UPDATE refunds SET gateway_refund_id = %s"):
            refs[p[5]].update(gateway_refund_id=p[0], gateway_status=p[1], status=p[2], last_error=None, due=False)
        elif sql.startswith("INSERT INTO escalations"):
            if self.store.fail_alerts:
                raise RuntimeError("alerts down")
            t["alerts"].append({"conversation_code": p[0], "patient_id": p[1], "reason": p[2], "details": p[3]})
        elif sql.startswith("INSERT INTO razorpay_webhook_events"):
            self.rowcount = int(p[0] not in t["events"])
            t["events"].setdefault(p[0], {})
        elif sql.startswith("UPDATE razorpay_webhook_events"):
            t["events"][p[3]] = {"payment_id": p[0], "result": p[1], "note": p[2]}
        else:
            raise AssertionError(f"unexpected SQL: {sql}")


# ─── Real PostgreSQL (optional) ───────────────────────────────────────────────

class PgStore:
    SCHEMA = """
        DROP TABLE IF EXISTS razorpay_webhook_events, escalations, conversations, refunds, payments, patients CASCADE;
        CREATE TABLE patients (id INT PRIMARY KEY, patient_code TEXT);
        INSERT INTO patients VALUES (7, 'P7'), (8, 'P8');
        CREATE TABLE conversations (id INT PRIMARY KEY, conversation_code VARCHAR(255));
        INSERT INTO conversations VALUES (1, 'WA_919876543210');
        CREATE TABLE payments (id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, payment_reference VARCHAR(255),
            patient_id INT REFERENCES patients(id), appointment_id INT, bill_id INT, amount NUMERIC, currency VARCHAR(50),
            payment_method VARCHAR(50), payment_status VARCHAR(50), transaction_reference VARCHAR(50),
            payment_date TIMESTAMP, payer_type VARCHAR(50), created_at TIMESTAMP, updated_at TIMESTAMP);
        CREATE TABLE refunds (refund_id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, bill_id INT, patient_id INT,
            refund_date TIMESTAMP, refund_amount NUMERIC, refund_reason TEXT, payment_method VARCHAR(50), approved_by INT,
            status VARCHAR(50), payment_id INT REFERENCES payments(id), appointment_id INT,
            refund_reference VARCHAR(64) UNIQUE, created_at TIMESTAMPTZ, updated_at TIMESTAMPTZ);
        CREATE TABLE escalations (id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, conversation_id INT, patient_id INT,
            escalation_reason VARCHAR(255), patient_question VARCHAR(255), status VARCHAR(50),
            created_at TIMESTAMP, updated_at TIMESTAMP);
    """

    def __init__(self):
        import psycopg2
        import psycopg2.extras
        self.pg = psycopg2
        migrations = Path(__file__).resolve().parent.parent / "migrations"
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute(self.SCHEMA)
            for number in ("063", "064", "065", "066", "068", "068"):
                cur.execute(next(migrations.glob(f"{number}_*.sql")).read_text(encoding="utf-8"))
        conn.close()

    def connect(self):
        return self.pg.connect(DSN)

    def _query(self, sql, params=()):
        conn = self.connect()
        with conn, conn.cursor(cursor_factory=self.pg.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
        conn.close()
        return rows

    def payment(self, pid=1):
        return next(iter(self._query("SELECT * FROM payments WHERE id = %s", (pid,))), None)

    def payments(self):
        return self._query("SELECT * FROM payments ORDER BY id")

    def refunds(self):
        return self._query("SELECT * FROM refunds ORDER BY refund_id")

    def alerts(self):
        return self._query("SELECT e.*, c.conversation_code, escalation_reason AS reason, patient_question AS details "
                           "FROM escalations e LEFT JOIN conversations c ON c.id = e.conversation_id ORDER BY e.id")

    def make_due(self):
        self._query("UPDATE refunds SET next_attempt_at = CURRENT_TIMESTAMP")

    def add_payment(self, **values):
        row = {**PAYMENT, **values}
        row["checkout_context"] = json.dumps(row["checkout_context"]) if row["checkout_context"] else None
        columns = ", ".join(row)
        return self._query(f"INSERT INTO payments ({columns}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING id",
                           tuple(row.values()))[0]["id"]

    @property
    def fail_alerts(self):
        return False

    @fail_alerts.setter
    def fail_alerts(self, value):
        self._query("ALTER TABLE escalations DROP COLUMN patient_question")


# ─── Fixtures ─────────────────────────────────────────────────────────────────

class Razorpay:
    """The refund part of the API: refunds per receipt, with a settable status."""

    def __init__(self):
        self.items, self.status, self.created = [], "processed", 0
        self.payment = MagicMock()
        self.payment.refund.side_effect = self._refund
        self.payment.fetch_multiple_refund.side_effect = lambda pay_id, data=None: {
            "items": [dict(i) for i in self.items if i["payment_id"] == pay_id]}
        self.refund = MagicMock()
        self.refund.fetch.side_effect = lambda rid: dict(next(i for i in self.items if i["id"] == rid), status=self.status)

    def _refund(self, pay_id, data, headers=None):
        assert headers == {"X-Refund-Idempotency": data["receipt"]}
        self.created += 1
        self.items.append({"id": f"rfnd_{self.created}", "payment_id": pay_id, "amount": data["amount"],
                           "receipt": data["receipt"], "status": self.status})
        return dict(self.items[-1])


@pytest.fixture
def store(monkeypatch):
    s = PgStore() if DSN else FakeStore()
    monkeypatch.setattr(svc.db_config, "get_db_connection", s.connect)
    monkeypatch.setattr(Config, "PAYMENT_MODE", "razorpay")
    monkeypatch.setattr(Config, "RAZORPAY_WEBHOOK_SECRET", SECRET)
    return s


@pytest.fixture
def rzp(monkeypatch):
    client = Razorpay()
    monkeypatch.setattr(pgs, "_get_client", lambda: client)
    return client


@pytest.fixture
def messages(monkeypatch):
    sent = []
    monkeypatch.setattr(booking, "notify_patient", lambda pid, code, text: sent.append((code, text)))
    monkeypatch.setattr(booking, "_send", lambda pid, ctx, text, buttons: sent.append((ctx["conversation_code"], text)))
    monkeypatch.setattr(booking, "_save_conversation", lambda *a, **k: None)
    return sent


@pytest.fixture
def book(monkeypatch):
    result = MagicMock(return_value={"success": False, "error_code": booking.SLOT_UNAVAILABLE})
    monkeypatch.setattr(booking, "_book", result)
    return result


@pytest.fixture
def client(monkeypatch, store, rzp, messages, book):
    """The real webhook endpoint; its background threads run inline."""
    class Inline:
        def __init__(self, target, args=(), **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            self.run()
    monkeypatch.setattr(rws.threading, "Thread", Inline)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def send(client, payload, event_id):
    raw = json.dumps(payload).encode()
    resp = client.post("/api/razorpay/webhook", content=raw, headers={
        "X-Razorpay-Signature": hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest(),
        "X-Razorpay-Event-Id": event_id})
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


def paid_event(pay_id=PAY_ID, amount=80000, event="payment_link.paid", currency="INR"):
    return {"event": event, "payload": {
        "payment_link": {"entity": {"id": LINK_ID, "reference_id": "1"}},
        "payment": {"entity": {"id": pay_id, "amount": amount, "currency": currency}}}}


def failed_event():
    return {"event": "payment.failed", "payload": {
        "payment_link": {"entity": {"id": LINK_ID, "reference_id": "1"}},
        "payment": {"entity": {"id": "pay_FAILED", "amount": 80000, "currency": "INR"}}}}


def refund_event(status="processed", refund_id="rfnd_1", amount=80000, receipt=None, pay_id=PAY_ID):
    return {"event": f"refund.{status}", "payload": {"refund": {"entity": {
        "id": refund_id, "payment_id": pay_id, "amount": amount, "status": status, "receipt": receipt}}}}


# ─── Slot gone after payment ──────────────────────────────────────────────────

def test_slot_gone_refunds_the_payment_in_full(client, store, rzp, messages, monkeypatch):
    store.add_payment()
    seen = []
    real = rzp.payment.refund.side_effect
    rzp.payment.refund.side_effect = lambda *a, **k: seen.append(store.payment()["payment_status"]) or real(*a, **k)

    assert send(client, paid_event(), "evt_1") == "processed"

    assert seen == ["REFUND_PENDING"]  # saved before Razorpay is called
    refund, = store.refunds()
    assert (refund["status"], refund["gateway_refund_id"], refund["refund_kind"]) == ("SUCCESS", "rfnd_1", "AUTO")
    assert refund["refund_amount"] == Decimal("800")
    row = store.payment()
    assert (row["payment_status"], row["booking_status"], row["appointment_id"]) == ("REFUNDED", "FAILED", None)
    assert rzp.payment.refund.call_args.args[0] == PAY_ID and rzp.payment.refund.call_args.args[1]["amount"] == 80000

    assert [code for code, _ in messages] == [CODE, CODE]
    assert "no longer available" in messages[0][1] and "refund has been started" in messages[0][1]
    assert "has been processed" in messages[1][1]

    alert, = store.alerts()
    assert alert["conversation_code"] == CODE and alert["patient_id"] == 7
    assert booking.SLOT_UNAVAILABLE in alert["details"] and refund["refund_reference"] in alert["details"]
    assert "800" not in alert["reason"] + alert["details"]


def test_pending_refund_is_finished_by_the_webhook(client, store, rzp, messages):
    store.add_payment()
    rzp.status = "pending"
    send(client, paid_event(), "evt_1")
    assert store.payment()["payment_status"] == "REFUND_PENDING" and store.refunds()[0]["gateway_refund_id"] == "rfnd_1"
    assert len(messages) == 1

    assert send(client, refund_event(), "evt_2") == "processed"
    assert store.payment()["payment_status"] == "REFUNDED" and store.refunds()[0]["status"] == "SUCCESS"
    assert len(messages) == 2
    # The same news once more changes nothing.
    assert send(client, refund_event(), "evt_3") == "ignored"
    assert len(messages) == 2 and rzp.created == 1


def test_alert_that_cannot_be_saved_does_not_stop_the_refund(client, store):
    store.add_payment()
    store.fail_alerts = True
    send(client, paid_event(), "evt_1")
    assert store.payment()["payment_status"] == "REFUNDED"


def test_booked_payment_is_not_refunded(store, rzp, messages, book):
    pid = store.add_payment(payment_status="SUCCESS", gateway_payment_id=PAY_ID, appointment_id=5,
                            booking_status="BOOKED", booking_attempts=1)
    svc.reconcile_refunds()
    assert store.refunds() == [] and store.payment(pid)["payment_status"] == "SUCCESS"


# ─── One refund per payment ───────────────────────────────────────────────────

def test_only_one_automatic_refund_per_payment(client, store, rzp):
    pid = store.add_payment()
    send(client, paid_event(), "evt_1")
    assert booking.on_payment_confirmed(pid) == booking.OUTCOME_SKIPPED
    assert svc._run(lambda cur: svc.open_auto_refund(cur, pid, "x", "x")) is None
    assert svc.submit_refund(1) == "SUCCESS"
    svc.reconcile_refunds()
    assert len(store.refunds()) == 1 and rzp.created == 1


def test_unique_index_stops_a_second_automatic_refund(store):
    pid = store.add_payment(payment_status="SUCCESS", gateway_payment_id=PAY_ID)
    payment = {**store.payment(pid)}
    first = svc._run(lambda cur: svc._insert_refund(cur, payment, 800, "x", svc.AUTO, CODE))
    second = svc._run(lambda cur: svc._insert_refund(cur, payment, 800, "x", svc.AUTO, CODE))
    assert first and second is None and len(store.refunds()) == 1


def test_lost_answer_is_not_refunded_twice(client, store, rzp):
    """Razorpay made the refund but the answer never arrived: the retry finds it."""
    store.add_payment()
    real = rzp.payment.refund.side_effect

    def answer_lost(*args, **kwargs):
        real(*args, **kwargs)
        raise TimeoutError()
    rzp.payment.refund.side_effect = answer_lost
    send(client, paid_event(), "evt_1")
    refund = store.refunds()[0]
    assert (refund["status"], refund["attempts"], refund["last_error"]) == ("PENDING", 1, "TimeoutError")
    assert store.payment()["payment_status"] == "REFUND_PENDING"

    assert svc.reconcile_refunds()["checked"] == 0  # not due yet
    store.make_due()
    assert svc.reconcile_refunds()["results"] == {1: "SUCCESS"}
    assert rzp.payment.refund.call_count == 1 and store.payment()["payment_status"] == "REFUNDED"


def test_refund_made_by_staff_in_the_dashboard_is_adopted(client, store, rzp):
    store.add_payment()
    rzp.items.append({"id": "rfnd_STAFF", "payment_id": PAY_ID, "amount": 80000, "receipt": None, "status": "processed"})
    send(client, paid_event(), "evt_1")
    assert rzp.created == 0 and store.refunds()[0]["gateway_refund_id"] == "rfnd_STAFF"


def test_api_errors_are_retried_and_staff_alerted_once(client, store, rzp, messages):
    store.add_payment()
    working = rzp.payment.refund.side_effect
    rzp.payment.refund.side_effect = RuntimeError("quoting a secret")
    send(client, paid_event(), "evt_1")
    for _ in range(4):
        store.make_due()
        svc.reconcile_refunds()
    assert store.refunds()[0]["attempts"] == 5 and store.refunds()[0]["last_error"] == "RuntimeError"
    assert [a["reason"] for a in store.alerts()].count("Razorpay refund is delayed") == 1
    rzp.payment.refund.side_effect = working
    store.make_due()
    assert svc.reconcile_refunds()["results"] == {1: "SUCCESS"}
    assert "has been processed" in messages[-1][1]


def test_refund_failed_at_razorpay_alerts_staff_and_is_not_sent_again(client, store, rzp, messages):
    store.add_payment()
    rzp.status = "failed"
    send(client, paid_event(), "evt_1")
    assert store.refunds()[0]["status"] == "FAILED" and store.payment()["payment_status"] == "REFUND_PENDING"
    assert store.alerts()[-1]["reason"] == "Razorpay refund FAILED: refund manually"
    store.make_due()
    svc.reconcile_refunds()
    assert rzp.created == 1 and len(store.refunds()) == 1

    # Staff refund it in the dashboard: the webhook closes the row.
    assert send(client, refund_event(refund_id="rfnd_STAFF"), "evt_2") == "processed"
    assert store.payment()["payment_status"] == "REFUNDED" and "has been processed" in messages[-1][1]


def test_missing_refund_of_a_failed_booking_is_opened_by_the_job(store, rzp, messages):
    pid = store.add_payment(payment_status="SUCCESS", gateway_payment_id=PAY_ID, booking_status="FAILED")
    svc.reconcile_refunds()
    assert store.payment(pid)["payment_status"] == "REFUND_PENDING"
    store.make_due()
    svc.reconcile_refunds()
    assert store.payment(pid)["payment_status"] == "REFUNDED"


def test_nothing_is_sent_in_mock_mode(store, rzp, monkeypatch):
    monkeypatch.setattr(Config, "PAYMENT_MODE", "mock")
    store.add_payment(payment_status="SUCCESS", gateway_payment_id=PAY_ID, booking_status="FAILED")
    assert svc.reconcile_refunds() == {"checked": 0, "results": {}} and store.refunds() == []


# ─── Duplicate and out-of-order events ────────────────────────────────────────

def _snapshot(store, rzp, messages):
    return copy.deepcopy((store.payments(), store.refunds(), store.alerts(), rzp.created, messages))


@pytest.fixture
def booked(book):
    book.return_value = {"success": True, "data": {"appointment_id": 5, "booking_id": "APT5"}}
    return book


def test_same_event_twice_books_once(client, store, rzp, messages, booked, monkeypatch):
    monkeypatch.setattr(booking, "_after_booked", lambda pid, info: messages.append((CODE, "booked")))
    monkeypatch.setattr(booking, "_set_booking", lambda cur, *a, **k: None)
    store.add_payment()
    assert send(client, paid_event(), "evt_1") == "processed"
    before = _snapshot(store, rzp, messages)
    assert send(client, paid_event(), "evt_1") == "duplicate"
    assert _snapshot(store, rzp, messages) == before
    booked.assert_called_once()
    assert messages == [(CODE, "booked")] and store.refunds() == []


def test_same_event_twice_refunds_once(client, store, rzp, messages):
    store.add_payment()
    assert send(client, paid_event(), "evt_1") == "processed"
    before = _snapshot(store, rzp, messages)
    assert send(client, paid_event(), "evt_1") == "duplicate"
    assert _snapshot(store, rzp, messages) == before and rzp.created == 1


@pytest.mark.parametrize("refund_status, payment_status", [("processed", "REFUNDED"), ("pending", "REFUND_PENDING")])
@pytest.mark.parametrize("late", [
    paid_event(), failed_event(),
    {"event": "payment_link.expired", "payload": {"payment_link": {"entity": {"id": LINK_ID, "reference_id": "1"}}}},
    {"event": "payment_link.cancelled", "payload": {"payment_link": {"entity": {"id": LINK_ID, "reference_id": "1"}}}},
], ids=["paid", "failed", "expired", "cancelled"])
def test_late_event_after_a_refund_changes_nothing(client, store, rzp, messages, late, refund_status, payment_status):
    rzp.status = refund_status
    store.add_payment()
    send(client, paid_event(), "evt_1")
    assert store.payment()["payment_status"] == payment_status
    before = _snapshot(store, rzp, messages)
    assert send(client, late, "evt_late") == "ignored"
    assert _snapshot(store, rzp, messages) == before


def test_failed_event_after_a_paid_event_changes_nothing(client, store, rzp, messages, monkeypatch):
    monkeypatch.setattr(rws, "on_payment_confirmed", lambda pid: None)  # paid, booking still to come
    store.add_payment()
    send(client, paid_event(), "evt_1")
    assert store.payment()["payment_status"] == "SUCCESS"
    before = _snapshot(store, rzp, messages)
    assert send(client, failed_event(), "evt_2") == "ignored"
    assert _snapshot(store, rzp, messages) == before


def test_paid_event_after_a_failed_event_still_counts(client, store, rzp, messages):
    store.add_payment()
    assert send(client, failed_event(), "evt_1") == "processed"
    assert store.payment()["payment_status"] == "PENDING"
    assert send(client, paid_event(), "evt_2") == "processed"
    assert store.payment()["gateway_payment_id"] == PAY_ID


def test_refund_failed_event_after_processed_is_flagged_not_applied(client, store, rzp, messages):
    store.add_payment()
    send(client, paid_event(), "evt_1")
    assert send(client, refund_event("failed"), "evt_2") == "needs_review"
    assert store.payment()["payment_status"] == "REFUNDED" and store.refunds()[0]["status"] == "SUCCESS"
    assert store.alerts()[-1]["reason"] == "Check a Razorpay refund"


@pytest.mark.parametrize("event, result", [
    (refund_event(pay_id="pay_OTHER"), "ignored"), (refund_event(amount=1), "needs_review"),
    ({"event": "refund.processed", "payload": {}}, "ignored")])
def test_refund_event_that_does_not_match_is_not_applied(client, store, rzp, event, result):
    rzp.status = "pending"
    store.add_payment()
    send(client, paid_event(), "evt_1")
    assert send(client, event, "evt_2") == result
    assert store.payment()["payment_status"] == "REFUND_PENDING"


# ─── Captured payments the checkout cannot take ───────────────────────────────

@pytest.mark.parametrize("change, amount", [
    ({"payment_status": "CANCELLED"}, 80000), ({"gateway_status": "link_expired"}, 80000),
    ({"payment_status": "SUCCESS", "gateway_payment_id": "pay_FIRST", "appointment_id": 5}, 80000), ({}, 70000)])
def test_unusable_payment_is_refunded_and_the_checkout_row_is_unchanged(client, store, rzp, messages, change, amount):
    store.add_payment(**change)
    before = store.payment()
    assert send(client, paid_event(amount=amount), "evt_1") == "needs_review"
    assert store.payment() == before
    extra = store.payment(2)
    assert (extra["gateway_payment_id"], extra["payment_status"]) == (PAY_ID, "REFUNDED")
    assert extra["amount"] == Decimal(amount) / 100 and rzp.items[0]["amount"] == amount
    assert messages[0][0] == CODE and "could not be used" in messages[0][1]
    assert len(store.alerts()) == 1
    # order.paid / payment.captured of the same payment follow under other event ids.
    assert send(client, paid_event(amount=amount), "evt_2") == "ignored"
    assert rzp.created == 1 and len(store.refunds()) == 1


def test_payment_in_another_currency_is_left_to_staff(client, store, rzp):
    store.add_payment()
    assert send(client, paid_event(currency="USD"), "evt_1") == "needs_review"
    assert rzp.created == 0 and store.alerts()[0]["reason"] == "Check a Razorpay payment"


# ─── Requested refunds (cancellation, reschedule) ─────────────────────────────

@pytest.fixture
def used(store):
    return store.add_payment(payment_status="SUCCESS", gateway_payment_id=PAY_ID, appointment_id=5,
                             booking_status="BOOKED")


def test_partial_then_full_refund(store, rzp, messages, used):
    first = svc.request_refund(used, 7, 300, "reschedule")
    assert (first["status"], first["gateway_refund_id"], first["payment_status"]) == ("SUCCESS", "rfnd_1", "PARTIALLY_REFUNDED")
    second = svc.request_refund(used, 7, 500, "cancel")
    assert second["payment_status"] == "REFUNDED" and [i["amount"] for i in rzp.items] == [30000, 50000]
    assert messages == []  # the caller answers the patient


@pytest.mark.parametrize("patient, amount, code", [
    (7, 801, "REFUND_EXCEEDS_LIMIT"), (7, 0, "REFUND_EXCEEDS_LIMIT"), (8, 100, "PATIENT_MISMATCH")])
def test_refund_limits(store, rzp, used, patient, amount, code):
    with pytest.raises(svc.RefundNotPossibleError) as e:
        svc.request_refund(used, patient, amount, "x")
    assert e.value.code == code and store.refunds() == [] and rzp.created == 0


def test_pending_refund_counts_against_the_limit(store, rzp, used):
    rzp.status = "pending"
    assert svc.request_refund(used, 7, 500, "x")["status"] == "PENDING"
    assert store.payment(used)["payment_status"] == "SUCCESS"
    with pytest.raises(svc.RefundNotPossibleError):
        svc.request_refund(used, 7, 500, "x")


def test_payment_not_made_through_razorpay_is_refused(store, rzp):
    pid = store.add_payment(payment_status="SUCCESS", gateway=None)
    with pytest.raises(svc.RefundNotPossibleError) as e:
        svc.request_refund(pid, 7, 100, "x")
    assert e.value.code == "NOT_A_RAZORPAY_PAYMENT"


# ─── Channel of the message ───────────────────────────────────────────────────

@pytest.mark.parametrize("code, whatsapp, push", [(CODE, 1, 0), ("APP_919876543210_7_1", 0, 1)])
def test_patient_is_told_in_the_channel_used(monkeypatch, code, whatsapp, push):
    import agent.agent_service as agent
    from agent import state_manager
    from voice import whatsapp_client
    wa, app, log = MagicMock(return_value={"success": True}), MagicMock(return_value=True), MagicMock()
    monkeypatch.setattr(whatsapp_client, "send_button_message", wa)
    monkeypatch.setattr(booking, "_push_to_app", app)
    monkeypatch.setattr(booking, "_whatsapp_number", lambda ctx: "919876543210")
    monkeypatch.setattr(state_manager, "get_conversation_state", lambda c: {"language": "ENGLISH"})
    monkeypatch.setattr(agent, "log_message_to_db", log)
    booking.notify_patient(1, code, "text")
    assert (wa.call_count, app.call_count) == (whatsapp, push)
    if push:
        app.assert_called_once_with("7")
    assert log.call_args.args[:3] == (code, "AI_AGENT", "text")
