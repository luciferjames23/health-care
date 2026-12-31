"""
Tests for booking after a verified Razorpay payment (services/razorpay_booking_service.py),
the reconcile job and its staff endpoint.

The database is an in-memory payments table with commit/rollback and row locks that really
block across threads. Booking, bill sync, WhatsApp and conversation storage are mocks.
Opening any network connection fails the test.

Run from backend/:  python -m pytest tests/test_razorpay_booking.py -q
"""
import copy
import logging
import socket
import threading
import time
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

import agent.agent_service as agent
from agent import state_manager, tool_registry
from config.config import Config
from services import patient_360_service
from services import razorpay_booking_service as svc
from services import razorpay_webhook_service as rws
from voice import whatsapp_client

CODE = "WA_919876543210"
NUMBER = "919876543210"
DATE, TIME = "2030-01-15", "10:30"


def _context(**extra):
    ctx = {"type": "NEW_APPOINTMENT", "conversation_code": CODE, "language": "ENGLISH", "patient_id": 7,
           "dependent": None, "doctor_id": 3, "department_id": 2, "appointment_date": DATE,
           "appointment_time": TIME, "reason": "chest pain"}
    ctx.update(extra)
    return ctx


# ─── In-memory database with blocking row locks ───────────────────────────────

class FakeDB:
    def __init__(self):
        self.payments, self.appointments = {}, []
        self.locks, self.waiting = {}, 0
        self.cond = threading.Condition()
        self.open_conns = 0
        self.next_id = 17000

    def add(self, **values):
        self.next_id += 1
        pid = self.next_id
        self.payments[pid] = {
            "id": pid, "payment_reference": f"PAYREF{pid}", "patient_id": 7, "appointment_id": None,
            "amount": Decimal("800.00"), "currency": "INR", "payment_status": "SUCCESS", "payment_method": "UPI",
            "gateway": "razorpay", "gateway_payment_id": f"pay_T{pid}", "checkout_context": _context(),
            "booking_status": None, "booking_attempts": None, "booking_error": None, "patient_code": "PAT0007",
            **values,
        }
        return pid

    def connect(self):
        with self.cond:
            self.open_conns += 1
        return FakeConn(self)


class FakeConn:
    def __init__(self, db):
        self.db, self.pending, self.closed = db, {}, False

    def cursor(self, *args, **kwargs):
        return FakeCursor(self, as_dict=bool(kwargs.get("cursor_factory")))

    def view(self, pid):
        row = self.db.payments.get(pid)
        return {**row, **self.pending.get(pid, {})} if row else None

    def _end(self, apply):
        with self.db.cond:
            if apply:
                for pid, changes in self.pending.items():
                    self.db.payments[pid].update(changes)
            self.pending = {}
            self.db.locks = {k: v for k, v in self.db.locks.items() if v is not self}
            self.db.cond.notify_all()

    def commit(self):
        self._end(True)

    def rollback(self):
        self._end(False)

    def close(self):
        if not self.closed:
            self.rollback()
            self.closed = True
            with self.db.cond:
                self.db.open_conns -= 1


