"""
Tests for the Razorpay branch of the WhatsApp bot (agent_service.process_agent_message).

The Razorpay client is a MagicMock and the database is an in-memory payments table that
interprets the INSERT/UPDATE statements the code sends, with commit/rollback and row locks.
Opening any network connection fails the test.

Run from backend/:  python -m pytest tests/test_agent_razorpay_payment.py -q
"""
import copy
import re
import socket
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import requests

import agent.agent_service as agent
from config.config import Config
from services import payment_gateway_service as pgs

CODE = "WA_919876543210"
DATE, TIME = "2030-01-15", "10:30"
WORDING = "Your slot is not confirmed until payment is received. We'll message you here once it is."
RETRY_TEXT = "We couldn't create a payment link right now. Your slot is not booked yet."
DESK_TEXT = "Online payment for this is coming soon. Please pay at the hospital desk."


# ─── In-memory payments table ─────────────────────────────────────────────────

def _split_top_level(text):
    parts, depth, current = [], 0, ""
    for ch in text:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    return parts + [current.strip()]


def _value(expr, params):
    if expr.startswith("("):  # sub-select
        for _ in range(expr.count("%s")):
            params.pop(0)
        return None
    if expr.startswith("%s"):
        value = params.pop(0)
        if expr.endswith("::jsonb"):
            import json
            return json.loads(value)
        return value
    if expr.startswith("'"):
        return expr.strip("'")
    return {"NULL": None}.get(expr, "now")


class FakeDB:
    def __init__(self):
        self.payments, self.locks, self.writes, self.next_id = {}, {}, [], 1
        self.open_conns = 0

    def add(self, **values):
        pid = self.next_id
        self.next_id += 1
        self.payments[pid] = {
            "id": pid, "payment_reference": f"PAYREF{pid}", "patient_id": 7, "appointment_id": None,
            "bill_id": None, "amount": Decimal("800.00"), "currency": "INR", "payment_method": "UPI",
            "payment_status": "PENDING", "gateway": None, "gateway_order_id": None, "gateway_payment_id": None,
            "gateway_status": None, "gateway_link_id": None, "gateway_link_url": None,
            "gateway_link_expires_at": None, "checkout_context": None, "booking_id": None, "patient_code": "PAT0007",
            **values,
        }
        return pid

    def connect(self):
        self.open_conns += 1
        return FakeConn(self)


class FakeConn:
    def __init__(self, db):
        self.db, self.pending, self.closed = db, [], False

    def cursor(self, *args, **kwargs):
        return FakeCursor(self, as_dict=bool(kwargs.get("cursor_factory")))

    def _unlock(self):
        self.db.locks = {k: v for k, v in self.db.locks.items() if v is not self}

    def commit(self):
        for apply in self.pending:
            apply()
        self.pending = []
        self._unlock()

    def rollback(self):
        self.pending = []
        self._unlock()

    def close(self):
        if not self.closed:
            self.rollback()
            self.closed = True
            self.db.open_conns -= 1


