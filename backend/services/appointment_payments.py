"""
appointment_payments.py
=======================
Single source of truth for what a patient has actually paid, and the money movement
needed when an appointment is rescheduled or cancelled.

Amount paid (net) for an appointment or bill =
    SUM(amount of real payment rows that were received)      -- SUCCESS / PAID / COMPLETED,
                                                              -- or later (partially) refunded
  - SUM(successful refunds against those payments)

Refund "mirror" rows that process_mock_refund writes into `payments` (payment_reference ==
refunds.refund_reference) are excluded, so a refund is subtracted exactly once.
All arithmetic uses Decimal rounded to paise (ROUND_HALF_UP) in one place: to_money().
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

import db_config

MONEY_QUANT = Decimal("0.01")

# Payment rows whose money was received (a refunded payment was still received; the
# refund is subtracted separately through the refunds table).
RECEIVED_PAYMENT_STATUSES = ("SUCCESS", "PAID", "COMPLETED", "PARTIALLY_REFUNDED", "REFUND_PENDING", "REFUNDED")
SUCCESSFUL_REFUND_STATUSES = ("SUCCESS", "COMPLETED")
# Refunds on their way through Razorpay count as refunded, so the same money is never refunded twice.
_PENDING_GATEWAY_REFUND = "(gateway = 'razorpay' AND status = 'PENDING')"


def to_money(value: Any) -> Decimal:
    """Converts a number/str/Decimal to a Decimal rounded to paise. None -> 0.00."""
    if value is None:
        return Decimal("0.00")
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return value.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def format_inr(value: Any) -> str:
    """Display format used in patient messages: whole rupees when exact, else paise."""
    amt = to_money(value)
    return f"₹{int(amt)}" if amt == amt.to_integral_value() else f"₹{amt}"


def _received_payments_sql(scope_column: str) -> str:
    return f"""
        SELECT p.id, p.amount
        FROM payments p
        WHERE p.{scope_column} = %s
          AND UPPER(COALESCE(p.payment_status, '')) IN ({", ".join(["%s"] * len(RECEIVED_PAYMENT_STATUSES))})
          AND NOT EXISTS (SELECT 1 FROM refunds r WHERE r.refund_reference = p.payment_reference)
        ORDER BY p.id
    """


def _received_payments(cur, scope_column: str, scope_id: int) -> List[tuple]:
    cur.execute(_received_payments_sql(scope_column), (scope_id, *RECEIVED_PAYMENT_STATUSES))
    return [(row[0], to_money(row[1])) for row in cur.fetchall()]


def _refunded_by_payment(cur, payment_ids: List[int]) -> Dict[int, Decimal]:
    if not payment_ids:
        return {}
    cur.execute(f"""
        SELECT payment_id, COALESCE(SUM(refund_amount), 0)
        FROM refunds
        WHERE payment_id = ANY(%s)
          AND (UPPER(COALESCE(status, '')) IN ({", ".join(["%s"] * len(SUCCESSFUL_REFUND_STATUSES))})
               OR {_PENDING_GATEWAY_REFUND})
        GROUP BY payment_id
    """, (list(payment_ids), *SUCCESSFUL_REFUND_STATUSES))
    return {row[0]: to_money(row[1]) for row in cur.fetchall()}


def _unlinked_refunds(cur, scope_column: str, scope_id: int) -> Decimal:
    """Refunds recorded against the appointment/bill without a payment link (legacy rows)."""
    cur.execute(f"""
        SELECT COALESCE(SUM(refund_amount), 0)
        FROM refunds
        WHERE {scope_column} = %s AND payment_id IS NULL
          AND (UPPER(COALESCE(status, '')) IN ({", ".join(["%s"] * len(SUCCESSFUL_REFUND_STATUSES))})
               OR {_PENDING_GATEWAY_REFUND})
    """, (scope_id, *SUCCESSFUL_REFUND_STATUSES))
    return to_money(cur.fetchone()[0])


def _net_paid(cur, scope_column: str, scope_id: int) -> Decimal:
    payments = _received_payments(cur, scope_column, scope_id)
    received = sum((amt for _, amt in payments), Decimal("0.00"))
    refunded = sum(_refunded_by_payment(cur, [pid for pid, _ in payments]).values(), Decimal("0.00"))
    refunded += _unlinked_refunds(cur, scope_column, scope_id)
    return max(Decimal("0.00"), to_money(received - refunded))


def _with_cursor(fn, cur=None):
    if cur is not None:
        return fn(cur)
    conn = db_config.get_db_connection()
    own_cur = conn.cursor()
    try:
        return fn(own_cur)
    finally:
        own_cur.close()
        conn.close()


def get_appointment_amount_paid(appointment_id: Optional[int], cur=None) -> Decimal:
    """Net amount actually paid for THIS appointment (payments received minus refunds)."""
    if not appointment_id:
        return Decimal("0.00")
    return _with_cursor(lambda c: _net_paid(c, "appointment_id", int(appointment_id)), cur)


def get_bill_amount_paid(bill_id: Optional[int], cur=None) -> Decimal:
    """Net amount actually paid against THIS bill (payments received minus refunds)."""
    if not bill_id:
        return Decimal("0.00")
    return _with_cursor(lambda c: _net_paid(c, "bill_id", int(bill_id)), cur)


def get_doctor_fee(doctor_id: Any, cur=None) -> Optional[Decimal]:
    """Current consultation fee on record for a doctor (None if the doctor is unknown)."""
    try:
        doc_id = int(doctor_id)
    except (TypeError, ValueError):
        return None

    def _lookup(c):
        c.execute("SELECT consultation_fee FROM doctors WHERE id = %s;", (doc_id,))
        row = c.fetchone()
        return to_money(row[0]) if row and row[0] is not None else None
    return _with_cursor(_lookup, cur)


def resolve_appointment_db_id(booking_ref: Any, cur=None) -> Optional[int]:
    """Maps a booking id (e.g. 'APT24480') or numeric appointment id to appointments.id."""
    if booking_ref is None or str(booking_ref).strip() == "":
        return None
    ref = str(booking_ref).strip()

    def _lookup(c):
        c.execute("SELECT id FROM appointments WHERE booking_id = %s OR CAST(id AS VARCHAR) = %s ORDER BY id DESC LIMIT 1;", (ref, ref))
        row = c.fetchone()
        return row[0] if row else None
    return _with_cursor(_lookup, cur)


def compute_reschedule_settlement(amount_paid: Any, new_fee: Any) -> Dict[str, Decimal]:
    """
    Money movement when an appointment moves to a fee of `new_fee`:
      new_fee == paid -> nothing; new_fee < paid -> refund difference; new_fee > paid -> collect difference.
    """
    paid = to_money(amount_paid)
    fee = to_money(new_fee)
    difference = to_money(fee - paid)
    return {
        "amount_paid": paid,
        "new_fee": fee,
        "refund_due": -difference if difference < 0 else Decimal("0.00"),
        "additional_due": difference if difference > 0 else Decimal("0.00"),
    }


def refund_appointment(appointment_id: int, patient_id: int, amount: Any, reason: str,
                       conversation_code: Optional[str] = None) -> Dict[str, Any]:
    """
    Refunds `amount` for an appointment, allocated across its received payments (newest
    first) so it works when the appointment was paid in several parts (original fee plus
    a reschedule balance). Each part goes through process_refund (Razorpay or mock), linked to the
    original payment and the appointment. `pending` is True while Razorpay is still
    processing a part. Never refunds more than the net amount paid.
    """
    from services.payment_refund_service import process_refund

    requested = to_money(amount)
    if not appointment_id or requested <= 0:
        return {"success": False, "refunded": Decimal("0.00"), "references": [], "error": "NOTHING_TO_REFUND"}

    def _plan(c):
        payments = _received_payments(c, "appointment_id", int(appointment_id))
        refunded = _refunded_by_payment(c, [pid for pid, _ in payments])
        return [(pid, to_money(amt - refunded.get(pid, Decimal("0.00")))) for pid, amt in reversed(payments)]

    remaining = min(requested, get_appointment_amount_paid(appointment_id))
    references, refunded_total, errors, pending = [], Decimal("0.00"), [], False
    for payment_id, refundable in _with_cursor(_plan):
        if remaining <= 0:
            break
        part = min(remaining, refundable)
        if part <= 0:
            continue
        try:
            res = process_refund(
                patient_id=patient_id,
                refund_amount=float(part),
                refund_reason=reason,
                original_payment_id=payment_id,
                appointment_id=appointment_id,
                conversation_code=conversation_code,
            )
        except Exception as exc:  # recorded and reported to the caller, never silently dropped
            errors.append(f"payment {payment_id}: {exc}")
            continue
        if res.get("success"):
            references.append(res.get("refund_reference"))
            pending = pending or res.get("status") == "PENDING"
            refunded_total += part
            remaining -= part
        else:
            errors.append(f"payment {payment_id}: {res.get('error') or res}")

    return {
        "success": refunded_total > 0 and remaining <= 0,
        "refunded": to_money(refunded_total),
        "references": references,
        "pending": pending,
        "error": "; ".join(errors) or None,
    }