class FakeCursor:
    def __init__(self, conn, as_dict):
        self.conn, self.db, self.as_dict = conn, conn.db, as_dict
        self.rows, self.rowcount = [], 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def _lock(self, pid):
        with self.db.cond:
            while self.db.locks.get(pid, self.conn) is not self.conn:
                self.db.waiting += 1
                self.db.cond.wait(5)
                self.db.waiting -= 1
            self.db.locks[pid] = self.conn

    def execute(self, sql, params=()):
        sql, params = " ".join(sql.split()), list(params or ())
        self.rows, self.rowcount = [], 0
        if sql.startswith("SELECT id, payment_reference") and "FOR UPDATE" in sql:
            pid = params[0]
            self._lock(pid)
            row = self.conn.view(pid)
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("UPDATE payments SET booking_status = %s"):
            status, attempts, error, appt_id, pid = params
            self._change(pid, {"booking_status": status, "booking_attempts": attempts, "booking_error": error,
                               **({"appointment_id": appt_id} if appt_id else {})})
        elif sql.startswith("UPDATE payments SET booking_attempts = COALESCE"):
            limit, error, pid = params
            self._lock(pid)
            row = self.conn.view(pid)
            if row and row["appointment_id"] is None and row["booking_status"] in (None, "RETRY"):
                attempts = (row["booking_attempts"] or 0) + 1
                status = "FAILED" if attempts >= limit else "RETRY"
                self._change(pid, {"booking_attempts": attempts, "booking_status": status, "booking_error": error})
                self.rows = [{"booking_status": status, "booking_attempts": attempts}]
        elif sql.startswith("SELECT a.id, a.booking_id FROM appointments a"):
            patient_id, doctor_id, date, tm, pid = params
            paid = {r["appointment_id"] for r in self.db.payments.values()
                    if r["payment_status"] == "SUCCESS" and r["id"] != pid}
            self.rows = [{"id": a["id"], "booking_id": a["booking_id"]} for a in reversed(self.db.appointments)
                         if (a["patient_id"], a["doctor_id"], a["date"], a["time"]) == (patient_id, doctor_id, date, tm)
                         and a["status"] not in ("CANCELLED", "RESCHEDULED") and a["id"] not in paid][:1]
        elif sql.startswith("SELECT whatsapp_number FROM conversations"):
            self.rows = [(NUMBER,)]
        elif sql.startswith("SELECT id FROM payments WHERE gateway = %s"):
            gateway, limit_attempts, ctx_type, limit = params
            ids = [r["id"] for r in sorted(self.db.payments.values(), key=lambda r: r["id"])
                   if r["gateway"] == gateway and r["payment_status"] == "SUCCESS" and r["appointment_id"] is None
                   and r["booking_status"] in (None, "RETRY") and (r["booking_attempts"] or 0) < limit_attempts
                   and (r["checkout_context"] or {}).get("type") == ctx_type]
            self.rows = [(i,) for i in ids[:limit]]
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def _change(self, pid, changes):
        assert self.db.locks.get(pid) is self.conn, "payment row updated without its lock"
        self.conn.pending.setdefault(pid, {}).update(changes)
        self.rowcount = 1


# ─── Fixtures ─────────────────────────────────────────────────────────────────

class Env:
    def __init__(self):
        self.db = FakeDB()
        self.next_appt = 500
        self.book = MagicMock(side_effect=self._book)
        self.ensure = MagicMock(return_value={"success": True, "bill_id": 9, "bill_number": "B9"})
        self.send = MagicMock(return_value={"success": True, "status": "ACCEPTED"})
        self.log_message = MagicMock()
        self.child = MagicMock(return_value=88)
        self.state = {"language": "ENGLISH", "payment_id": None, "conversation_state": "AWAITING_PAYMENT",
                      "payment_status": "PENDING", "entities": {"booking_id": None}}
        self.open_refund = MagicMock(return_value=31)
        self.submit_refund = MagicMock(return_value="SUCCESS")
        self.book_result = None  # override: dict returned instead of booking

    def _book(self, **kwargs):
        if self.book_result is not None:
            return dict(self.book_result)
        self.next_appt += 1
        appt = {"id": self.next_appt, "booking_id": f"APT{self.next_appt}", "patient_id": kwargs["patient_id"],
                "doctor_id": kwargs["doctor_id"], "date": kwargs["date_str"], "time": kwargs["time_str"],
                "status": "CONFIRMED"}
        self.db.appointments.append(appt)
        return {"success": True, "data": {"appointment_id": appt["id"], "booking_id": appt["booking_id"],
                                          "status": "CONFIRMED"}}

    def saved_state(self):
        return self.log_message.call_args.args[5] if self.log_message.called else None