class FakeCursor:
    def __init__(self, conn, as_dict):
        self.conn, self.db, self.as_dict = conn, conn.db, as_dict
        self.row, self.rowcount = None, 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def fetchone(self):
        return self.row

    def fetchall(self):
        return []

    def execute(self, sql, params=()):
        sql, params = " ".join(sql.split()), list(params or ())
        self.row, self.rowcount = None, 0
        if sql.startswith("INSERT INTO payments"):
            self._insert(sql, params)
        elif sql.startswith("UPDATE payments"):
            self._update(sql, params)
        elif "FROM payments p LEFT JOIN appointments" in sql:
            pid = params[0]
            if "FOR UPDATE" in sql:
                assert self.db.locks.get(pid, self.conn) is self.conn, "row is still locked"
                self.db.locks[pid] = self.conn
            row = self.db.payments.get(pid)
            self.row = copy.deepcopy(row) if row else None
        elif sql.startswith("SELECT id FROM appointments WHERE booking_id"):
            self.row = (55,)

    def _insert(self, sql, params):
        columns, values = re.match(r"INSERT INTO payments \((.*?)\) VALUES \((.*)\) RETURNING id", sql).groups()
        row = dict(zip(_split_top_level(columns), [_value(v, params) for v in _split_top_level(values)]))
        assert not params
        pid = self.db.next_id
        self.db.next_id += 1

        def apply():
            saved = self.db.next_id
            self.db.next_id = pid
            self.db.add(**row)
            self.db.next_id = saved
            self.db.writes.append(("INSERT", pid, row))
        self.conn.pending.append(apply)
        self.row, self.rowcount = ({"id": pid} if self.as_dict else (pid,)), 1

    def _update(self, sql, params):
        sets, where = re.match(r"UPDATE payments SET (.*?) WHERE (.*)", sql).groups()
        changes = {}
        for item in _split_top_level(sets):
            column, expr = item.split(" = ", 1)
            changes[column] = _value(expr, params)
        pid = params.pop(0)
        assert where.startswith("id = %s") and not params
        row = self.db.payments.get(pid)
        if not row:
            return
        if "payment_status = 'PENDING'" in where and row["payment_status"] != "PENDING":
            return
        if "gateway_link_id IS NULL" in where and row["gateway_link_id"] is not None:
            return
        if "IS DISTINCT FROM 'link_cancelled'" in where and row["gateway_status"] == "link_cancelled":
            return

        def apply():
            row.update(changes)
            self.db.writes.append(("UPDATE", pid, changes))
        self.conn.pending.append(apply)
        self.rowcount = 1


# ─── Fixtures ─────────────────────────────────────────────────────────────────

def _agent_state(**extra):
    state = {
        "language": "ENGLISH", "intent": "BOOK_APPOINTMENT", "conversation_state": "MOCK_PAYMENT_PROMPT",
        "patient_id": 7, "selected_patient_id": 7, "patient_identification_stage": "COMPLETED",
        "registration_stage": "COMPLETED", "payment_context": "APPOINTMENT_PAYMENT", "payment_method": "UPI",
        "selected_doctor_id": 3, "payment_amount": 800, "interactive_buttons": [],
        "entities": {"patient_id": 7, "doctor_id": 3, "department_id": 2, "appointment_date": DATE,
                     "appointment_time": TIME, "reason": "chest pain", "booking_id": None},
    }
    state.update(extra)
    return state


class Env:
    """Drives process_agent_message and exposes the fakes."""

    def __init__(self):
        self.db, self.rzp, self.state = FakeDB(), MagicMock(), None
        self.book, self.ensure, self.log_action, self.pay_bill, self.reschedule = (MagicMock() for _ in range(5))
        self.slots = ["10:00", TIME, "11:00"]
        self.links = 0

    def start(self, **state):
        pid = state.pop("payment_id", None) or self.db.add()
        self.state = _agent_state(payment_id=pid, payment_reference=f"PAYREF{pid}", **state)
        return pid

    def press(self, btn_id):
        return agent.process_agent_message(CODE, None, btn_id, interactive_id=btn_id)

    def type(self, text):
        return agent.process_agent_message(CODE, None, text)

    def make_link(self, data):
        self.links += 1
        return {"id": f"plink_T{self.links}", "short_url": f"https://rzp.io/rzp/T{self.links}", "status": "created",
                "amount": data["amount"], "reference_id": data["reference_id"], "expire_by": data["expire_by"]}

    def assert_nothing_confirmed(self):
        self.book.assert_not_called()
        self.ensure.assert_not_called()
        self.pay_bill.assert_not_called()
        self.reschedule.assert_not_called()
        assert not [c for c in self.log_action.call_args_list if "PAYMENT_SUCCESS" in c.args]
        assert not [w for w in self.db.writes if w[2].get("payment_status") == "SUCCESS"]


