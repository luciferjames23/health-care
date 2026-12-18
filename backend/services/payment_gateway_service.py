"""
Razorpay payment-order layer (Test Mode).

Creates a Razorpay order for an existing PENDING row in `payments` and records the
gateway reference on that row. It does not send payment links, verify webhooks or
change payment_status: those belong to later steps.

Security: keys, full gateway responses, phone numbers and medical details are never
logged or sent to Razorpay. Order notes carry only internal references.
"""
import logging
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

import psycopg2.extras

import db_config
from config.config import Config
from services.razorpay_client import RazorpayConfigError, get_razorpay_client

logger = logging.getLogger(__name__)

GATEWAY_NAME = "razorpay"
MIN_AMOUNT_PAISE = 100  # Razorpay minimum order amount is INR 1.00


# ─── Exceptions ────────────────────────────────────────────────────────────────

class PaymentGatewayError(Exception):
    """Base class for payment gateway errors. Messages are safe to return to clients."""


class PaymentGatewayDisabledError(PaymentGatewayError):
    """PAYMENT_MODE is not 'razorpay'."""


class PaymentGatewayConfigError(PaymentGatewayError):
    """Razorpay keys are missing/invalid, or the SDK is not installed."""


class PaymentNotFoundError(PaymentGatewayError):
    pass


class PaymentNotPendingError(PaymentGatewayError):
    pass


class InvalidPaymentAmountError(PaymentGatewayError):
    pass


class RazorpayGatewayError(PaymentGatewayError):
    """The Razorpay API call failed or returned an unusable response."""


# ─── Helpers ───────────────────────────────────────────────────────────────────

def is_razorpay_enabled() -> bool:
    return (Config.PAYMENT_MODE or "mock").strip().lower() == GATEWAY_NAME


def rupees_to_paise(amount) -> int:
    """Convert a rupee amount (NUMERIC/Decimal/str) to integer paise without float error."""
    if amount is None:
        raise InvalidPaymentAmountError("Payment has no amount.")
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, ValueError) as e:
        raise InvalidPaymentAmountError("Payment amount is not a valid number.") from e
    paise = int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if paise < MIN_AMOUNT_PAISE:
        raise InvalidPaymentAmountError("Payment amount must be at least INR 1.00.")
    return paise


def _get_client():
    try:
        client = get_razorpay_client()
    except RazorpayConfigError as e:
        # RazorpayConfigError messages name missing variables only, never values.
        raise PaymentGatewayConfigError(str(e)) from e
    if not (Config.RAZORPAY_KEY_ID or "").strip().startswith("rzp_test_"):
        raise PaymentGatewayConfigError("Only Razorpay Test Mode keys (rzp_test_...) are allowed.")
    return client


_PAYMENT_COLUMNS = """
    p.id, p.payment_reference, p.patient_id, p.appointment_id, p.bill_id,
    p.amount, p.currency, p.payment_status,
    p.gateway, p.gateway_order_id, p.gateway_payment_id, p.gateway_status,
    a.booking_id, pt.patient_code
"""