@pytest.fixture
def env(monkeypatch):
    e = Env()

    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", no_network)

    monkeypatch.setattr(svc.db_config, "get_db_connection", e.db.connect)
    monkeypatch.setattr(tool_registry, "tool_book_appointment", e.book)
    monkeypatch.setattr(patient_360_service, "ensure_appointment_bill_and_payment", e.ensure)
    monkeypatch.setattr(whatsapp_client, "send_button_message", e.send)
    monkeypatch.setattr(state_manager, "get_conversation_state", lambda code: copy.deepcopy(e.state))
    monkeypatch.setattr(agent, "log_message_to_db", e.log_message)
    monkeypatch.setattr(agent, "resolve_or_create_child_patient", e.child)
    monkeypatch.setattr(agent, "resolve_doctor_details", lambda doc_id: {"name": "Dr. Rao", "department_id": 2})
    monkeypatch.setattr(agent, "fetch_appointment_details_by_booking_id", lambda b: {
        "booking_id": b, "appointment_date": DATE, "appointment_time": "10:30:00", "status": "CONFIRMED",
        "patient_reason": "chest pain", "patient_name": "Asha K", "doctor_name": "Dr. Rao",
        "department_name": "Cardiology"})
    monkeypatch.setattr(Config, "PAYMENT_MODE", "razorpay")
    # Refunds have their own tests (test_razorpay_refund.py); here only that they are started.
    monkeypatch.setattr(svc.razorpay_refund_service, "open_auto_refund", e.open_refund)
    monkeypatch.setattr(svc.razorpay_refund_service, "submit_refund", e.submit_refund)
    yield e
    assert e.db.locks == {} and e.db.open_conns == 0  # every transaction ended


def _paid(env, **values):
    pid = env.db.add(**values)
    env.state["payment_id"] = pid
    return pid


# ─── Booking after a paid event ───────────────────────────────────────────────

def test_paid_payment_is_booked_once_and_linked(env):
    pid = _paid(env)
    seen = {}
    env.ensure.side_effect = lambda **kw: seen.update(row=dict(env.db.payments[pid]), locks=dict(env.db.locks)) or \
        {"success": True}

    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_BOOKED

    env.book.assert_called_once()
    kwargs = env.book.call_args.kwargs
    assert (kwargs["patient_id"], kwargs["doctor_id"], kwargs["department_id"]) == (7, 3, 2)
    assert (kwargs["date_str"], kwargs["time_str"], kwargs["reason"]) == (DATE, TIME, "chest pain")
    assert kwargs["payment_id"] == pid and kwargs["sync_billing"] is False and kwargs["conversation_code"] == CODE

    row = env.db.payments[pid]
    assert row["appointment_id"] == 501 and row["booking_status"] == "BOOKED"
    assert row["booking_attempts"] == 1 and row["booking_error"] is None
    assert row["payment_status"] == "SUCCESS" and row["amount"] == Decimal("800.00")

    # Bill sync after the commit, outside the lock, with the amount actually paid.
    env.ensure.assert_called_once_with(appointment_id=501, payment_id=pid, amount=800.0,
                                       transaction_reference=f"pay_T{pid}", payment_method="UPI")
    assert seen["row"]["appointment_id"] == 501 and seen["locks"] == {}


def test_confirmation_message_and_conversation_state(env):
    pid = _paid(env)
    svc.on_payment_confirmed(pid)

    env.send.assert_called_once()
    number, text, buttons = env.send.call_args.args
    assert number == NUMBER
    for part in ("Appointment Confirmed", "Dr. Rao", DATE, "10:30 AM", "APT501", "Amount paid: ₹800", f"PAYREF{pid}"):
        assert part in text
    assert [b["id"] for b in buttons] == ["btn_my_appts", "btn_my_reports", "btn_hosp_info"]

    state = env.saved_state()
    assert env.log_message.call_args.args[:3] == (CODE, "AI_AGENT", text)
    assert state["conversation_state"] == "BOOKING_COMPLETED" and state["payment_status"] == "SUCCESS"
    assert state["booking_id"] == "APT501" and state["entities"]["booking_id"] == "APT501"


def test_conversation_on_another_payment_is_not_changed(env):
    pid = _paid(env)
    env.state["payment_id"] = pid + 99
    svc.on_payment_confirmed(pid)
    state = env.saved_state()
    assert state["conversation_state"] == "AWAITING_PAYMENT" and state["payment_id"] == pid + 99
    env.send.assert_called_once()  # the patient is still told


def test_second_call_does_not_double_book(env):
    pid = _paid(env)
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_BOOKED
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_ALREADY_BOOKED
    env.book.assert_called_once()
    env.ensure.assert_called_once()
    env.send.assert_called_once()
    assert len(env.db.appointments) == 1