@pytest.fixture
def env(monkeypatch):
    e = Env()

    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", no_network)

    monkeypatch.setattr(agent.db_config, "get_db_connection", e.db.connect)
    monkeypatch.setattr(agent.state_manager, "get_conversation_state", lambda code: copy.deepcopy(e.state))
    monkeypatch.setattr(agent.state_manager, "save_conversation_state",
                        lambda code, state: setattr(e, "state", copy.deepcopy(state)))
    monkeypatch.setattr(agent, "log_message_to_db", MagicMock())
    monkeypatch.setattr(agent, "log_agent_action", e.log_action)
    monkeypatch.setattr(agent, "route_registration_entry", lambda *a, **k: None)
    monkeypatch.setattr(agent.patient_id_service, "get_all_patients_by_phone",
                        lambda phone: [{"id": 7, "patient_code": "PAT0007", "first_name": "Asha", "full_name": "Asha K"}])
    monkeypatch.setattr(agent, "resolve_doctor_details", lambda doc_id: {
        "name": "Dr. Rao", "department": "Cardiology", "consultation_fee": 800.0, "department_id": 2})
    monkeypatch.setattr(agent.tool_registry, "tool_get_available_slots",
                        lambda code, doc_id, date: {"success": True, "slots": list(e.slots)})
    e.book.return_value = {"success": True, "data": {"booking_id": "APT100"}}
    e.ensure.return_value = {"success": True, "payment_id": 1, "bill_id": 9, "bill_number": "B9"}
    monkeypatch.setattr(agent.tool_registry, "tool_book_appointment", e.book)
    monkeypatch.setattr(agent.tool_registry, "tool_reschedule_appointment", e.reschedule)
    monkeypatch.setattr(agent.patient_360_service, "ensure_appointment_bill_and_payment", e.ensure)
    monkeypatch.setattr(agent.patient_360_service, "pay_patient_outstanding_balance", e.pay_bill)

    e.rzp.payment_link.create.side_effect = lambda data: e.make_link(data)
    monkeypatch.setattr(pgs, "get_razorpay_client", lambda: e.rzp)
    monkeypatch.setattr(Config, "PAYMENT_MODE", "razorpay")
    monkeypatch.setattr(Config, "RAZORPAY_KEY_ID", "rzp_test_dummykey")
    monkeypatch.setattr(Config, "RAZORPAY_KEY_SECRET", "dummysecret")
    yield e
    assert e.db.locks == {} and e.db.open_conns == 0  # every transaction ended


def _ids(buttons):
    return [b["id"] for b in buttons]


# ─── Pay: new appointment ─────────────────────────────────────────────────────

def test_pay_sends_link_and_confirms_nothing(env):
    pid = env.start()
    res = env.press("btn_pay_exec")

    link = res["payment_link"]
    assert link["url"] == "https://rzp.io/rzp/T1"
    assert link["display_text"] == "Pay Rs 800" and len(link["display_text"]) <= 20
    for text in ("Dr. Rao", DATE, "10:30 AM", "800", WORDING):
        assert text in link["body"]
    assert _ids(link["follow_up"]["buttons"]) == ["btn_pay_status", "btn_pay_cancel"]

    row = env.db.payments[pid]
    assert row["payment_status"] == "PENDING" and row["gateway_status"] == "link_created"
    assert env.state["conversation_state"] == "AWAITING_PAYMENT" and env.state["payment_id"] == pid
    env.assert_nothing_confirmed()


def test_reply_shape_is_what_whatsapp_routes_sends(env, monkeypatch):
    import api.whatsapp_routes as routes
    senders = MagicMock()
    senders.send_cta_url_message.return_value = {"success": True, "message_id": "wamid.1"}
    for name in ("send_cta_url_message", "send_text_message", "send_button_message"):
        monkeypatch.setattr(routes.whatsapp_client, name, getattr(senders, name))
    env.start()
    routes._send_agent_response("919876543210", env.press("btn_pay_exec"))
    assert senders.send_cta_url_message.call_args.args[2:] == ("Pay Rs 800", "https://rzp.io/rzp/T1")
    assert _ids(senders.send_button_message.call_args.args[2]) == ["btn_pay_status", "btn_pay_cancel"]
    senders.send_text_message.assert_not_called()