def _fetch_payment(cur, payment_id: int, for_update: bool = False):
    # FOR UPDATE OF p locks only the payment row, so concurrent calls for the same
    # payment serialize and cannot create two Razorpay orders.
    cur.execute(
        f"""
        SELECT {_PAYMENT_COLUMNS}
        FROM payments p
        LEFT JOIN appointments a ON a.id = p.appointment_id
        LEFT JOIN patients pt ON pt.id = p.patient_id
        WHERE p.id = %s
        {"FOR UPDATE OF p" if for_update else ""}
        """,
        (payment_id,),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _save_gateway_order(cur, payment_id: int, order_id: str) -> None:
    cur.execute(
        """
        UPDATE payments
        SET gateway = %s, gateway_order_id = %s, gateway_status = 'created',
            updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND gateway_order_id IS NULL
        """,
        (GATEWAY_NAME, order_id, payment_id),
    )
    if cur.rowcount != 1:
        raise RazorpayGatewayError("Payment row changed while the order was being created.")


def _order_result(row: dict, created: bool, amount_paise: int = None) -> dict:
    result = {
        "payment_id": row["id"],
        "payment_reference": row.get("payment_reference"),
        "payment_status": row.get("payment_status"),
        "gateway": row.get("gateway") or GATEWAY_NAME,
        "gateway_order_id": row["gateway_order_id"],
        "gateway_status": row.get("gateway_status"),
        "currency": (row.get("currency") or "INR").upper(),
        "created": created,
    }
    if amount_paise is None:
        try:
            amount_paise = rupees_to_paise(row.get("amount"))
        except InvalidPaymentAmountError:
            amount_paise = None
    result["amount_paise"] = amount_paise
    return result


# ─── Public API ────────────────────────────────────────────────────────────────

def create_order_for_payment(payment_id: int) -> dict:
    """
    Create (or return the existing) Razorpay order for a PENDING payment.

    Idempotent: if the row already has a gateway_order_id, that order is returned and
    Razorpay is not called. The amount always comes from the database.
    """
    if not is_razorpay_enabled():
        raise PaymentGatewayDisabledError("Razorpay payments are disabled (PAYMENT_MODE is not 'razorpay').")

    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            row = _fetch_payment(cur, payment_id, for_update=True)
            if not row:
                raise PaymentNotFoundError(f"Payment {payment_id} not found.")

            if row.get("gateway_order_id"):
                conn.rollback()  # release the row lock; nothing changed
                return _order_result(row, created=False)

            status = str(row.get("payment_status") or "").upper()
            if status != "PENDING":
                raise PaymentNotPendingError(
                    f"Payment {payment_id} is {status or 'without status'}; only PENDING payments can be paid online."
                )

            amount_paise = rupees_to_paise(row.get("amount"))
            currency = (row.get("currency") or "INR").upper()

            notes = {"payment_id": str(row["id"])}
            for key in ("payment_reference", "booking_id", "patient_code", "bill_id"):
                if row.get(key) not in (None, ""):
                    notes[key] = str(row[key])[:256]

            client = _get_client()
            try:
                order = client.order.create(data={
                    "amount": amount_paise,
                    "currency": currency,
                    "receipt": str(row["id"]),
                    "notes": notes,
                })
            except Exception as e:  # razorpay.errors.*, requests errors, etc.
                logger.warning("Razorpay order creation failed for payment %s (%s)", payment_id, type(e).__name__)
                raise RazorpayGatewayError(
                    f"Razorpay order creation failed ({type(e).__name__})."
                ) from None

            order_id = order.get("id") if isinstance(order, dict) else None
            if not order_id:
                logger.warning("Razorpay returned no order id for payment %s", payment_id)
                raise RazorpayGatewayError("Razorpay returned an unexpected response (no order id).")

            try:
                _save_gateway_order(cur, payment_id, order_id)
                conn.commit()
            except Exception:
                conn.rollback()
                # Order id is not a secret; logging it lets an orphaned test order be traced.
                logger.error("Created Razorpay order %s but could not save it to payment %s", order_id, payment_id)
                raise

            logger.info("Razorpay order %s created for payment %s", order_id, payment_id)
            row.update(gateway=GATEWAY_NAME, gateway_order_id=order_id, gateway_status="created")
            return _order_result(row, created=True, amount_paise=amount_paise)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def get_payment_status(payment_id: int, refresh: bool = False) -> dict:
    """
    Return the stored payment and gateway status. With refresh=True and an existing
    order, also fetch the order from Razorpay (read-only: the DB is not updated).
    """
    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            row = _fetch_payment(cur, payment_id)
    finally:
        conn.close()

    if not row:
        raise PaymentNotFoundError(f"Payment {payment_id} not found.")

    result = {
        "payment_id": row["id"],
        "payment_reference": row.get("payment_reference"),
        "payment_status": row.get("payment_status"),
        "gateway": row.get("gateway"),
        "gateway_order_id": row.get("gateway_order_id"),
        "gateway_payment_id": row.get("gateway_payment_id"),
        "gateway_status": row.get("gateway_status"),
    }

    if refresh and row.get("gateway_order_id") and row.get("gateway") == GATEWAY_NAME:
        client = _get_client()
        try:
            order = client.order.fetch(row["gateway_order_id"])
        except Exception as e:
            logger.warning("Razorpay order fetch failed for payment %s (%s)", payment_id, type(e).__name__)
            raise RazorpayGatewayError(f"Razorpay order fetch failed ({type(e).__name__}).") from None
        order = order if isinstance(order, dict) else {}
        result["gateway_order"] = {
            k: order.get(k) for k in ("id", "status", "amount", "amount_paid", "amount_due", "currency", "attempts")
        }

    return result