def test_concurrent_calls_do_not_double_book(env):
    pid = _paid(env)
    inside, release = threading.Event(), threading.Event()
    real_book = env.book.side_effect

    def slow_book(**kwargs):
        inside.set()
        assert release.wait(5)
        return real_book(**kwargs)
    env.book.side_effect = slow_book

    results = []
    run = lambda: results.append(svc.on_payment_confirmed(pid))
    first = threading.Thread(target=run)
    first.start()
    assert inside.wait(5)
    second = threading.Thread(target=run)
    second.start()
    deadline = time.time() + 5
    while env.db.waiting == 0 and time.time() < deadline:  # second call is blocked on the row lock
        time.sleep(0.01)
    assert env.db.waiting == 1
    release.set()
    first.join(5)
    second.join(5)

    assert sorted(results) == [svc.OUTCOME_ALREADY_BOOKED, svc.OUTCOME_BOOKED]
    env.book.assert_called_once()
    env.send.assert_called_once()
    assert len(env.db.appointments) == 1 and env.db.payments[pid]["appointment_id"] == 501


@pytest.mark.parametrize("values", [
    {"payment_status": "PENDING"},
    {"payment_status": "FAILED"},
    {"gateway": None},
    {"checkout_context": {"type": "BILL_PAYMENT"}},
    {"checkout_context": None},
    {"appointment_id": 42},
    {"booking_status": "FAILED"},
])
def test_nothing_booked_for_rows_that_are_not_due(env, values):
    pid = _paid(env, **values)
    before = copy.deepcopy(env.db.payments[pid])
    assert svc.on_payment_confirmed(pid) in (svc.OUTCOME_SKIPPED, svc.OUTCOME_ALREADY_BOOKED)
    assert env.db.payments[pid] == before
    env.book.assert_not_called()
    env.send.assert_not_called()


def test_unknown_payment(env):
    assert svc.on_payment_confirmed(999) == svc.OUTCOME_NOT_FOUND
    env.book.assert_not_called()


def test_dependent_is_booked_for_the_dependent(env):
    pid = _paid(env, checkout_context=_context(dependent={"patient_id": 55, "name": "Ravi"}))
    svc.on_payment_confirmed(pid)
    assert env.book.call_args.kwargs["patient_id"] == 55
    env.child.assert_not_called()


def test_new_dependent_is_created_then_booked(env):
    ctx = _context(dependent={"patient_id": None, "name": "Ravi K", "date_of_birth": "2018-02-01",
                              "gender": "Male", "email": None, "relationship": "CHILD"})
    pid = _paid(env, checkout_context=ctx)
    svc.on_payment_confirmed(pid)
    env.child.assert_called_once_with(parent_patient_id=7, child_name="Ravi K", dob_str="2018-02-01",
                                      gender="Male", email=None, relationship="CHILD")
    assert env.book.call_args.kwargs["patient_id"] == 88


# ─── Slot gone / booking errors ───────────────────────────────────────────────

SLOT_GONE = {"success": False, "error_code": "APPOINTMENT_SLOT_UNAVAILABLE",
             "error": "The selected appointment slot is no longer available."}


def test_slot_gone_records_failure_and_tells_the_patient(env, caplog):
    pid = _paid(env)
    env.book_result = SLOT_GONE
    with caplog.at_level(logging.ERROR, logger=svc.__name__):
        assert svc.on_payment_confirmed(pid) == svc.OUTCOME_FAILED

    row = env.db.payments[pid]
    assert row["booking_status"] == "FAILED" and row["booking_attempts"] == 1
    assert row["booking_error"] == "APPOINTMENT_SLOT_UNAVAILABLE" and row["appointment_id"] is None
    assert row["amount"] == Decimal("800.00")
    assert env.open_refund.call_args.args[1] == pid
    env.submit_refund.assert_called_once_with(31)
    env.ensure.assert_not_called()

    number, text, buttons = env.send.call_args.args
    assert number == NUMBER
    for part in ("₹800", "no longer available", "refund", "Dr. Rao", DATE, "10:30 AM", f"PAYREF{pid}"):
        assert part in text
    assert "Appointment Confirmed" not in text

    staff = [r.getMessage() for r in caplog.records if "RAZORPAY_BOOKING_FAILED" in r.getMessage()]
    assert staff == [f"RAZORPAY_BOOKING_FAILED payment={pid} reason=APPOINTMENT_SLOT_UNAVAILABLE attempts=1: "
                     "payment received but the appointment was NOT booked. Automatic refund 31 started."]
    assert NUMBER not in staff[0] and "Asha" not in staff[0]

    state = env.saved_state()
    assert state["conversation_state"] != "AWAITING_PAYMENT" and "booking_id" not in state

    # Never retried and never messaged twice.
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_SKIPPED
    env.book.assert_called_once()
    env.send.assert_called_once()
    assert svc.reconcile_paid_unbooked_payments()["checked"] == 0


