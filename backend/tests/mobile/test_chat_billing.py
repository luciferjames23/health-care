"""Bills, balance, payments and insurance in the app chat (chat_billing), with a fake patient_360_service."""
import copy
import json
import logging
import re
from datetime import date, timedelta

import pytest

from mobile_api.services import chat_adapter, chat_billing, chat_texts
from test_chat import (  # noqa: F401 (fixtures)
    EMERGENCY, agent, assert_error, cards, chat, family, is_call_card, mine, seen, service, states,
    tap, text_of, titles, to_confirm,
)

NUMBER = "+914400001111"
COUNTER = f"To pay, please visit the hospital billing counter.\n\nPlease call the hospital front desk: {NUMBER}"


def bill(number, day="05 Dec 2026", total=1250.0, paid=0.0, **extra):
    return {"bill_id": int(re.sub(r"\D", "", number)[-6:]), "bill_number": number, "date": day, "reason": "Consultation",
            "department": "Cardiology", "total_amount": total, "paid_amount": paid,
            "outstanding_balance": max(0.0, (total or 0) - (paid or 0)), "status": "Pending", **extra}


def payment(reference, status="SUCCESS", day="06 Dec 2026, 10:30 AM", amount=500.0, method="UPI", transaction="T1"):
    return {"reference": reference, "status": status, "date": day, "amount": amount, "method": method,
            "transaction_reference": transaction}


class FakeLedger:
    """patient_360_service, with the shapes and the fill-ins that it returns."""

    def __init__(self):
        self.bills, self.paid, self.policies, self.asked = {}, {}, {}, []

    def get_patient_unified_billing_statement(self, patient_id):
        self.asked.append(patient_id)
        records = self.bills.get(patient_id, [])
        return {"summary": {"outstanding_balance": sum(r["outstanding_balance"] or 0 for r in records)},
                "records": records, "payments": []}

    def get_patient_all_payment_history(self, patient_id):
        self.asked.append(patient_id)
        return self.paid.get(patient_id, [])

    def get_patient_insurance_and_claims(self, patient_id):
        self.asked.append(patient_id)
        return {"policies": self.policies.get(patient_id, []), "claims": []}


@pytest.fixture
def ledger(agent, family, monkeypatch):  # noqa: F811
    fake = FakeLedger()
    fake.bills = {1: [bill("INV-2026-901", "01 Nov 2026", 1000.0, 400.0), bill("INV-2026-902", total=123456.5),
                      bill("CHG-7", "10 Dec 2026", 300.0, 300.0)],
                  2: [bill("INV-2026-APT22222", total=777.0)], 50: [bill("INV-2026-APT55555", total=999.0)]}
    fake.paid = {1: [payment("PAY-2026-ABCD9876")], 2: [payment("PAY-2026-KAVYA222")]}
    fake.policies = {1: [{"provider": "Star Health", "policy_number": "SH-1234-5678", "status": "Active",
                          "coverage_amount": 500000.0}]}
    monkeypatch.setattr(chat_billing, "_ledger", lambda: fake)
    monkeypatch.setenv("HOSPITAL_SUPPORT_PHONE", NUMBER)
    return fake


@pytest.fixture
def only_ravi(ledger, fake_db):
    for patient in fake_db.patients[1:3]:
        patient["status"] = "INACTIVE"
    return ledger


def card_of(response):
    assert response.status_code == 200, response.text
    [card] = cards(response)
    return card


# ── the menu and typed requests ──

@pytest.mark.parametrize("body", [{"quick_reply_id": "btn_cat_billing"}, {"text": "Billing & Payments"},
                                  {"text": "billing"}, {"quick_reply_id": "btn_billing_inq"}])
def test_menu(chat, agent, ledger, body):  # noqa: F811
    r = chat(**body)
    assert titles(r) == ["My bills", "Outstanding balance", "Payment history", "Insurance status", "Main Menu"]
    assert r.json()["intent"] == "BILLING_AND_PAYMENTS" and cards(r) == [] and agent.calls == []