def test_booking_details_saved_locally_and_not_sent_to_razorpay(env):
    pid = env.start(dependent_name="Ravi", booking_for="CHILD", dependent_dob="2020-05-01", dependent_gender="MALE")
    env.press("btn_pay_exec")
    ctx = env.db.payments[pid]["checkout_context"]
    assert ctx["conversation_code"] == CODE and ctx["patient_id"] == 7
    assert (ctx["doctor_id"], ctx["department_id"]) == (3, 2)
    assert (ctx["appointment_date"], ctx["appointment_time"], ctx["reason"]) == (DATE, TIME, "chest pain")
    assert ctx["dependent"]["name"] == "Ravi" and ctx["dependent"]["date_of_birth"] == "2020-05-01"

    sent = str(env.rzp.mock_calls)
    for private in ("Ravi", "chest", "Rao", "Cardiology", DATE, "919876543210", "PAT0007"):
        assert private not in sent


@pytest.mark.parametrize("text", ["pay", "pay now"])
def test_typed_pay_sends_link(env, text):
    env.start()
    assert env.type(text)["payment_link"]["url"] == "https://rzp.io/rzp/T1"
    env.assert_nothing_confirmed()


def test_time_with_am_pm_is_normalised(env):
    pid = env.start()
    env.state["entities"]["appointment_time"] = "10:30 AM"
    assert "payment_link" in env.press("btn_pay_exec")
    assert env.db.payments[pid]["checkout_context"]["appointment_time"] == TIME


def test_pay_twice_returns_same_link(env):
    env.start()
    first, second = env.press("btn_pay_exec"), env.type("pay")
    assert first["payment_link"]["url"] == second["payment_link"]["url"]
    assert env.rzp.payment_link.create.call_count == 1 and len(env.db.payments) == 1


def test_expired_link_starts_new_payment(env):
    pid = env.start()
    env.press("btn_pay_exec")
    env.db.payments[pid]["gateway_link_expires_at"] = datetime.now(timezone.utc) - timedelta(minutes=1)

    res = env.press("btn_pay_exec")

    assert "previous payment link has expired" in res["payment_link"]["body"]
    assert res["payment_link"]["url"] == "https://rzp.io/rzp/T2"
    new_pid = env.state["payment_id"]
    assert new_pid != pid and len(env.db.payments) == 2
    assert env.db.payments[pid]["gateway_status"] == "link_expired"
    assert env.db.payments[pid]["gateway_link_id"] == "plink_T1"
    new = env.db.payments[new_pid]
    assert new["payment_status"] == "PENDING" and new["gateway_link_id"] == "plink_T2"
    assert new["checkout_context"]["appointment_time"] == TIME
    env.assert_nothing_confirmed()


@pytest.mark.parametrize("error", [RuntimeError("body dummysecret"), requests.exceptions.ReadTimeout("dummysecret")])
def test_razorpay_failure_gives_retry_message(env, capsys, error):
    pid = env.start()
    env.rzp.payment_link.create.side_effect = error
    res = env.press("btn_pay_exec")

    assert res["response"] == RETRY_TEXT and "payment_link" not in res
    assert _ids(res["interactive_buttons"]) == ["btn_pay_exec", "btn_pay_cancel"]
    row = env.db.payments[pid]
    assert row["payment_status"] == "PENDING"
    assert row["gateway_link_id"] is None and row["gateway_status"] is None
    assert "dummysecret" not in capsys.readouterr().out
    env.assert_nothing_confirmed()

    env.rzp.payment_link.create.side_effect = lambda data: env.make_link(data)
    assert "payment_link" in env.press("btn_pay_exec")  # Try again works on the same row
    assert env.state["payment_id"] == pid


def test_slot_taken_goes_back_to_slot_selection(env):
    pid = env.start()
    env.slots.remove(TIME)
    res = env.press("btn_pay_exec")
    assert "no longer available" in res["response"] and "payment_link" not in res
    assert _ids(res["interactive_buttons"]) == ["btn_slot_10:00", "btn_slot_11:00"]
    assert env.state["conversation_state"] == "TIME_SELECTION" and env.state["payment_id"] is None
    env.rzp.payment_link.create.assert_not_called()
    assert env.db.payments[pid]["payment_status"] == "PENDING"
    env.assert_nothing_confirmed()