def test_refund_that_cannot_be_automatic_is_left_to_staff(env):
    pid = _paid(env)
    env.book_result = SLOT_GONE
    env.open_refund.return_value = None
    svc.on_payment_confirmed(pid)
    assert "The hospital will contact you to arrange a refund." in env.send.call_args.args[1]
    env.submit_refund.assert_not_called()


def test_refund_that_cannot_be_saved_leaves_the_booking_open_for_retry(env):
    """FAILED and its refund are saved together: never one without the other."""
    pid = _paid(env)
    env.book_result = SLOT_GONE
    env.open_refund.side_effect = RuntimeError("db")
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_ERROR
    assert env.db.payments[pid]["booking_status"] == "RETRY"
    env.send.assert_not_called()


def test_slot_taken_by_this_patients_own_unpaid_appointment_is_linked(env):
    pid = _paid(env)
    env.db.appointments.append({"id": 400, "booking_id": "APT400", "patient_id": 7, "doctor_id": 3,
                                "date": DATE, "time": TIME, "status": "CONFIRMED"})
    env.book_result = SLOT_GONE
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_BOOKED
    assert env.db.payments[pid]["appointment_id"] == 400 and env.db.payments[pid]["booking_status"] == "BOOKED"
    assert "Appointment Confirmed" in env.send.call_args.args[1]


def test_slot_taken_by_an_appointment_another_payment_paid_for_is_not_linked(env):
    env.db.add(appointment_id=400, checkout_context=None)
    pid = _paid(env)
    env.db.appointments.append({"id": 400, "booking_id": "APT400", "patient_id": 7, "doctor_id": 3,
                                "date": DATE, "time": TIME, "status": "CONFIRMED"})
    env.book_result = SLOT_GONE
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_FAILED
    assert env.db.payments[pid]["appointment_id"] is None


@pytest.mark.parametrize("code", ["DOCTOR_NOT_AVAILABLE", "INVALID_APPOINTMENT_SLOT", "PAST_APPOINTMENT_TIME"])
def test_business_errors_fail_at_once(env, code):
    pid = _paid(env)
    env.book_result = {"success": False, "error_code": code, "error": "x"}
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_FAILED
    assert env.db.payments[pid]["booking_status"] == "FAILED"
    assert "refund" in env.send.call_args.args[1]


def test_missing_booking_details_fail_without_booking(env):
    pid = _paid(env, checkout_context=_context(appointment_time=""))
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_FAILED
    assert env.db.payments[pid]["booking_error"] == "MISSING_BOOKING_DETAILS"
    env.book.assert_not_called()
    env.send.assert_called_once()


def test_temporary_error_is_retried_then_fails_at_the_limit(env, monkeypatch):
    monkeypatch.setattr(svc, "MAX_BOOKING_ATTEMPTS", 3)
    pid = _paid(env)
    env.book_result = {"success": False, "error_code": "UNKNOWN_ERROR", "error": "connection reset"}

    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_RETRY
    row = env.db.payments[pid]
    assert (row["booking_status"], row["booking_attempts"], row["booking_error"]) == ("RETRY", 1, "UNKNOWN_ERROR")
    env.send.assert_not_called()  # the patient is not told about a retry

    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_RETRY
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_FAILED
    assert env.db.payments[pid]["booking_status"] == "FAILED" and env.db.payments[pid]["booking_attempts"] == 3
    env.send.assert_called_once()
    assert "refund" in env.send.call_args.args[1]