@pytest.mark.parametrize("text, kind", [
    ("my bill", "bill_table"), ("show my bill", "bill_table"), ("invoices", "bill_table"), ("मेरा बिल दिखाओ", "bill_table"),
    ("எனது பில்கள்", "bill_table"), ("how much do I owe", "balance_summary"), ("outstanding balance", "balance_summary"),
    ("how much do I have to pay?", "balance_summary"), ("बकाया कितना है", "balance_summary"),
    ("payment history", "payment_table"), ("show my payments", "payment_table"), ("my receipts", "payment_table"),
    ("insurance", "insurance_status"), ("do you accept insurance", "insurance_status"), ("எனது காப்பீடு", "insurance_status")])
def test_typed_requests(chat, agent, only_ravi, text, kind):  # noqa: F811
    assert card_of(chat(text))["type"] == kind and agent.calls == []


@pytest.mark.parametrize("button, kind", [("btn_my_bill", "bill_table"), ("btn_view_bill", "bill_table"),
                                          ("btn_balance", "balance_summary"), ("btn_payment_history", "payment_table"),
                                          ("btn_insurance", "insurance_status")])
def test_the_agents_buttons(chat, agent, only_ravi, button, kind):  # noqa: F811
    assert card_of(chat(quick_reply_id=button))["type"] == kind and agent.calls == []


@pytest.mark.parametrize("text", ["when is my baby due", "talk to staff about my bill", "बिल्कुल ठीक", "visiting hours"])
def test_other_messages_are_not_about_bills(chat, agent, only_ravi, text):  # noqa: F811
    chat(text)
    assert only_ravi.asked == []


# ── the cards ──

def test_bills(chat, only_ravi):
    r = chat("my bills")
    card = card_of(r)
    assert list(card["columns"].values()) == ["Date", "Bill no.", "Description", "Amount", "Status"]
    assert [(b["date"], b["bill_no"], b["amount"], b["status"], b["status_label"]) for b in card["bills"]] == [
        ("2026-12-10", "CHG-7", "₹300.00", "PAID", "Paid"),
        ("2026-12-05", "INV-2026-902", "₹123,456.50", "UNPAID", "Unpaid"),
        ("2026-11-01", "INV-2026-901", "₹1,000.00", "PARTLY_PAID", "Partly paid")]
    assert (card["title"], card["patient_name"], card["row_count"]) == ("My bills", "Ravi Patient", 3)
    assert COUNTER in text_of(r) and titles(r) == ["Billing & Payments", "Main Menu"]
    assert "file" not in {c["type"] for c in cards(r)}  # the hospital keeps no PDF of a bill


def test_older_bills(chat, only_ravi):
    first = date(2026, 1, 1)
    only_ravi.bills[1] = [bill(f"INV-{i}", (first + timedelta(days=i)).strftime("%d %b %Y"), 100.0, 100.0)
                          for i in range(10, 33)]
    r, numbers = chat("my bills"), []
    for left in (13, 3, 0):
        numbers += [b["bill_no"] for b in card_of(r)["bills"]]
        assert (titles(r)[0] == "Show older") == bool(left)
        if left:
            r = chat(quick_reply_id=r.json()["reply"]["quick_replies"][0]["id"])
    assert numbers == [f"INV-{i}" for i in range(32, 9, -1)]


def test_balance(chat, only_ravi):
    r = chat("outstanding balance")
    card = card_of(r)
    assert (card["total_due"], card["unpaid_bills"], card["oldest_unpaid"]) == ("₹124,056.50", 2, "2026-11-01")
    assert COUNTER in text_of(r)


@pytest.mark.parametrize("bills", [[], [bill("INV-10001", total=300.0, paid=300.0)], [bill("INV-10002", total=0.0)]])
def test_nothing_due(chat, only_ravi, bills):
    only_ravi.bills[1] = bills
    r = chat("how much do I owe")
    assert "Nothing is due." in text_of(r) and cards(r) == [] and "To pay" not in text_of(r)


