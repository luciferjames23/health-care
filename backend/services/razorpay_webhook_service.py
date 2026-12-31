"""
Razorpay webhook processing (Test Mode).

Verifies the signature, records each event once in razorpay_webhook_events and applies it
to the matching `payments` row. The event row and the payment change share one transaction:
if processing fails, both roll back and Razorpay's retry starts from scratch.

The appointment is booked after the commit: see on_payment_confirmed().

A captured payment that cannot be applied to its row (link already closed, paid twice, wrong
amount) is refunded in full: see razorpay_refund_service.open_extra_payment_refund().

Security: the secret, signature, payload and customer details are never logged or stored.
"""
import hashlib
import hmac
import logging
import threading

import psycopg2.extras

import db_config
from config.config import Config
from services import razorpay_refund_service as refunds
from services.payment_gateway_service import MIN_AMOUNT_PAISE, InvalidPaymentAmountError, rupees_to_paise

logger = logging.getLogger(__name__)

PROCESSED = "processed"
DUPLICATE = "duplicate"
IGNORED = "ignored"
NEEDS_REVIEW = "needs_review"

SUCCESS_EVENTS = {"payment_link.paid", "payment.captured", "order.paid"}
FAILURE_EVENTS = {"payment.failed"}
REFUND_EVENTS = {"refund.processed", "refund.failed"}
LINK_STATUS_EVENTS = {
    "payment_link.expired": "link_expired",
    "payment_link.cancelled": "link_cancelled",
}
CLOSED_LINK_STATUSES = set(LINK_STATUS_EVENTS.values())

MAX_EVENT_ID_LENGTH = 128
MAX_GATEWAY_ID_LENGTH = 64


class WebhookNotConfiguredError(Exception):
    """RAZORPAY_WEBHOOK_SECRET is not set."""


def _book_paid_payment(payment_id: int) -> None:
    try:
        from services import razorpay_booking_service
        razorpay_booking_service.on_payment_confirmed(payment_id)
    except Exception as e:
        logger.error("Booking after payment %s failed (%s); the reconcile job will retry", payment_id, type(e).__name__)


def on_payment_confirmed(payment_id: int) -> None:
    """
    Called once, after the SUCCESS update is committed: books the appointment saved with the
    payment (razorpay_booking_service.on_payment_confirmed).

    Runs in a background thread so the webhook answers Razorpay quickly (booking and the
    WhatsApp message can take several seconds). Razorpay will not send the event again, so
    if this thread fails or the process stops, reconcile_paid_unbooked_payments() books it.
    """
    logger.info("Payment %s confirmed; booking started", payment_id)
    threading.Thread(target=_book_paid_payment, args=(payment_id,), daemon=True,
                     name=f"razorpay-booking-{payment_id}").start()


# ─── Signature ─────────────────────────────────────────────────────────────────

def verify_signature(raw_body: bytes, signature: str) -> bool:
    """True when signature is the hex HMAC-SHA256 of the raw body."""
    secret = (Config.RAZORPAY_WEBHOOK_SECRET or "").strip()
    if not secret:
        raise WebhookNotConfiguredError("RAZORPAY_WEBHOOK_SECRET is not configured.")
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    # Compared as bytes: compare_digest raises TypeError on non-ASCII strings.
    return hmac.compare_digest(expected.encode("utf-8"), (signature or "").encode("utf-8"))


def event_key(event_id: str, raw_body: bytes) -> str:
    """The idempotency key: Razorpay's event id, or a hash of the body if it is unusable."""
    event_id = (event_id or "").strip()
    if event_id and len(event_id) <= MAX_EVENT_ID_LENGTH:
        return event_id
    return "sha256:" + hashlib.sha256(raw_body).hexdigest()


# ─── Payload ───────────────────────────────────────────────────────────────────

def _entity(payload: dict, name: str) -> dict:
    node = payload.get("payload")
    for key in (name, "entity"):
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def _gateway_id(value):
    return value if isinstance(value, str) and 0 < len(value) <= MAX_GATEWAY_ID_LENGTH else None