def test_exception_during_booking_counts_an_attempt(env, monkeypatch, caplog):
    monkeypatch.setattr(svc, "MAX_BOOKING_ATTEMPTS", 2)
    pid = _paid(env)
    env.book.side_effect = KeyError("appointment_id")
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_ERROR
    assert env.db.payments[pid]["booking_status"] == "RETRY" and env.db.payments[pid]["booking_attempts"] == 1
    with caplog.at_level(logging.ERROR, logger=svc.__name__):
        assert svc.on_payment_confirmed(pid) == svc.OUTCOME_ERROR
    assert env.db.payments[pid]["booking_status"] == "FAILED"
    assert any("RAZORPAY_BOOKING_FAILED" in r.getMessage() for r in caplog.records)
    env.open_refund.assert_called_once()
    env.submit_refund.assert_called_once_with(31)
    env.send.assert_called_once()  # the patient is told here too
    assert svc.reconcile_paid_unbooked_payments()["checked"] == 0


# ─── Failures after the booking never undo it ─────────────────────────────────

@pytest.mark.parametrize("failure", [
    {"return_value": {"success": False, "status": "FAILED", "error": "meta down"}},
    {"side_effect": RuntimeError("timeout")},
])
def test_whatsapp_failure_keeps_the_booking(env, failure):
    pid = _paid(env)
    env.send.configure_mock(**failure)
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_BOOKED
    assert env.db.payments[pid]["appointment_id"] == 501 and env.db.payments[pid]["booking_status"] == "BOOKED"
    assert env.saved_state()["conversation_state"] == "BOOKING_COMPLETED"  # Check status will show it
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_ALREADY_BOOKED
    env.book.assert_called_once()


def test_bill_sync_and_state_failures_keep_the_booking(env, monkeypatch):
    pid = _paid(env)
    env.ensure.side_effect = RuntimeError("db")
    env.log_message.side_effect = RuntimeError("db")
    assert svc.on_payment_confirmed(pid) == svc.OUTCOME_BOOKED
    assert env.db.payments[pid]["appointment_id"] == 501
    env.send.assert_called_once()


# ─── Reconcile ────────────────────────────────────────────────────────────────

def test_reconcile_books_paid_unbooked_payments_only(env, monkeypatch):
    monkeypatch.setattr(svc, "MAX_BOOKING_ATTEMPTS", 3)
    due = _paid(env)
    retry = env.db.add(booking_status="RETRY", booking_attempts=2)
    skipped = [
        env.db.add(appointment_id=42, booking_status="BOOKED"),
        env.db.add(booking_status="FAILED", booking_attempts=1),
        env.db.add(booking_status="RETRY", booking_attempts=3),
        env.db.add(payment_status="PENDING"),
        env.db.add(gateway=None),
        env.db.add(checkout_context={"type": "BILL_PAYMENT"}),
    ]
    before = {pid: copy.deepcopy(env.db.payments[pid]) for pid in skipped}

    result = svc.reconcile_paid_unbooked_payments()

    assert result == {"checked": 2, "results": {due: svc.OUTCOME_BOOKED, retry: svc.OUTCOME_BOOKED}}
    assert env.db.payments[due]["appointment_id"] and env.db.payments[retry]["appointment_id"]
    assert env.db.payments[retry]["booking_attempts"] == 3
    assert {pid: env.db.payments[pid] for pid in skipped} == before
    assert env.book.call_count == 2
    assert svc.reconcile_paid_unbooked_payments() == {"checked": 0, "results": {}}


def test_reconcile_respects_the_attempt_limit(env, monkeypatch):
    monkeypatch.setattr(svc, "MAX_BOOKING_ATTEMPTS", 2)
    pid = _paid(env)
    env.book_result = {"success": False, "error_code": "UNKNOWN_ERROR", "error": "x"}
    assert svc.reconcile_paid_unbooked_payments()["results"] == {pid: svc.OUTCOME_RETRY}
    assert svc.reconcile_paid_unbooked_payments()["results"] == {pid: svc.OUTCOME_FAILED}
    assert svc.reconcile_paid_unbooked_payments() == {"checked": 0, "results": {}}
    assert env.book.call_count == 2


def test_reconcile_continues_after_one_payment_raises(env, monkeypatch):
    a, b = _paid(env), env.db.add()
    real = svc.on_payment_confirmed
    monkeypatch.setattr(svc, "on_payment_confirmed",
                        lambda pid: (_ for _ in ()).throw(RuntimeError("x")) if pid == a else real(pid))
    assert svc.reconcile_paid_unbooked_payments()["results"] == {a: svc.OUTCOME_ERROR, b: svc.OUTCOME_BOOKED}


# ─── Webhook hook, scheduler and staff endpoint ───────────────────────────────