def test_payment_history(chat, only_ravi):
    only_ravi.paid[1] += [payment("PAY-1111-2222", "REFUNDED"), payment("PAY-3333", "PENDING"), payment("PAY-4444", "FAILED"),
                          payment("REF-5555-6666", "REFUNDED", transaction="REFUND-PAY-1111-2222"),
                          payment("PAY", method=None, amount=None, day="—")]
    r = chat("payment history")
    card = card_of(r)
    assert list(card["columns"].values()) == ["Date", "Method", "Amount", "Reference (last 4)"]
    assert card["payments"] == [
        {"date": "2026-12-06", "method": "UPI", "amount": "₹500.00", "reference": "9876"},
        {"date": "2026-12-06", "method": "UPI", "amount": "₹500.00", "reference": "2222", "note": "Refunded"},
        {"method": "-", "amount": "-"}]
    assert "ABCD" not in r.text


def test_insurance(chat, only_ravi, mine):  # noqa: F811
    r = chat("insurance status")
    card = card_of(r)
    assert card["policies"] == [{"provider": "Star Health", "policy_no": "5678", "status": "ACTIVE", "status_label": "Active"}]
    [visit] = card["visits"]
    assert visit["status_label"] == "Self-pay" and visit["date"] == mine.appointment("APT11111")["date"].isoformat()
    assert "1234" not in r.text and "500" not in r.text and card["row_count"] == 2


@pytest.mark.parametrize("number, shown", [("1234", None), ("N/A", None), (None, None), ("12345", "2345")])
def test_a_whole_policy_number_is_never_shown(chat, only_ravi, number, shown):
    only_ravi.policies[1] = [{"provider": None, "policy_number": number, "status": "Expired"}]
    [policy] = card_of(chat("insurance"))["policies"]
    assert (policy["provider"], policy.get("policy_no"), policy["status_label"]) == ("-", shown, "Expired")


@pytest.mark.parametrize("text, nothing", [("my bills", "no bills"), ("payment history", "no payments"),
                                           ("insurance", "no insurance"), ("outstanding balance", "Nothing is due")])
def test_empty(chat, only_ravi, text, nothing):
    only_ravi.bills, only_ravi.paid, only_ravi.policies = {}, {}, {}
    r = chat(text)
    assert nothing in text_of(r) and cards(r) == [] and "Main Menu" in titles(r)


def test_missing_values(chat, only_ravi):
    only_ravi.bills[1] = [
        bill("INV-10001", day="None", total=None, paid=None, reason=None, department="—", bill_id=None),
        {"bill_number": None, "outstanding_balance": None}, bill("INV-10003", total=0.0)]
    rows = card_of(chat("my bills"))["bills"]
    assert [(b.get("date"), b["bill_no"], b["description"], b["amount"], b["status"]) for b in rows] == [
        ("2026-12-05", "INV-10003", "Consultation", "₹0.00", "PAID"), (None, "INV-10001", "-", "-", "PAID"),
        (None, "-", "-", "-", "PAID")]


# ── for whom ──

def test_for_whom_is_asked_once(chat, agent, ledger):  # noqa: F811
    r = chat("my bill")
    assert text_of(r) == "For whom?" and ledger.asked == []
    assert titles(r) == ["Ravi Patient (Self)", "Kavya Patient (Daughter)", "Arun Patient (Son)"]
    r = chat(quick_reply_id=r.json()["reply"]["quick_replies"][1]["id"])
    assert card_of(r)["patient_name"] == "Kavya Patient" and "Another patient" in titles(r)
    assert seen(chat)[-2] == ("user", "Kavya Patient (Daughter)")
    assert card_of(chat("payment history"))["patient_name"] == "Kavya Patient"
    r = chat(quick_reply_id="btn_cat_billing")
    assert "Kavya Patient" in text_of(r)
    assert card_of(chat(quick_reply_id=r.json()["reply"]["quick_replies"][1]["id"]))["total_due"] == "₹777.00"
    assert set(ledger.asked) == {2}
    assert text_of(chat(quick_reply_id="bl_whom_bills")) == "For whom?"
    assert card_of(chat("Ravi"))["patient_name"] == "Ravi Patient"
    assert agent.calls == []