def _parse(payload: dict) -> dict:
    """Only the fields that are needed; customer details are never read."""
    link, order, payment = (_entity(payload, n) for n in ("payment_link", "order", "payment"))
    event_type = payload.get("event")
    amount = payment.get("amount")
    notes = payment.get("notes")
    return {
        "type": event_type[:64] if isinstance(event_type, str) else None,
        "link_id": _gateway_id(link.get("id")),
        "order_id": _gateway_id(order.get("id")) or _gateway_id(payment.get("order_id")),
        "payment_id": _gateway_id(payment.get("id")),
        "amount": amount if type(amount) is int else None,
        "currency": payment.get("currency"),
        "has_order": bool(order),
        # Our payments.id, as sent to Razorpay when the link or order was created.
        "link_reference": link.get("reference_id"),
        "order_reference": order.get("receipt"),
        "notes_reference": notes.get("payment_id") if isinstance(notes, dict) else None,
    }


# ─── Database ──────────────────────────────────────────────────────────────────

def _claim_event(cur, event_id: str, event: dict) -> bool:
    """Insert the event; False if it is already recorded. A concurrent delivery of the same
    event waits here until the first one commits (duplicate) or rolls back (takes over)."""
    cur.execute(
        """
        INSERT INTO razorpay_webhook_events
            (event_id, event_type, gateway_link_id, gateway_order_id, gateway_payment_id,
             amount_paise, result, note)
        VALUES (%s, %s, %s, %s, %s, %s, 'needs_review', 'processing not finished')
        ON CONFLICT (event_id) DO NOTHING
        """,
        (event_id, event["type"], event["link_id"], event["order_id"], event["payment_id"], event["amount"]),
    )
    return cur.rowcount == 1


