"""
Refunds through the Razorpay refund API.

A refund is first saved as a PENDING row in `refunds`, in the same transaction as the decision
to refund, and only then sent to Razorpay. A crash or an API error therefore never loses it:
the background job (reconcile_refunds) sends it again.

No double refunds:
- AUTO refunds (a captured payment that cannot be used) are unique per Razorpay payment.
- Every request carries the refund reference as receipt and as X-Refund-Idempotency key.
- Before sending, the payment's refunds at Razorpay are read and a matching one is adopted.
- REQUESTED refunds never exceed what is left after done and pending refunds.

payments.payment_status: REFUND_PENDING while a refund that empties the payment is on its way,
then REFUNDED (or PARTIALLY_REFUNDED). A refund that Razorpay reports as failed is not sent
again: staff are alerted, and refunding it in the Razorpay dashboard closes the row.

Locks: the refunds row first, then the payments row. Logs and staff alerts hold ids and error
classes only, never amounts, names or phone numbers.
"""
import json
import logging
import random
import threading
from datetime import datetime
from decimal import Decimal

import psycopg2.extras

import db_config
from services import payment_gateway_service as pgs

logger = logging.getLogger(__name__)

GATEWAY = "razorpay"
AUTO, REQUESTED = "AUTO", "REQUESTED"                      # refunds.refund_kind
PENDING, SUCCESS, FAILED = "PENDING", "SUCCESS", "FAILED"  # refunds.status

REFUND_PENDING, REFUNDED, PARTIALLY_REFUNDED = "REFUND_PENDING", "REFUNDED", "PARTIALLY_REFUNDED"
REFUND_PAYMENT_STATUSES = (REFUND_PENDING, REFUNDED, PARTIALLY_REFUNDED)  # payments.payment_status

RECONCILE_BATCH_SIZE = 20
FIRST_ATTEMPT_DELAY_SECONDS = 60  # leaves the request that created the row time to send it
POLL_SECONDS = 15 * 60            # accepted by Razorpay, not processed yet (the webhook is usually first)
MAX_RETRY_SECONDS = 60 * 60
ALERT_AFTER_ATTEMPTS = 3

BOOKING_FAILED_REASON = "Appointment could not be booked after payment"
UNUSABLE_PAYMENT_REASON = "Captured payment could not be used"


class RefundNotPossibleError(Exception):
    """The refund was not created. `code` is machine readable, the message is safe to show to staff."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


# ─── Database helpers ──────────────────────────────────────────────────────────

def _run(fn):
    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            result = fn(cur)
        conn.commit()
        return result
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _lock_payment(cur, payment_id: int):
    cur.execute(
        """
        SELECT id, payment_reference, patient_id, appointment_id, bill_id, amount, currency,
               payment_status, gateway, gateway_payment_id, checkout_context
        FROM payments WHERE id = %s FOR UPDATE
        """,
        (payment_id,),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _refund_totals(cur, payment_id: int):
    """(done, pending) refund sums. A failed AUTO refund is still owed, so it stays pending."""
    cur.execute(
        """
        SELECT COALESCE(SUM(refund_amount) FILTER (WHERE UPPER(status) IN ('SUCCESS', 'COMPLETED')), 0) AS done,
               COALESCE(SUM(refund_amount) FILTER (
                   WHERE gateway = 'razorpay'
                     AND (status = 'PENDING' OR (status = 'FAILED' AND refund_kind = 'AUTO'))), 0) AS pending
        FROM refunds WHERE payment_id = %s
        """,
        (payment_id,),
    )
    row = cur.fetchone()
    return Decimal(str(row["done"])), Decimal(str(row["pending"]))


def payment_status_for(amount, done, pending) -> str:
    amount, done, pending = (Decimal(str(v)) for v in (amount, done, pending))
    if done >= amount:
        return REFUNDED
    if pending > 0 and done + pending >= amount:
        return REFUND_PENDING
    return PARTIALLY_REFUNDED if done > 0 else "SUCCESS"


def _sync_payment_status(cur, payment: dict) -> str:
    """Sets payment_status from the refunds of the (locked) payment."""
    done, pending = _refund_totals(cur, payment["id"])
    status = payment_status_for(payment["amount"], done, pending)
    cur.execute(
        "UPDATE payments SET payment_status = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
        (status, payment["id"]),
    )
    return status


def _context(payment: dict) -> dict:
    ctx = payment.get("checkout_context") or {}
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except ValueError:
            ctx = {}
    return ctx if isinstance(ctx, dict) else {}


def alert_staff(cur, patient_id, conversation_code, reason: str, details: str) -> None:
    """
    Adds an OPEN entry to the escalation list of the staff dashboard, in the caller's transaction,
    and logs it. An alert that cannot be saved is logged only: it must not stop the refund.
    """
    logger.error("RAZORPAY_STAFF_ALERT %s: %s", reason, details)
    cur.execute("SAVEPOINT staff_alert")
    try:
        cur.execute(
            """
            INSERT INTO escalations (conversation_id, patient_id, escalation_reason, patient_question,
                                     status, created_at, updated_at)
            VALUES ((SELECT id FROM conversations WHERE conversation_code = %s LIMIT 1), %s, %s, %s,
                    'OPEN', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (conversation_code, patient_id, reason[:255], details[:255]),
        )
    except Exception as e:
        cur.execute("ROLLBACK TO SAVEPOINT staff_alert")
        logger.error("Razorpay refund: staff alert could not be saved (%s)", type(e).__name__)