@pytest.mark.parametrize("text", ["my daughter's bill", "show Kavya bill"])
def test_a_named_family_member_is_not_asked_for(chat, ledger, text):
    assert card_of(chat(text))["patient_name"] == "Kavya Patient" and ledger.asked == [2]


def test_an_unknown_family_member_is_not_guessed(chat, ledger):
    r = chat("my mother's bill")
    assert "not registered" in text_of(r) and cards(r) == [] and ledger.asked == []


def test_family_member_with_another_phone(chat, agent, ledger):  # noqa: F811
    ledger.bills[3] = [bill("INV-30001", total=55.0)]
    assert card_of(chat("my bills", patient_id=3))["bills"][0]["amount"] == "₹55.00" and agent.calls == []


# ── ownership ──

@pytest.mark.parametrize("button", [*(f"bl_{s}_50" for s in ("menu", "bills", "balance", "payments", "insurance")),
                                    "bl_bills_50_10", "bl_for_bills_50"])
def test_another_accounts_patient_is_refused(chat, ledger, button):
    assert_error(chat(quick_reply_id=button), 403, "FORBIDDEN_PATIENT")
    assert_error(chat("my bill", patient_id=50), 403, "FORBIDDEN_PATIENT")
    assert ledger.asked == []


@pytest.mark.parametrize("text, number", [
    ("show bill INV-2026-902", "INV-2026-902"), ("chg-7", "CHG-7"), ("bill id 26901", "INV-2026-901"),
    ("INV-2026-APT22222", "INV-2026-APT22222")])
def test_a_bill_by_its_number(chat, agent, ledger, text, number):  # noqa: F811
    assert [b["bill_no"] for b in card_of(chat(text))["bills"]] == [number] and agent.calls == []


@pytest.mark.parametrize("text", ["show bill INV-2026-APT55555", "bill id 655555", "INV-9999-1"])
def test_the_bill_of_another_patient_is_not_found(chat, agent, ledger, mine, text):  # noqa: F811
    r = chat(text)
    assert_error(r, 404, "NOT_FOUND")
    assert "999" not in r.text and 50 not in ledger.asked and agent.calls == []


# ── what is kept ──

@pytest.mark.parametrize("text, kind, rows", [("my bills", "bill_table", 3), ("how much do I owe", "balance_summary", 1),
                                              ("payment history", "payment_table", 1), ("insurance", "insurance_status", 1)])
def test_only_type_and_row_count_are_kept(chat, only_ravi, fake_db, caplog, text, kind, rows):
    caplog.set_level(logging.DEBUG)
    chat(text)
    assert list(fake_db.cards.values()) == [[{"type": kind, "row_count": rows}]]
    assert chat.history().json()[-1]["cards"] == [{"type": kind, "row_count": rows}]
    kept = json.dumps([fake_db.messages, fake_db.cards, fake_db.flows], default=str, ensure_ascii=False)
    for secret in ("₹", "INV-", "124056", "9876", "5678", "Star Health"):
        assert secret not in kept
    for secret in ("₹", "INV-", "Ravi", "9810009201", "Star Health"):
        assert secret not in caplog.text


@pytest.mark.parametrize("answer, kind", [
    ({"response": "Outstanding Balance: ₹4,850", "intent": "BILLING_AND_PAYMENTS"}, None),
    ({"response": "Linked Policies:\nStar — Policy: SH-1234-5678", "intent": "HOSPITAL_INFORMATION"}, "insurance_status")])