def _finish_event(cur, event_id: str, payment_id, result: str, note: str) -> None:
    cur.execute(
        "UPDATE razorpay_webhook_events SET payment_id = %s, result = %s, note = %s WHERE event_id = %s",
        (payment_id, result, note, event_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError("Webhook event row is missing.")


def _lock_payment(cur, event: dict):
    """Find and lock the payments row. Returns (row, matched_by) or (None, None)."""
    for column, value in (("gateway_link_id", event["link_id"]), ("gateway_order_id", event["order_id"])):
        if not value:
            continue
        cur.execute(
            f"""
            SELECT id, patient_id, amount, currency, payment_status, gateway_status, gateway_payment_id,
                   checkout_context
            FROM payments WHERE {column} = %s FOR UPDATE
            """,
            (value,),
        )
        row = cur.fetchone()
        if row:
            return dict(row), column
    return None, None


def _mark_paid(cur, payment_id: int, gateway_payment_id: str) -> None:
    cur.execute(
        """
        UPDATE payments
        SET payment_status = 'SUCCESS', gateway_status = 'paid', gateway_payment_id = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND payment_status = 'PENDING'
        """,
        (gateway_payment_id, payment_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError("Payment row could not be updated.")


def _set_gateway_status(cur, payment_id: int, gateway_status: str) -> None:
    cur.execute(
        """
        UPDATE payments SET gateway_status = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND payment_status = 'PENDING'
        """,
        (gateway_status, payment_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError("Payment row could not be updated.")


# ─── Event handling ────────────────────────────────────────────────────────────

def _reference_matches(event: dict, matched_by: str, payment_id: int) -> bool:
    expected = str(payment_id)
    if matched_by == "gateway_link_id":
        return str(event["link_reference"]) == expected
    if event["has_order"]:
        return str(event["order_reference"]) == expected
    # Payment-only events carry no reference_id or receipt. The row was found by order id;
    # the notes can only veto that match, never make one.
    return event["notes_reference"] in (None, "") or str(event["notes_reference"]) == expected


def _unusable(cur, event: dict, row: dict, note: str, after: list):
    """A captured payment that the row cannot take: refund it, or alert staff if that is not possible."""
    if event["payment_id"] and event["currency"] == "INR" and (event["amount"] or 0) >= MIN_AMOUNT_PAISE:
        refund_id = refunds.open_extra_payment_refund(cur, row, event["payment_id"], event["amount"], note)
        if refund_id:
            after.append(lambda: refunds.refund_unusable_payment_in_background(refund_id))
            note += "; automatic refund started"
    else:
        refunds.alert_staff(cur, row["patient_id"], None, "Check a Razorpay payment",
                            f"Payment {row['id']}: {note}. It could not be refunded automatically.")
    return NEEDS_REVIEW, note


def _apply_success(cur, event: dict, row: dict, after: list):
    status = row["payment_status"]
    if event["payment_id"]:
        if event["payment_id"] == row["gateway_payment_id"]:
            if status == "SUCCESS":
                return IGNORED, "repeat of already recorded payment"
            if status in refunds.REFUND_PAYMENT_STATUSES:
                return IGNORED, f"late event: the payment is already {status}"
        elif refunds.is_known_gateway_payment(cur, event["payment_id"]):
            return IGNORED, "repeat of a payment that is already being refunded"
    if status == "SUCCESS":
        return _unusable(cur, event, row, "second payment for an already paid row", after)
    if status != "PENDING":
        return _unusable(cur, event, row, f"payment received but the row is {status}", after)
    if row["gateway_status"] in CLOSED_LINK_STATUSES:
        return _unusable(cur, event, row, f"payment received but the row is {row['gateway_status']}", after)
    if not event["payment_id"]:
        return _unusable(cur, event, row, "no gateway payment id in the event", after)

    try:
        expected = rupees_to_paise(row["amount"])
    except InvalidPaymentAmountError:
        return _unusable(cur, event, row, "the payment row has no valid amount", after)
    if event["currency"] != (row["currency"] or "INR").upper():
        return _unusable(cur, event, row, "currency mismatch", after)
    if event["amount"] != expected:
        return _unusable(cur, event, row, "amount mismatch", after)

    _mark_paid(cur, row["id"], event["payment_id"])
    after.append(lambda: on_payment_confirmed(row["id"]))
    return PROCESSED, "payment marked SUCCESS"


def _apply_pending_status(cur, row: dict, gateway_status: str):
    """Failure and link-status events: gateway_status only, and only while PENDING."""
    if row["payment_status"] != "PENDING":
        return IGNORED, f"no change: the row is {row['payment_status']}"
    if row["gateway_status"] in CLOSED_LINK_STATUSES:
        return IGNORED, f"no change: already {row['gateway_status']}"
    _set_gateway_status(cur, row["id"], gateway_status)
    return PROCESSED, f"gateway_status set to {gateway_status}"


def _apply(cur, event: dict, payload: dict, after: list):
    """Apply the event. Returns (payments.id or None, result, note). Functions added to `after`
    run once the transaction is committed."""
    event_type = event["type"]
    if event_type in REFUND_EVENTS:
        payment_id, result, note, finished = refunds.apply_refund_event(cur, _entity(payload, "refund"))
        if finished:
            after.append(lambda: refunds.notify_refund_processed_in_background(finished))
        return payment_id, result, note
    if event_type not in SUCCESS_EVENTS | FAILURE_EVENTS | LINK_STATUS_EVENTS.keys():
        return None, IGNORED, "event type not handled"

    row, matched_by = _lock_payment(cur, event)
    if not row:
        return None, IGNORED, "no payment matches the gateway ids"
    if not _reference_matches(event, matched_by, row["id"]):
        if event_type in SUCCESS_EVENTS:
            # Whose payment this is cannot be trusted, so it is not refunded automatically.
            refunds.alert_staff(cur, None, None, "Check a Razorpay payment",
                                f"Payment {row['id']}: a captured payment does not match its reference.")
        return row["id"], NEEDS_REVIEW, "reference does not match the payment found by gateway id"

    if event_type in SUCCESS_EVENTS:
        result, note = _apply_success(cur, event, row, after)
    else:
        result, note = _apply_pending_status(cur, row, LINK_STATUS_EVENTS.get(event_type, "failed"))
    return row["id"], result, note


def process_event(event_id: str, payload: dict) -> str:
    """
    Process a verified event and return its result. Any exception means nothing was saved
    (neither the event nor the payment change), so the event can be delivered again.
    """
    event = _parse(payload)
    after = []
    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if not _claim_event(cur, event_id, event):
                conn.rollback()
                logger.info("Razorpay webhook: duplicate event ignored")
                return DUPLICATE
            payment_id, result, note = _apply(cur, event, payload, after)
            _finish_event(cur, event_id, payment_id, result, note)
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()

    level = logging.WARNING if result == NEEDS_REVIEW else logging.INFO
    logger.log(level, "Razorpay webhook: payment=%s result=%s (%s)", payment_id, result, note)

    for action in after:
        try:
            action()
        except Exception as e:
            # The event is committed; a 500 would only make Razorpay resend a duplicate.
            logger.error("Follow-up failed for payment %s (%s)", payment_id, type(e).__name__)
    return result
