"""
Tests for services/appointment_payments.py — the single source of truth for appointment
money (amount paid, reschedule settlement, refund allocation). Offline: DB access is
replaced with in-memory fakes.  cd backend && python -m pytest tests -q
"""
import os
import sys
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.appointment_payments as ap  # noqa: E402

D = Decimal


# ---------------------------------------------------------------------------
# Money primitives
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value,expected", [
    (499, D("499.00")), ("499.005", D("499.01")), (0.1 + 0.2, D("0.30")), (None, D("0.00")), (D("12.344"), D("12.34")),
])
def test_to_money_rounds_half_up_to_paise(value, expected):
    assert ap.to_money(value) == expected


@pytest.mark.parametrize("value,expected", [(499, "₹499"), (D("499.00"), "₹499"), (D("199.50"), "₹199.50"), (None, "₹0")])
def test_format_inr(value, expected):
    assert ap.format_inr(value) == expected


# ---------------------------------------------------------------------------
# Reschedule settlement (the test matrix rules)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("paid,new_fee,refund,extra", [
    (499, 499, 0, 0),      # 1. same fee -> no money movement
    (499, 299, 200, 0),    # 2. cheaper doctor -> refund difference
    (499, 799, 0, 300),    # 3. costlier doctor -> collect only the difference
    (0, 499, 0, 499),      # unpaid appointment -> full fee due, never a refund
    (799, 0, 799, 0),      # free doctor -> refund everything
    ("499.50", 499, D("0.50"), 0),
])
def test_compute_reschedule_settlement(paid, new_fee, refund, extra):
    s = ap.compute_reschedule_settlement(paid, new_fee)
    assert s["amount_paid"] == ap.to_money(paid)
    assert s["new_fee"] == ap.to_money(new_fee)
    assert s["refund_due"] == ap.to_money(refund)
    assert s["additional_due"] == ap.to_money(extra)
    assert not (s["refund_due"] > 0 and s["additional_due"] > 0)


def test_sequential_reschedules_stay_consistent():
    """499 -> 299 (refund 200) -> 799 (collect 500) -> 799 (nothing): net paid tracks the fee."""
    paid = D("499")
    for new_fee, refund, extra in [(299, 200, 0), (799, 0, 500), (799, 0, 0)]:
        s = ap.compute_reschedule_settlement(paid, new_fee)
        assert (s["refund_due"], s["additional_due"]) == (ap.to_money(refund), ap.to_money(extra))
        paid = paid - s["refund_due"] + s["additional_due"]
        assert paid == ap.to_money(new_fee)


# ---------------------------------------------------------------------------
# Net amount paid: refunds subtracted exactly once
# ---------------------------------------------------------------------------
@pytest.fixture
def ledger(monkeypatch):
    """In-memory payments/refunds for one appointment."""
    data = {"payments": [], "refunds": {}, "unlinked": D("0")}
    monkeypatch.setattr(ap, "_received_payments", lambda cur, col, sid: [(pid, ap.to_money(a)) for pid, a in data["payments"]])
    monkeypatch.setattr(ap, "_refunded_by_payment", lambda cur, ids: {i: ap.to_money(v) for i, v in data["refunds"].items() if i in ids})
    monkeypatch.setattr(ap, "_unlinked_refunds", lambda cur, col, sid: ap.to_money(data["unlinked"]))
    return data


def test_amount_paid_single_payment(ledger):
    ledger["payments"] = [(1, 499)]
    assert ap._net_paid(None, "appointment_id", 7) == D("499.00")


def test_partial_refund_is_subtracted_once(ledger):
    # A partially refunded payment still counts as received; the refund is subtracted once.
    ledger["payments"] = [(1, 499)]
    ledger["refunds"] = {1: 200}
    assert ap._net_paid(None, "appointment_id", 7) == D("299.00")


def test_original_plus_balance_payment(ledger):
    ledger["payments"] = [(1, 499), (2, 500)]
    ledger["refunds"] = {1: 200}
    assert ap._net_paid(None, "appointment_id", 7) == D("799.00")


def test_never_negative(ledger):
    ledger["payments"] = [(1, 100)]
    ledger["refunds"] = {1: 100}
    ledger["unlinked"] = D("50")
    assert ap._net_paid(None, "appointment_id", 7) == D("0.00")


def test_no_appointment_means_nothing_paid():
    assert ap.get_appointment_amount_paid(None) == D("0.00")
    assert ap.get_bill_amount_paid(None) == D("0.00")


# ---------------------------------------------------------------------------
# Refund allocation across several payments (cancel after a reschedule balance payment)
# ---------------------------------------------------------------------------
@pytest.fixture
def refund_env(monkeypatch, ledger):
    calls = []

    def fake_refund(**kw):
        calls.append(kw)
        pid = kw["original_payment_id"]
        ledger["refunds"][pid] = ledger["refunds"].get(pid, D("0")) + ap.to_money(kw["refund_amount"])
        return {"success": True, "refund_reference": f"REF-{pid}-{len(calls)}"}

    import services.payment_refund_service as prs
    monkeypatch.setattr(prs, "process_mock_refund", fake_refund)
    monkeypatch.setattr(ap, "get_appointment_amount_paid", lambda appt_id, cur=None: ap._net_paid(None, "appointment_id", appt_id))
    monkeypatch.setattr(ap, "_with_cursor", lambda fn, cur=None: fn(None))
    return calls


def test_cancel_refund_spans_multiple_payments(ledger, refund_env):
    ledger["payments"] = [(1, 499), (2, 500)]
    ledger["refunds"] = {1: D("200")}  # earlier reschedule refund
    res = ap.refund_appointment(appointment_id=7, patient_id=9, amount=799, reason="cancel")
    assert res["success"] and res["refunded"] == D("799.00")
    assert [(c["original_payment_id"], c["refund_amount"]) for c in refund_env] == [(2, 500.0), (1, 299.0)]
    assert all(c["appointment_id"] == 7 for c in refund_env)
    assert ap._net_paid(None, "appointment_id", 7) == D("0.00")


def test_refund_never_exceeds_net_paid(ledger, refund_env):
    ledger["payments"] = [(1, 499)]
    res = ap.refund_appointment(appointment_id=7, patient_id=9, amount=1000, reason="cancel")
    assert res["refunded"] == D("499.00")
    assert sum(c["refund_amount"] for c in refund_env) == 499.0


def test_refund_failure_is_reported_not_hidden(ledger, monkeypatch):
    import services.payment_refund_service as prs

    def failing(**kw):
        raise prs.PaymentError("db down", "DATABASE_ERROR")
    monkeypatch.setattr(prs, "process_mock_refund", failing)
    monkeypatch.setattr(ap, "get_appointment_amount_paid", lambda appt_id, cur=None: D("499"))
    monkeypatch.setattr(ap, "_with_cursor", lambda fn, cur=None: fn(None))
    ledger["payments"] = [(1, 499)]
    res = ap.refund_appointment(appointment_id=7, patient_id=9, amount=200, reason="reschedule")
    assert res["success"] is False and res["refunded"] == D("0.00")
    assert "db down" in res["error"]


def test_nothing_to_refund():
    res = ap.refund_appointment(appointment_id=7, patient_id=9, amount=0, reason="x")
    assert res["success"] is False and res["error"] == "NOTHING_TO_REFUND"