def test_slot_taken_after_link_was_sent_cancels_the_link(env):
    pid = env.start()
    env.press("btn_pay_exec")
    env.slots.remove(TIME)
    assert "no longer available" in env.press("btn_pay_exec")["response"]
    env.rzp.payment_link.cancel.assert_called_once_with("plink_T1")
    assert env.db.payments[pid]["payment_status"] == "CANCELLED"


def test_changed_booking_never_reuses_the_old_link(env):
    pid = env.start()
    env.press("btn_pay_exec")
    env.state["entities"]["appointment_time"] = "11:00"
    res = env.press("btn_pay_exec")
    env.rzp.payment_link.cancel.assert_called_once_with("plink_T1")
    assert res["payment_link"]["url"] == "https://rzp.io/rzp/T2"
    assert env.db.payments[pid]["checkout_context"]["appointment_time"] == TIME
    assert env.db.payments[env.state["payment_id"]]["checkout_context"]["appointment_time"] == "11:00"


def test_missing_details_create_no_link(env):
    env.start()
    env.state["entities"]["appointment_time"] = None
    assert "payment_link" not in env.press("btn_pay_exec")
    env.rzp.payment_link.create.assert_not_called()


def test_pay_at_desk_does_not_book_without_payment(env):
    pid = env.start()
    res = env.press("btn_pay_desk")
    assert "not booked yet" in res["response"]
    assert env.db.payments[pid]["payment_status"] == "PENDING"
    env.assert_nothing_confirmed()


# ─── Mock mode stays as it was ────────────────────────────────────────────────

@pytest.mark.parametrize("btn", ["btn_pay_exec", "btn_pay_desk"])
def test_mock_mode_pays_and_books(env, monkeypatch, btn):
    monkeypatch.setattr(Config, "PAYMENT_MODE", "mock")
    pid = env.start()
    res = env.press(btn)
    assert "payment_link" not in res and "APT100" in res["response"]
    assert env.db.payments[pid]["payment_status"] == "SUCCESS"
    env.book.assert_called_once()
    assert env.book.call_args.kwargs["payment_id"] == pid
    env.ensure.assert_called_once()
    assert "PAYMENT_SUCCESS" in env.log_action.call_args_list[0].args
    assert env.rzp.mock_calls == []


def test_mock_mode_method_cancel_and_change(env, monkeypatch):
    monkeypatch.setattr(Config, "PAYMENT_MODE", "mock")
    pid = env.start()
    assert "Mock Payment" in env.press("btn_pay_gpay")["response"]
    assert env.db.payments[pid]["payment_method"] == "GPAY"
    env.press("btn_pay_change")
    assert env.db.payments[pid]["payment_status"] == "CANCELLED"
    env.press("btn_pay_upi")
    assert env.db.payments[pid]["payment_status"] == "PENDING" and len(env.db.payments) == 1
    assert "cancelled" in env.press("btn_pay_cancel")["response"]
    assert env.db.payments[pid]["payment_status"] == "CANCELLED"
    assert env.rzp.mock_calls == []


# ─── Check status ─────────────────────────────────────────────────────────────

PENDING_TEXT = "We haven't received your payment yet. Once it's done, you'll get a confirmation here."
CONFIRMING_TEXT = ("We've received your payment and are confirming your appointment. "
                   "We'll message you here once it's confirmed.")


@pytest.mark.parametrize("link_status", ["created", "expired", None])
def test_status_pending_changes_nothing(env, link_status):
    env.start()
    env.press("btn_pay_exec")
    before, writes = copy.deepcopy(env.db.payments), len(env.db.writes)
    env.rzp.reset_mock()
    env.rzp.payment_link.fetch.return_value = {"id": "plink_T1", "status": link_status}
    res = env.press("btn_pay_status")
    assert res["response"] == PENDING_TEXT
    assert env.db.payments == before and len(env.db.writes) == writes
    # Only a read-only fetch of this payment's link.
    assert [c[0] for c in env.rzp.mock_calls] == ["payment_link.fetch"]
    env.rzp.payment_link.fetch.assert_called_once_with("plink_T1")
    env.assert_nothing_confirmed()