def test_bills_from_the_agent_are_replaced_and_not_kept(chat, agent, only_ravi, fake_db, answer, kind):  # noqa: F811
    agent.answers = [answer]
    r = chat("something else")
    assert [c["type"] for c in cards(r)] == ([kind] if kind else []) and r.json()["intent"] == "BILLING_AND_PAYMENTS"
    assert "4,850" not in str(fake_db.messages) + r.text and "1234" not in str(fake_db.messages) + r.text


# ── no payment ──

@pytest.mark.parametrize("body", [
    {"text": "pay now"}, {"text": "I want to pay my bill"}, {"text": "can I pay online"}, {"text": "send me a payment link"},
    {"text": "google pay"}, {"text": "Pay ₹800"}, {"quick_reply_id": "btn_pay_bill"}, {"quick_reply_id": "btn_pay_desk"}])
def test_a_payment_request_gets_the_counter(chat, agent, only_ravi, body):  # noqa: F811
    r = chat(**body)
    assert text_of(r) == COUNTER and cards(r) == [] and "btn_pay" not in r.text and agent.calls == []


def test_counter_without_a_number(chat, only_ravi, monkeypatch):
    monkeypatch.delenv("HOSPITAL_SUPPORT_PHONE")
    assert text_of(chat("pay now")).endswith("Please contact the hospital front desk.")


def test_the_agents_pay_at_the_desk_is_replaced(chat, agent, only_ravi):  # noqa: F811
    agent.answers = [{"response": "Room booked.\n*Pay at Hospital Desk* before noon", "intent": "HOSPITAL_INFORMATION"}]
    assert text_of(chat("something else")) == f"Room booked.\n{COUNTER}"


@pytest.mark.parametrize("language", ["en", "ta", "hi", "te", "ml", "kn", "ur"])
def test_plain_texts_in_every_language(chat, only_ravi, mine, language):  # noqa: F811
    for button in ("btn_cat_billing", "btn_pay_bill", "bl_bills_1", "bl_balance_1", "bl_payments_1", "bl_insurance_1"):
        r = chat(quick_reply_id=button, language=language)
        assert r.status_code == 200 and not re.search(r"[*_~#`]", text_of(r))
    assert (card_of(r)["columns"]["status"] == "Status") == (language == "en")
    assert NUMBER in text_of(chat(quick_reply_id="btn_pay_bill", language=language))
    title = chat_texts.app_text(chat_texts.OUTSTANDING, chat_adapter.LANGUAGES[language])
    assert card_of(chat(title, language=language))["type"] == "balance_summary"  # the title can be typed


# ── with the rest of the chat ──

@pytest.mark.parametrize("before", [None, "btn_cat_billing", "bl_whom_bills", "bl_bills_1", "bl_payments_1"])
def test_emergency_wins_at_every_step(chat, agent, ledger, before):  # noqa: F811
    if before:
        chat(quick_reply_id=before)
    agent.answers, ledger.asked = [EMERGENCY], []
    body = chat("my bill, he is unconscious").json()["reply"]
    assert body["text"] == EMERGENCY["response"] and is_call_card(body["cards"]) and ledger.asked == []


@pytest.mark.parametrize("text", ["show my bill", "do you accept insurance", "how much do I owe"])
def test_a_booking_goes_on(chat, agent, ledger, service, text):  # noqa: F811
    _, r = to_confirm(chat)
    chat(text)
    chat(quick_reply_id="bl_for_bills_1")
    assert card_of(chat(action=tap(r, "confirm")))["type"] == "booking_confirmed" and agent.calls == []


def test_a_change_of_an_appointment_goes_on(chat, ledger, mine):  # noqa: F811
    r, before = chat("cancel APT11111"), copy.deepcopy(mine.flows)
    chat("my daughter's bill")
    assert mine.flows == before
    chat(action=tap(r, "confirm_cancel"))
    assert mine.appointment("APT11111")["status"] == "CANCELLED"