def test_webhook_hook_books_in_the_background(monkeypatch):
    done = threading.Event()
    calls = []
    monkeypatch.setattr(svc, "on_payment_confirmed", lambda pid: calls.append(pid) or done.set())
    rws.on_payment_confirmed(17570)
    assert done.wait(5) and calls == [17570]


def test_webhook_hook_failure_is_logged_not_raised(monkeypatch, caplog):
    done = threading.Event()

    def boom(pid):
        done.set()
        raise RuntimeError("db down")
    monkeypatch.setattr(svc, "on_payment_confirmed", boom)
    with caplog.at_level(logging.ERROR, logger=rws.__name__):
        rws._book_paid_payment(5)
    assert done.is_set() and any("reconcile job will retry" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("mode, flag, started", [
    ("razorpay", None, True), ("razorpay", "false", False), ("mock", None, False)])
def test_scheduler_starts_only_in_razorpay_mode(monkeypatch, mode, flag, started):
    from services import razorpay_reconcile_scheduler as sched
    monkeypatch.setattr(Config, "PAYMENT_MODE", mode)
    if flag is None:
        monkeypatch.delenv("RAZORPAY_RECONCILE_ENABLED", raising=False)
    else:
        monkeypatch.setenv("RAZORPAY_RECONCILE_ENABLED", flag)
    threads = []
    monkeypatch.setattr(sched.threading, "Thread", lambda **kw: threads.append(kw) or MagicMock())
    assert sched.start_razorpay_reconcile_scheduler() is started
    assert len(threads) == (1 if started else 0)


def test_scheduler_runs_refunds_even_if_the_booking_part_fails(monkeypatch):
    from services import razorpay_reconcile_scheduler as sched
    refunds = MagicMock()
    monkeypatch.setattr(svc, "reconcile_paid_unbooked_payments", MagicMock(side_effect=RuntimeError("db")))
    monkeypatch.setattr(svc.razorpay_refund_service, "reconcile_refunds", refunds)
    sched._run_cycle()
    refunds.assert_called_once_with()


def test_scheduler_interval_is_60_seconds():
    from services import razorpay_reconcile_scheduler as sched
    assert sched.RECONCILE_INTERVAL == 60


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.auth_helper import get_current_user
    from routers import payment_gateway
    app = FastAPI()
    app.include_router(payment_gateway.router)
    user = {"role": "ADMIN"}
    app.dependency_overrides[get_current_user] = lambda: user
    reconcile = MagicMock(return_value={"checked": 1, "results": {"5": "booked"}})
    monkeypatch.setattr(svc, "reconcile_paid_unbooked_payments", reconcile)
    monkeypatch.setattr(Config, "PAYMENT_MODE", "razorpay")
    return TestClient(app), user, reconcile


def test_staff_endpoint_runs_reconcile(api):
    client, user, reconcile = api
    res = client.post("/api/payments/razorpay/reconcile-bookings")
    assert res.status_code == 200 and res.json() == {"checked": 1, "results": {"5": "booked"}}
    reconcile.assert_called_once_with()


def test_staff_endpoint_refuses_patients(api):
    client, user, reconcile = api
    user["role"] = "PATIENT"
    assert client.post("/api/payments/razorpay/reconcile-bookings").status_code == 403
    reconcile.assert_not_called()


def test_staff_endpoint_refused_in_mock_mode(api, monkeypatch):
    client, user, reconcile = api
    monkeypatch.setattr(Config, "PAYMENT_MODE", "mock")
    assert client.post("/api/payments/razorpay/reconcile-bookings").status_code == 409
    reconcile.assert_not_called()


# ─── Mock mode unchanged ──────────────────────────────────────────────────────

def test_booking_tool_keeps_bill_sync_on_by_default(monkeypatch):
    calls = []
    monkeypatch.setattr(tool_registry.appointment_service, "book_appointment",
                        lambda **kw: calls.append(kw) or {"booking_id": "APT1"})
    monkeypatch.setattr(tool_registry, "log_agent_action", lambda *a, **k: None)
    tool_registry.tool_book_appointment(CODE, 7, 3, 2, DATE, TIME, "x", payment_id=5)
    assert calls[0]["sync_billing"] is True and calls[0]["payment_id"] == 5