def test_status_pending_but_paid_at_razorpay_changes_nothing(env):
    env.start()
    env.press("btn_pay_exec")
    before, writes = copy.deepcopy(env.db.payments), len(env.db.writes)
    env.rzp.reset_mock()
    env.rzp.payment_link.fetch.return_value = {"id": "plink_T1", "status": "paid"}
    res = env.press("btn_pay_status")
    assert res["response"] == CONFIRMING_TEXT
    assert _ids(res["interactive_buttons"]) == ["btn_pay_status"]
    assert env.db.payments == before and len(env.db.writes) == writes
    assert [c[0] for c in env.rzp.mock_calls] == ["payment_link.fetch"]
    env.assert_nothing_confirmed()


@pytest.mark.parametrize("error", [requests.exceptions.ReadTimeout("t"), RuntimeError("boom")])
def test_status_razorpay_unreachable_falls_back_to_database(env, error):
    env.start()
    env.press("btn_pay_exec")
    before = copy.deepcopy(env.db.payments)
    env.rzp.payment_link.fetch.side_effect = error
    assert env.press("btn_pay_status")["response"] == PENDING_TEXT
    assert env.db.payments == before


def test_status_pending_without_link_does_not_call_razorpay(env):
    env.start()
    assert env.press("btn_pay_status")["response"] == PENDING_TEXT
    assert env.rzp.mock_calls == []


def test_status_success_with_failed_booking_mentions_refund(env):
    pid = env.start()
    env.db.payments[pid].update(payment_status="SUCCESS", gateway_link_id="plink_X", booking_status="FAILED")
    res = env.press("btn_pay_status")
    assert "no longer available" in res["response"] and "refund" in res["response"]
    assert env.db.writes == [] and env.rzp.mock_calls == []


@pytest.mark.parametrize("status, text", [("REFUND_PENDING", "refund has been started"), ("REFUNDED", "refunded in full")])
@pytest.mark.parametrize("button", ["btn_pay_status", "btn_pay_cancel"])
def test_status_of_a_refunded_payment(env, status, text, button):
    pid = env.start()
    env.db.payments[pid].update(payment_status=status, gateway_link_id="plink_X", booking_status="FAILED")
    res = env.press(button)
    assert "no longer available" in res["response"] and text in res["response"]
    assert env.db.payments[pid]["payment_status"] == status and env.rzp.mock_calls == []


def test_cancel_after_paid_link_uses_confirming_wording(env):
    pid = env.start()
    env.press("btn_pay_exec")
    env.rzp.payment_link.cancel.side_effect = RuntimeError("paid")
    env.rzp.payment_link.fetch.return_value = {"status": "paid"}
    assert env.press("btn_pay_cancel")["response"] == CONFIRMING_TEXT
    assert env.db.payments[pid]["payment_status"] == "PENDING"


def test_cancel_after_success_and_booking_shows_confirmation(env, monkeypatch):
    pid = env.start()
    env.db.payments[pid].update(payment_status="SUCCESS", gateway_link_id="plink_X", booking_id="APT100", appointment_id=55)
    monkeypatch.setattr(agent, "fetch_appointment_details_by_booking_id", lambda b: {
        "booking_id": b, "appointment_date": DATE, "appointment_time": "10:30:00", "status": "CONFIRMED",
        "patient_reason": "chest pain", "patient_name": "Asha K", "doctor_name": "Dr. Rao", "department_name": "Cardiology"})
    res = env.press("btn_pay_cancel")
    assert "Appointment Confirmed" in res["response"] and "APT100" in res["response"]
    assert env.db.payments[pid]["payment_status"] == "SUCCESS" and env.rzp.mock_calls == []