# ─── Creating refunds (no API call) ────────────────────────────────────────────

def _insert_refund(cur, payment: dict, amount, reason: str, kind: str, conversation_code,
                   appointment_id=None, bill_id=None):
    """Returns {refund_id, refund_reference}, or None when the payment already has its AUTO refund."""
    reference = f"REF{datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(100000, 999999)}"
    cur.execute(
        """
        INSERT INTO refunds (refund_reference, payment_id, patient_id, appointment_id, bill_id, refund_amount,
                             refund_reason, payment_method, status, gateway, gateway_payment_id, refund_kind,
                             conversation_code, attempts, next_attempt_at, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'RAZORPAY', 'PENDING', 'razorpay', %s, %s, %s, 0,
                CURRENT_TIMESTAMP + %s * INTERVAL '1 second', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT (gateway_payment_id) WHERE refund_kind = 'AUTO' DO NOTHING
        RETURNING refund_id, refund_reference
        """,
        (reference, payment["id"], payment["patient_id"], appointment_id, bill_id, amount, reason,
         payment["gateway_payment_id"], kind, conversation_code, FIRST_ATTEMPT_DELAY_SECONDS),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def open_auto_refund(cur, payment_id: int, reason: str, detail: str):
    """
    Saves the full refund of a captured payment and alerts staff, in the caller's transaction.
    Returns the refund_id to pass to submit_refund() after the commit, or None when there is
    nothing (more) to refund.
    """
    payment = _lock_payment(cur, payment_id)
    if not payment or payment["gateway"] != GATEWAY or payment["payment_status"] != "SUCCESS":
        return None
    code = _context(payment).get("conversation_code")
    if not payment["gateway_payment_id"]:
        alert_staff(cur, payment["patient_id"], code, "Payment without booking: refund manually",
                    f"Payment {payment_id}: {detail}. No Razorpay payment id is stored, so it cannot be "
                    "refunded automatically.")
        return None
    refund = _insert_refund(cur, payment, payment["amount"], reason, AUTO, code)
    if not refund:
        return None
    _sync_payment_status(cur, payment)
    alert_staff(cur, payment["patient_id"], code, "Payment without booking: automatic refund started",
                f"Payment {payment_id}: {detail}. Refund {refund['refund_reference']}.")
    return refund["refund_id"]


def open_extra_payment_refund(cur, original: dict, gateway_payment_id: str, amount_paise: int, detail: str):
    """
    A captured Razorpay payment that cannot be applied to its payments row (link already closed,
    paid twice, wrong amount). It gets its own payments row, so the original row stays as it is,
    and that row is refunded in full. Returns the refund_id, or None if it was handled before.
    `original` is the locked payments row, which serialises events of the same checkout.
    """
    if is_known_gateway_payment(cur, gateway_payment_id):
        return None
    ctx = _context(original)
    cur.execute(
        """
        INSERT INTO payments (payment_reference, patient_id, amount, currency, payment_method, payment_status,
                              gateway, gateway_payment_id, gateway_status, checkout_context,
                              payment_date, payer_type, created_at, updated_at)
        VALUES (%s, %s, %s, 'INR', 'RAZORPAY', 'SUCCESS', 'razorpay', %s, 'paid', %s::jsonb,
                CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        RETURNING id
        """,
        (f"PAYX-{gateway_payment_id}"[:50], original["patient_id"], Decimal(amount_paise) / 100, gateway_payment_id,
         json.dumps({"type": "UNUSABLE_PAYMENT", "original_payment_id": original["id"],
                     "conversation_code": ctx.get("conversation_code"), "language": ctx.get("language")})),
    )
    payment_id = cur.fetchone()["id"]
    return open_auto_refund(cur, payment_id, UNUSABLE_PAYMENT_REASON, f"{detail} (checkout payment {original['id']})")


def is_known_gateway_payment(cur, gateway_payment_id: str) -> bool:
    cur.execute("SELECT id FROM payments WHERE gateway_payment_id = %s LIMIT 1", (gateway_payment_id,))
    return cur.fetchone() is not None


def request_refund(payment_id: int, patient_id: int, amount, reason: str, appointment_id=None, bill_id=None,
                   conversation_code=None) -> dict:
    """
    A full or partial refund of a used payment (cancellation, reschedule). Saves it, sends it to
    Razorpay and returns the refund row plus `payment_status`. status PENDING means it is on its way.
    """
    amount = Decimal(str(amount)).quantize(Decimal("0.01"))

    def create(cur):
        payment = _lock_payment(cur, payment_id)
        if not payment:
            raise RefundNotPossibleError(f"Payment {payment_id} not found.", "ORIGINAL_PAYMENT_NOT_FOUND")
        if payment["patient_id"] and payment["patient_id"] != patient_id:
            raise RefundNotPossibleError(f"Payment {payment_id} belongs to another patient.", "PATIENT_MISMATCH")
        if payment["gateway"] != GATEWAY or not payment["gateway_payment_id"]:
            raise RefundNotPossibleError(f"Payment {payment_id} was not paid through Razorpay. Refund it at the "
                                         "billing desk.", "NOT_A_RAZORPAY_PAYMENT")
        if payment["payment_status"] not in ("SUCCESS", PARTIALLY_REFUNDED):
            raise RefundNotPossibleError(f"Payment {payment_id} has nothing left to refund.", "ALREADY_FULLY_REFUNDED")
        done, pending = _refund_totals(cur, payment_id)
        if amount <= 0 or amount > Decimal(str(payment["amount"])) - done - pending:
            raise RefundNotPossibleError(f"The refund is more than what is left of payment {payment_id}.",
                                         "REFUND_EXCEEDS_LIMIT")
        refund = _insert_refund(cur, payment, amount, reason, REQUESTED, conversation_code,
                                appointment_id or payment["appointment_id"], bill_id or payment["bill_id"])
        _sync_payment_status(cur, payment)
        return refund["refund_id"]

    refund_id = _run(create)
    # The caller words its own reply, so a result known right away is not messaged as well.
    submit_refund(refund_id, notify=False)
    return get_refund(refund_id)


def get_refund(refund_id: int) -> dict:
    def read(cur):
        cur.execute(
            """
            SELECT r.refund_id, r.refund_reference, r.status, r.gateway_refund_id, r.payment_id, p.payment_status
            FROM refunds r LEFT JOIN payments p ON p.id = r.payment_id WHERE r.refund_id = %s
            """,
            (refund_id,),
        )
        return dict(cur.fetchone())
    return _run(read)


# ─── Razorpay API ──────────────────────────────────────────────────────────────

def _find_at_razorpay(client, refund: dict, paise: int):
    """A refund Razorpay already has for this row: sent before a crash or timeout, or (AUTO only)
    made by staff in the Razorpay dashboard."""
    listed = client.payment.fetch_multiple_refund(refund["gateway_payment_id"], {"count": 100})
    items = [i for i in (listed or {}).get("items") or [] if isinstance(i, dict) and i.get("status") != "failed"]
    for item in items:
        if item.get("receipt") == refund["refund_reference"]:
            return item
    if refund["refund_kind"] == AUTO:
        return next((i for i in items if i.get("amount") == paise), None)
    return None


def _send(refund: dict) -> dict:
    """The refund's Razorpay entity: fetched when known, otherwise found or created."""
    client = pgs._get_client()
    paise = pgs.rupees_to_paise(refund["refund_amount"])
    if refund["gateway_refund_id"]:
        entity = client.refund.fetch(refund["gateway_refund_id"])
    else:
        entity = _find_at_razorpay(client, refund, paise) or client.payment.refund(
            refund["gateway_payment_id"],
            {"amount": paise, "receipt": refund["refund_reference"],
             "notes": {"refund_reference": refund["refund_reference"], "payment_id": str(refund["payment_id"])}},
            headers={"X-Refund-Idempotency": refund["refund_reference"]},
        )
    if not (isinstance(entity, dict) and isinstance(entity.get("id"), str) and entity.get("amount") == paise
            and entity.get("payment_id") == refund["gateway_payment_id"]):
        raise pgs.RazorpayGatewayError("Razorpay returned an unusable refund.")
    return entity


_REFUND_COLUMNS = """refund_id, refund_reference, payment_id, patient_id, appointment_id, bill_id, refund_amount,
       refund_reason, status, gateway_payment_id, gateway_refund_id, refund_kind, conversation_code, attempts"""


def submit_refund(refund_id: int, notify: bool = True) -> str:
    """
    Sends a PENDING refund to Razorpay, or asks for its status if it was sent before. Safe to call
    at any time and from several threads: the row is locked during the API call, and a second
    caller leaves at once. Returns refunds.status, or 'BUSY'. API errors are recorded, not raised.
    """
    if not pgs.is_razorpay_enabled():
        return PENDING

    def work(cur):
        cur.execute(f"SELECT {_REFUND_COLUMNS} FROM refunds "
                    "WHERE refund_id = %s AND gateway = 'razorpay' FOR UPDATE SKIP LOCKED", (refund_id,))
        row = cur.fetchone()
        if not row:
            return "BUSY", None
        refund = dict(row)
        if refund["status"] != PENDING:
            return refund["status"], None
        try:
            entity = _send(refund)
        except Exception as e:
            _record_error(cur, refund, type(e).__name__)
            return PENDING, None
        status = _apply_entity(cur, refund, entity)
        return status, refund if status == SUCCESS else None

    status, finished = _run(work)
    logger.info("Razorpay refund %s -> %s", refund_id, status)
    if finished and notify:
        notify_refund_processed(finished)
    return status


def _record_error(cur, refund: dict, error: str) -> None:
    attempts = (refund["attempts"] or 0) + 1
    delay = min(60 * 2 ** min(attempts - 1, 10), MAX_RETRY_SECONDS)
    cur.execute(
        """
        UPDATE refunds SET attempts = %s, last_error = %s,
               next_attempt_at = CURRENT_TIMESTAMP + %s * INTERVAL '1 second', updated_at = CURRENT_TIMESTAMP
        WHERE refund_id = %s
        """,
        (attempts, error[:200], delay, refund["refund_id"]),
    )
    logger.warning("Razorpay refund %s: attempt %s failed (%s); will retry", refund["refund_id"], attempts, error)
    if attempts == ALERT_AFTER_ATTEMPTS:
        alert_staff(cur, refund["patient_id"], refund["conversation_code"], "Razorpay refund is delayed",
                    f"Refund {refund['refund_reference']} of payment {refund['payment_id']} could not be sent "
                    f"({error}). It is retried automatically: check the Razorpay account.")


def _apply_entity(cur, refund: dict, entity: dict) -> str:
    """Writes Razorpay's view of the refund to the (locked) refunds row and its payment."""
    gateway_status = str(entity.get("status") or "pending")[:30]
    status = {"processed": SUCCESS, "failed": FAILED}.get(gateway_status, PENDING)
    cur.execute(
        """
        UPDATE refunds
        SET gateway_refund_id = %s, gateway_status = %s, status = %s, last_error = NULL,
            refund_date = CASE WHEN %s = 'SUCCESS' THEN CURRENT_TIMESTAMP ELSE refund_date END,
            next_attempt_at = CURRENT_TIMESTAMP + %s * INTERVAL '1 second', updated_at = CURRENT_TIMESTAMP
        WHERE refund_id = %s
        """,
        (entity["id"], gateway_status, status, status, POLL_SECONDS, refund["refund_id"]),
    )
    if status == PENDING:
        return status

    payment = _lock_payment(cur, refund["payment_id"]) if refund["payment_id"] else None
    if status == SUCCESS and payment:
        # Same linked entry the mock refund writes, for reports that read `payments` only.
        cur.execute(
            """
            INSERT INTO payments (payment_reference, patient_id, appointment_id, bill_id, amount, currency,
                                  payment_method, payment_status, transaction_reference, payment_date,
                                  payer_type, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, 'INR', 'RAZORPAY', 'REFUNDED', %s, CURRENT_TIMESTAMP,
                    'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (refund["refund_reference"], refund["patient_id"], refund["appointment_id"], refund["bill_id"],
             refund["refund_amount"], f"REFUND-{payment['payment_reference']}"[:50]),
        )
    if payment:
        _sync_payment_status(cur, payment)
    if status == SUCCESS and refund["bill_id"]:
        _sync_bill_status(cur, refund["bill_id"])
    if status == FAILED:
        alert_staff(cur, refund["patient_id"], refund["conversation_code"], "Razorpay refund FAILED: refund manually",
                    f"Refund {refund['refund_reference']} of payment {refund['payment_id']} failed at Razorpay. "
                    "Refund it in the Razorpay dashboard and tell the patient.")
    return status


def _sync_bill_status(cur, bill_id: int) -> None:
    from services.appointment_payments import get_bill_amount_paid, to_money
    # get_bill_amount_paid reads rows by position, so it needs a plain cursor.
    with cur.connection.cursor() as plain:
        paid = get_bill_amount_paid(bill_id, cur=plain)
        plain.execute("SELECT net_amount FROM bills WHERE bill_id = %s", (bill_id,))
        row = plain.fetchone()
        net = to_money(row[0]) if row else Decimal("0")
        status = "Settled" if paid >= net else ("Partially Paid" if paid > 0 else "Pending")
        plain.execute("UPDATE bills SET bill_status = %s WHERE bill_id = %s", (status, bill_id))


# ─── Webhook events ────────────────────────────────────────────────────────────

def apply_refund_event(cur, entity: dict):
    """
    refund.processed / refund.failed, inside the webhook transaction.
    Returns (payment_id, result, note, refund to announce or None).
    """
    refund_id, pay_id = entity.get("id"), entity.get("payment_id")
    if not (isinstance(refund_id, str) and isinstance(pay_id, str) and type(entity.get("amount")) is int):
        return None, "ignored", "refund event without usable ids", None
    # By Razorpay refund id, else by our receipt, else the refund staff made in the dashboard for
    # one that failed or (AUTO) was not sent yet.
    cur.execute(
        f"""
        SELECT {_REFUND_COLUMNS} FROM refunds
        WHERE gateway = 'razorpay' AND gateway_payment_id = %s
          AND (gateway_refund_id = %s OR refund_reference = %s
               OR status = 'FAILED'
               OR (refund_kind = 'AUTO' AND status = 'PENDING' AND gateway_refund_id IS NULL))
        ORDER BY (gateway_refund_id IS NOT DISTINCT FROM %s) DESC, (refund_reference = %s) DESC
        LIMIT 1 FOR UPDATE
        """,
        (pay_id, refund_id, str(entity.get("receipt")), refund_id, str(entity.get("receipt"))),
    )
    row = cur.fetchone()
    if not row:
        return None, "ignored", "no refund matches the gateway ids", None
    refund = dict(row)
    if refund["status"] == SUCCESS:
        if entity.get("status") == "failed" and refund["gateway_refund_id"] == refund_id:
            alert_staff(cur, refund["patient_id"], refund["conversation_code"], "Check a Razorpay refund",
                        f"Refund {refund['refund_reference']} is recorded as processed, but Razorpay now reports "
                        "it as failed.")
            return refund["payment_id"], "needs_review", "refund failed after it was processed", None
        return refund["payment_id"], "ignored", "refund already processed", None
    if entity["amount"] != pgs.rupees_to_paise(refund["refund_amount"]):
        return refund["payment_id"], "needs_review", "refund amount mismatch", None
    if entity.get("status") not in ("processed", "failed"):
        return refund["payment_id"], "ignored", "refund is not final yet", None
    if entity["status"] == "failed" and refund["status"] == FAILED:
        return refund["payment_id"], "ignored", "refund already recorded as failed", None
    status = _apply_entity(cur, refund, entity)
    return refund["payment_id"], "processed", f"refund marked {status}", refund if status == SUCCESS else None


# ─── Messages to the patient ───────────────────────────────────────────────────

def _notify(refund: dict, text: str) -> None:
    from services import razorpay_booking_service
    razorpay_booking_service.notify_patient(refund["payment_id"], refund["conversation_code"], text)


def notify_refund_processed(refund: dict) -> None:
    """Never raises."""
    try:
        from services.appointment_payments import format_inr
        _notify(refund, f"✅ Your refund of {format_inr(refund['refund_amount'])} has been processed. Your bank may "
                        f"take a few working days to show it.\nRefund Ref: {refund['refund_reference']}")
    except Exception as e:
        logger.warning("Razorpay refund %s: patient message failed (%s)", refund["refund_id"], type(e).__name__)


def notify_refund_processed_in_background(refund: dict) -> None:
    threading.Thread(target=notify_refund_processed, args=(refund,), daemon=True,
                     name=f"razorpay-refund-message-{refund['refund_id']}").start()


def refund_unusable_payment(refund_id: int) -> None:
    """After the webhook commit: tells the patient, then sends the refund. Never raises."""
    try:
        def read(cur):
            cur.execute(f"SELECT {_REFUND_COLUMNS} FROM refunds WHERE refund_id = %s", (refund_id,))
            return dict(cur.fetchone())
        refund = _run(read)
        from services.appointment_payments import format_inr
        _notify(refund, f"We received a payment of {format_inr(refund['refund_amount'])} that could not be used for a "
                        "booking (the payment link was already closed or paid). A full refund has been started.\n"
                        f"Refund Ref: {refund['refund_reference']}")
    except Exception as e:
        logger.warning("Razorpay refund %s: patient message failed (%s)", refund_id, type(e).__name__)
    try:
        submit_refund(refund_id)
    except Exception as e:
        logger.error("Razorpay refund %s raised %s; the reconcile job will retry", refund_id, type(e).__name__)


def refund_unusable_payment_in_background(refund_id: int) -> None:
    threading.Thread(target=refund_unusable_payment, args=(refund_id,), daemon=True,
                     name=f"razorpay-refund-{refund_id}").start()


# ─── Reconcile ─────────────────────────────────────────────────────────────────

def _open_missing_refunds(limit: int) -> None:
    """Paid checkouts whose booking failed for good but that have no refund row."""
    from services.razorpay_booking_service import MAX_BOOKING_ATTEMPTS, NEW_APPOINTMENT

    def find(cur):
        cur.execute(
            """
            SELECT p.id FROM payments p
            WHERE p.gateway = 'razorpay' AND p.payment_status = 'SUCCESS' AND p.appointment_id IS NULL
              AND p.gateway_payment_id IS NOT NULL
              AND (p.booking_status = 'FAILED' OR COALESCE(p.booking_attempts, 0) >= %s)
              AND p.checkout_context ->> 'type' = %s
              AND NOT EXISTS (SELECT 1 FROM refunds r WHERE r.payment_id = p.id)
            ORDER BY p.id LIMIT %s
            """,
            (MAX_BOOKING_ATTEMPTS, NEW_APPOINTMENT, limit),
        )
        return [r["id"] for r in cur.fetchall()]

    for payment_id in _run(find):
        try:
            _run(lambda cur: open_auto_refund(cur, payment_id, BOOKING_FAILED_REASON, "booking failed earlier"))
        except Exception as e:
            logger.error("Razorpay refund: payment %s could not be queued (%s)", payment_id, type(e).__name__)


def reconcile_refunds(limit: int = RECONCILE_BATCH_SIZE) -> dict:
    """Queues missing refunds and sends or checks every PENDING one that is due. Safe to run at any time."""
    if not pgs.is_razorpay_enabled():
        return {"checked": 0, "results": {}}
    _open_missing_refunds(limit)

    def due(cur):
        cur.execute(
            """
            SELECT refund_id FROM refunds
            WHERE gateway = 'razorpay' AND status = 'PENDING' AND next_attempt_at <= CURRENT_TIMESTAMP
            ORDER BY next_attempt_at LIMIT %s
            """,
            (limit,),
        )
        return [r["refund_id"] for r in cur.fetchall()]

    results = {}
    for refund_id in _run(due):
        try:
            results[refund_id] = submit_refund(refund_id)
        except Exception as e:
            logger.error("Razorpay refund %s raised %s", refund_id, type(e).__name__)
            results[refund_id] = "ERROR"
    return {"checked": len(results), "results": results}