def test_status_success_shows_confirmation(env, monkeypatch):
    pid = env.start()
    env.db.payments[pid].update(payment_status="SUCCESS", gateway_link_id="plink_X", booking_id="APT100", appointment_id=55)
    monkeypatch.setattr(agent, "fetch_appointment_details_by_booking_id", lambda b: {
        "booking_id": b, "appointment_date": DATE, "appointment_time": "10:30:00", "status": "CONFIRMED",
        "patient_reason": "chest pain", "patient_name": "Asha K", "doctor_name": "Dr. Rao", "department_name": "Cardiology"})
    res = env.press("btn_pay_status")
    assert "Appointment Confirmed" in res["response"] and "APT100" in res["response"]
    assert env.db.writes == []
    assert "Appointment Confirmed" in env.press("btn_pay_exec")["response"]  # Pay again: no second link
    env.rzp.payment_link.create.assert_not_called()
    env.assert_nothing_confirmed()


def test_status_success_without_booking_does_not_claim_confirmation(env):
    pid = env.start()
    env.db.payments[pid].update(payment_status="SUCCESS", gateway_link_id="plink_X")
    assert env.press("btn_pay_status")["response"] == CONFIRMING_TEXT
    assert env.db.writes == []


# ─── Change / Cancel ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("btn", ["btn_pay_change", "btn_pay_cancel"])
def test_link_is_cancelled_before_the_row(env, btn):
    pid = env.start()
    env.press("btn_pay_exec")
    status_at_cancel = []
    env.rzp.payment_link.cancel.side_effect = lambda link_id: status_at_cancel.append(
        (link_id, env.db.payments[pid]["payment_status"]))
    env.press(btn)
    assert status_at_cancel == [("plink_T1", "PENDING")]
    assert env.db.payments[pid]["payment_status"] == "CANCELLED"
    assert env.db.payments[pid]["gateway_status"] == "link_cancelled"


@pytest.mark.parametrize("btn", ["btn_pay_change", "btn_pay_cancel"])
def test_failed_link_cancel_keeps_the_row(env, btn):
    pid = env.start()
    env.press("btn_pay_exec")
    env.rzp.payment_link.cancel.side_effect = requests.exceptions.ReadTimeout("t")
    env.rzp.payment_link.fetch.side_effect = requests.exceptions.ReadTimeout("t")
    res = env.press(btn)
    assert "has not been cancelled" in res["response"]
    assert env.db.payments[pid]["payment_status"] == "PENDING"
    assert env.db.payments[pid]["gateway_status"] == "link_created"


@pytest.mark.parametrize("btn", ["btn_pay_change", "btn_pay_cancel"])
def test_paid_link_is_not_cancelled(env, btn):
    pid = env.start()
    env.press("btn_pay_exec")
    env.rzp.payment_link.cancel.side_effect = RuntimeError("paid")
    env.rzp.payment_link.fetch.return_value = {"status": "paid"}
    assert "received your payment" in env.press(btn)["response"]
    assert env.db.payments[pid]["payment_status"] == "PENDING"
    env.assert_nothing_confirmed()


def test_cancel_without_link_does_not_call_razorpay(env):
    pid = env.start()
    env.press("btn_pay_cancel")
    assert env.db.payments[pid]["payment_status"] == "CANCELLED"
    assert env.rzp.mock_calls == []


# ─── Method selection screen ──────────────────────────────────────────────────

@pytest.mark.parametrize("status", ["PENDING", "CANCELLED", "SUCCESS"])
@pytest.mark.parametrize("context", ["APPOINTMENT_PAYMENT", "BILL_PAYMENT"])
def test_method_screen_never_updates_a_row_with_a_link(env, monkeypatch, status, context):
    monkeypatch.setattr(agent, "resolve_patient_info",
                        lambda **k: {"patient_id": 7, "name": "Asha K", "patient_code": "PAT0007"})
    monkeypatch.setattr(agent, "get_or_create_patient_bill", lambda *a: (9, "B9", 4850.0, "UNPAID"))
    monkeypatch.setattr(agent, "calculate_bill_payments", lambda *a: 0.0)
    pid = env.start(payment_context=context)
    env.db.payments[pid].update(payment_status=status, gateway_link_id="plink_OLD")
    before = copy.deepcopy(env.db.payments[pid])

    env.press("btn_pay_gpay")

    assert env.db.payments[pid] == before
    assert [w for w in env.db.writes if w[1] == pid] == []
    new = env.db.payments[env.state["payment_id"]]
    assert new["id"] != pid and new["payment_status"] == "PENDING"
    assert new["payment_reference"] != before["payment_reference"]


def test_method_screen_still_updates_a_row_without_a_link(env):
    pid = env.start()
    env.press("btn_pay_gpay")
    assert env.db.payments[pid]["payment_method"] == "GPAY" and len(env.db.payments) == 1


APPOINTMENT_PROMPT = (
    "💳 *{title}*\n\nDoctor: Dr. Rao\nDepartment: Cardiology\nDate: 2030-01-15\nTime: 10:30 AM\n\n"
    "Amount: ₹800\nPayment Method: GPay\n\n{note}"
)
BILL_PROMPT = (
    "💳 *{title}*\n\nPatient: Asha K\nPatient ID: PAT0007\n\nBill Reference:\nB9\n\n"
    "Payment Type:\nHospital Bill\n\nOutstanding Amount:\n₹4,850\n\nAmount:\n₹4,850\n\n"
    "Payment Method:\nGPay\n\n{note}"
)
MOCK_NOTE = "This is a demo payment for the Hospital Patient Desk.\nNo real payment will be processed."
LINK_NOTE = "Tap Pay to continue. You'll get a secure payment link next."


@pytest.mark.parametrize("mode,extra,expected", [
    ("mock", {}, APPOINTMENT_PROMPT.format(title="Mock Payment", note=MOCK_NOTE)),
    ("razorpay", {}, APPOINTMENT_PROMPT.format(title="Payment", note=LINK_NOTE)),
    ("mock", {"payment_context": "BILL_PAYMENT"}, BILL_PROMPT.format(title="Mock Payment", note=MOCK_NOTE)),
    ("razorpay", {"payment_context": "BILL_PAYMENT"}, BILL_PROMPT.format(title="Payment", note=DESK_TEXT)),
    ("mock", {"is_balance_payment": True, "modifying_booking_id": "APT55"},
     APPOINTMENT_PROMPT.format(title="Mock Payment", note=MOCK_NOTE)),
    ("razorpay", {"is_balance_payment": True, "modifying_booking_id": "APT55"},
     APPOINTMENT_PROMPT.format(title="Payment", note=DESK_TEXT)),
])
def test_method_screen_wording(env, monkeypatch, mode, extra, expected):
    monkeypatch.setattr(Config, "PAYMENT_MODE", mode)
    monkeypatch.setattr(agent, "resolve_patient_info",
                        lambda **k: {"patient_id": 7, "name": "Asha K", "patient_code": "PAT0007"})
    monkeypatch.setattr(agent, "get_or_create_patient_bill", lambda *a: (9, "B9", 4850.0, "UNPAID"))
    monkeypatch.setattr(agent, "calculate_bill_payments", lambda *a: 0.0)
    monkeypatch.setattr(agent, "calculate_appointment_balance", lambda *a: (1600.0, 800.0, 800.0))
    env.start(**extra)
    assert env.press("btn_pay_gpay")["response"] == expected


# ─── Bills and reschedule balances ────────────────────────────────────────────

@pytest.mark.parametrize("btn", ["btn_pay_exec", "btn_pay_desk"])
@pytest.mark.parametrize("extra", [
    {"payment_context": "BILL_PAYMENT"},
    {"is_balance_payment": True, "modifying_booking_id": "APT55"},
])
def test_bill_and_balance_are_sent_to_the_desk(env, btn, extra):
    pid = env.start(**extra)
    for _ in range(2):  # pressing again must not turn into a new-appointment payment
        assert env.press(btn)["response"] == DESK_TEXT
    assert env.db.payments[pid]["payment_status"] == "PENDING" and env.db.writes == []
    assert env.rzp.mock_calls == []
    env.assert_nothing_confirmed()
