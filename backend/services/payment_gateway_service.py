"""
Razorpay payment layer (Test Mode).

Creates a Razorpay order or Payment Link for an existing PENDING row in `payments` and
records the gateway reference on that row. It does not send messages, verify webhooks
or change payment_status: those belong to the caller and to later steps.

Security: keys, full gateway responses, phone numbers and medical details are never
logged or sent to Razorpay. Order notes carry only internal references.
"""
import json
import logging
import random
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

import psycopg2.extras

import db_config
from config.config import Config
from services.razorpay_client import RazorpayConfigError, get_razorpay_client

logger = logging.getLogger(__name__)

GATEWAY_NAME = "razorpay"
MIN_AMOUNT_PAISE = 100  # Razorpay minimum order amount is INR 1.00

LINK_DESCRIPTION = "Hospital payment"  # never medical or personal details
DEFAULT_LINK_EXPIRY_MINUTES = 20
MIN_LINK_EXPIRY_MINUTES = 16  # Razorpay requires expire_by >= 15 minutes ahead; 1 minute of slack
LINK_REUSE_MARGIN_SECONDS = 60  # a link expiring sooner than this is not handed out again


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


class PaymentLinkExpiredError(PaymentGatewayError):
    """The payment already has a link that has expired (or is about to). A payment row
    holds one link only: the caller should start a new PENDING payment for a new link."""


class PaymentLinkAlreadyPaidError(PaymentGatewayError):
    """The link could not be cancelled because Razorpay reports it as paid."""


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
    p.gateway_link_id, p.gateway_link_url, p.gateway_link_expires_at, p.checkout_context,
    p.booking_status, a.booking_id, pt.patient_code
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
        "gateway_link_id": row.get("gateway_link_id"),
        "gateway_link_expires_at": row.get("gateway_link_expires_at"),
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


# ─── Payment Links ─────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _link_is_reusable(row: dict) -> bool:
    if row.get("gateway_status") in ("link_cancelled", "link_expired"):
        return False
    expires_at = _as_utc(row.get("gateway_link_expires_at"))
    if not row.get("gateway_link_url") or expires_at is None:
        return False
    return expires_at > _now() + timedelta(seconds=LINK_REUSE_MARGIN_SECONDS)


def _save_gateway_link(cur, payment_id: int, link_id: str, url: str, expires_at: datetime) -> None:
    cur.execute(
        """
        UPDATE payments
        SET gateway = %s, gateway_link_id = %s, gateway_link_url = %s,
            gateway_link_expires_at = %s, gateway_status = 'link_created',
            updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND gateway_link_id IS NULL
        """,
        (GATEWAY_NAME, link_id, url, expires_at, payment_id),
    )
    if cur.rowcount != 1:
        raise RazorpayGatewayError("Payment row changed while the payment link was being created.")


def _set_link_status(cur, payment_id: int, gateway_status: str) -> None:
    cur.execute(
        "UPDATE payments SET gateway_status = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
        (gateway_status, payment_id),
    )


def _link_result(row: dict, created: bool, amount_paise: int = None) -> dict:
    if amount_paise is None:
        try:
            amount_paise = rupees_to_paise(row.get("amount"))
        except InvalidPaymentAmountError:
            amount_paise = None
    return {
        "payment_id": row["id"],
        "payment_reference": row.get("payment_reference"),
        "payment_status": row.get("payment_status"),
        "gateway": row.get("gateway") or GATEWAY_NAME,
        "gateway_link_id": row.get("gateway_link_id"),
        "gateway_link_url": row.get("gateway_link_url"),
        "gateway_link_expires_at": row.get("gateway_link_expires_at"),
        "gateway_status": row.get("gateway_status"),
        "currency": (row.get("currency") or "INR").upper(),
        "amount_paise": amount_paise,
        "created": created,
    }


def _valid_link(link, reference_id: str = None):
    """Return (id, short_url, expire_by) when the response is a usable link, else None."""
    if not isinstance(link, dict):
        return None
    link_id = link.get("id")
    url = link.get("short_url")
    if not (isinstance(link_id, str) and link_id.startswith("plink_")):
        return None
    if not (isinstance(url, str) and url.startswith("https://")):
        return None
    if reference_id is not None and str(link.get("reference_id")) != reference_id:
        return None
    expire_by = link.get("expire_by")
    return link_id, url, expire_by if isinstance(expire_by, int) and expire_by > 0 else None


def _is_duplicate_reference_error(err: Exception) -> bool:
    # razorpay.errors.BadRequestError for "reference_id ... already exists". Only the error
    # class and a keyword are inspected; the message itself is never logged or returned.
    text = str(err).lower()
    return type(err).__name__ == "BadRequestError" and "reference" in text and (
        "exist" in text or "duplicate" in text or "already" in text
    )


def _recover_link_by_reference(client, payment_id: int, reference_id: str, amount_paise: int):
    """Find the link Razorpay already holds for this reference_id (e.g. created by an earlier
    attempt whose DB save failed). Only an active link for the same amount is accepted."""
    try:
        listing = client.payment_link.all({"reference_id": reference_id})
    except Exception as e:
        logger.warning("Razorpay payment link lookup failed for payment %s (%s)", payment_id, type(e).__name__)
        raise RazorpayGatewayError(f"Razorpay payment link lookup failed ({type(e).__name__}).") from None

    links = listing.get("payment_links") if isinstance(listing, dict) else None
    for link in links or []:
        parsed = _valid_link(link, reference_id=reference_id)
        if not parsed:
            continue
        if link.get("status") == "expired":
            # E.g. creation timed out on our side and the patient retried much later.
            raise PaymentLinkExpiredError(
                f"The payment link for payment {payment_id} has expired; start a new payment."
            )
        if link.get("status") != "created" or link.get("amount") != amount_paise:
            logger.warning("Existing Razorpay payment link %s for payment %s is not reusable", parsed[0], payment_id)
            raise RazorpayGatewayError(
                "A payment link already exists for this payment and cannot be reused; start a new payment."
            )
        return parsed
    raise RazorpayGatewayError("Razorpay rejected the payment reference and no matching link was found.")


def create_payment_link_for_payment(payment_id: int, expire_minutes: int = DEFAULT_LINK_EXPIRY_MINUTES) -> dict:
    """
    Create (or return the existing) Razorpay Payment Link for a PENDING payment.

    Idempotent: while the row's link has more than LINK_REUSE_MARGIN_SECONDS left, that
    link is returned and Razorpay is not called. A row holds one link only: if its link
    has expired, PaymentLinkExpiredError is raised and the caller starts a new payment.
    The amount always comes from the database. payment_status is not changed.
    """
    if not is_razorpay_enabled():
        raise PaymentGatewayDisabledError("Razorpay payments are disabled (PAYMENT_MODE is not 'razorpay').")
    if int(expire_minutes) < MIN_LINK_EXPIRY_MINUTES:
        raise ValueError(f"expire_minutes must be at least {MIN_LINK_EXPIRY_MINUTES}.")

    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            row = _fetch_payment(cur, payment_id, for_update=True)
            if not row:
                raise PaymentNotFoundError(f"Payment {payment_id} not found.")

            # Checked before reuse: a link is never handed out for a payment that is no
            # longer PENDING (cancelled, failed or already paid).
            status = str(row.get("payment_status") or "").upper()
            if status != "PENDING":
                raise PaymentNotPendingError(
                    f"Payment {payment_id} is {status or 'without status'}; only PENDING payments can be paid online."
                )

            if row.get("gateway_link_id"):
                conn.rollback()  # release the row lock; nothing changed
                if _link_is_reusable(row):
                    return _link_result(row, created=False)
                raise PaymentLinkExpiredError(
                    f"The payment link for payment {payment_id} has expired; start a new payment."
                )

            amount_paise = rupees_to_paise(row.get("amount"))
            currency = (row.get("currency") or "INR").upper()
            reference_id = str(row["id"])
            expire_by = int(_now().timestamp()) + int(expire_minutes) * 60

            # Internal references only: no phone, patient code, names or medical details.
            notes = {"payment_id": reference_id}
            if row.get("payment_reference"):
                notes["payment_reference"] = str(row["payment_reference"])[:256]

            client = _get_client()
            try:
                link = client.payment_link.create(data={
                    "amount": amount_paise,
                    "currency": currency,
                    "accept_partial": False,
                    "reference_id": reference_id,
                    "description": LINK_DESCRIPTION,
                    "expire_by": expire_by,
                    "notify": {"sms": False, "email": False},
                    "reminder_enable": False,
                    "notes": notes,
                })
                parsed = _valid_link(link)
                if not parsed:
                    logger.warning("Razorpay returned an unusable payment link for payment %s", payment_id)
                    raise RazorpayGatewayError("Razorpay returned an unexpected response (no link id or URL).")
            except RazorpayGatewayError:
                raise
            except Exception as e:  # razorpay.errors.*, requests errors, etc.
                if not _is_duplicate_reference_error(e):
                    logger.warning("Razorpay payment link creation failed for payment %s (%s)", payment_id, type(e).__name__)
                    raise RazorpayGatewayError(
                        f"Razorpay payment link creation failed ({type(e).__name__})."
                    ) from None
                logger.info("Razorpay reports an existing link for payment %s; recovering it", payment_id)
                parsed = _recover_link_by_reference(client, payment_id, reference_id, amount_paise)

            link_id, url, link_expire_by = parsed
            expires_at = datetime.fromtimestamp(link_expire_by or expire_by, tz=timezone.utc)
            if expires_at <= _now() + timedelta(seconds=LINK_REUSE_MARGIN_SECONDS):
                raise PaymentLinkExpiredError(
                    f"The payment link for payment {payment_id} has expired; start a new payment."
                )

            try:
                _save_gateway_link(cur, payment_id, link_id, url, expires_at)
                conn.commit()
            except Exception:
                conn.rollback()
                # The link id is not a secret; logging it lets an orphaned test link be traced.
                logger.error("Created Razorpay payment link %s but could not save it to payment %s", link_id, payment_id)
                raise

            logger.info("Razorpay payment link %s created for payment %s", link_id, payment_id)
            row.update(
                gateway=GATEWAY_NAME, gateway_link_id=link_id, gateway_link_url=url,
                gateway_link_expires_at=expires_at, gateway_status="link_created",
            )
            return _link_result(row, created=True, amount_paise=amount_paise)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def fetch_payment_link_status(payment_id: int):
    """
    Read-only: the payment link's status at Razorpay ('created', 'paid', 'expired', ...), or
    None when the payment has no link or Razorpay cannot be reached (10-second timeout).
    Nothing is written to the database.
    """
    if not is_razorpay_enabled():
        return None
    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            row = _fetch_payment(cur, payment_id)
        conn.rollback()
    finally:
        conn.close()
    link_id = (row or {}).get("gateway_link_id")
    if not link_id:
        return None
    try:
        link = _get_client().payment_link.fetch(link_id)
    except Exception as e:
        logger.warning("Razorpay payment link fetch failed for payment %s (%s)", payment_id, type(e).__name__)
        return None
    status = link.get("status") if isinstance(link, dict) else None
    return status if isinstance(status, str) else None


def cancel_payment_link(payment_id: int) -> dict:
    """
    Cancel the payment's Razorpay link so it can no longer be paid. Records
    gateway_status ('link_cancelled' or 'link_expired'); payment_status is left to the
    caller. Raises PaymentLinkAlreadyPaidError when Razorpay reports the link as paid.
    """
    if not is_razorpay_enabled():
        raise PaymentGatewayDisabledError("Razorpay payments are disabled (PAYMENT_MODE is not 'razorpay').")

    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            row = _fetch_payment(cur, payment_id, for_update=True)
            if not row:
                raise PaymentNotFoundError(f"Payment {payment_id} not found.")

            link_id = row.get("gateway_link_id")
            if not link_id:
                conn.rollback()
                return {"payment_id": row["id"], "gateway_link_id": None, "cancelled": False, "reason": "no_link"}
            if row.get("gateway_status") in ("link_cancelled", "link_expired"):
                conn.rollback()
                return {"payment_id": row["id"], "gateway_link_id": link_id, "cancelled": True,
                        "gateway_status": row["gateway_status"], "already": True}

            client = _get_client()
            try:
                client.payment_link.cancel(link_id)
                new_status = "link_cancelled"
            except Exception as e:
                # Cancel is refused for links that are already paid, expired or cancelled:
                # ask Razorpay which one it is.
                logger.info("Razorpay refused to cancel link %s for payment %s (%s)", link_id, payment_id, type(e).__name__)
                try:
                    link = client.payment_link.fetch(link_id)
                except Exception as fe:
                    logger.warning("Razorpay payment link fetch failed for payment %s (%s)", payment_id, type(fe).__name__)
                    raise RazorpayGatewayError(f"Razorpay payment link cancel failed ({type(e).__name__}).") from None
                link_status = link.get("status") if isinstance(link, dict) else None
                if link_status == "cancelled":
                    new_status = "link_cancelled"
                elif link_status == "expired":
                    new_status = "link_expired"
                elif link_status in ("paid", "partially_paid"):
                    raise PaymentLinkAlreadyPaidError(
                        f"The payment link for payment {payment_id} has been paid and cannot be cancelled."
                    )
                else:
                    raise RazorpayGatewayError(f"Razorpay payment link cancel failed ({type(e).__name__}).") from None

            _set_link_status(cur, payment_id, new_status)
            conn.commit()
            logger.info("Razorpay payment link %s for payment %s marked %s", link_id, payment_id, new_status)
            return {"payment_id": row["id"], "gateway_link_id": link_id, "cancelled": True,
                    "gateway_status": new_status, "already": False}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


# ─── Checkout rows (WhatsApp bot) ──────────────────────────────────────────────
# Database only: none of these call Razorpay or mark a payment as paid.

def _run(fn):
    """Run fn(cur) in its own transaction; roll back and re-raise on any error."""
    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            result = fn(cur)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _context_json(checkout_context: dict) -> str:
    return json.dumps(checkout_context, default=str)


def get_checkout_payment(payment_id: int):
    """The payment row including checkout_context, or None. For internal use: unlike
    get_payment_status, the result holds patient details and must not go to API clients."""
    return _run(lambda cur: _fetch_payment(cur, payment_id))


def create_pending_payment(patient_id: int, amount, payment_method: str, checkout_context: dict) -> dict:
    """Insert a new PENDING payment for a booking that does not exist yet."""
    reference = f"PAY{datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"

    def insert(cur):
        cur.execute(
            """
            INSERT INTO payments (payment_reference, patient_id, amount, currency, payment_method, payment_status, checkout_context, payment_date, payer_type, created_at, updated_at)
            VALUES (%s, %s, %s, 'INR', %s, 'PENDING', %s::jsonb, CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            RETURNING id
            """,
            (reference, patient_id, amount, payment_method, _context_json(checkout_context)),
        )
        return cur.fetchone()["id"]

    return {"payment_id": _run(insert), "payment_reference": reference}


def save_checkout_context(payment_id: int, checkout_context: dict) -> None:
    """Store what the webhook needs to finish the booking. PENDING payments only."""
    def update(cur):
        cur.execute(
            """
            UPDATE payments
            SET checkout_context = %s::jsonb, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s AND payment_status = 'PENDING'
            """,
            (_context_json(checkout_context), payment_id),
        )
        if cur.rowcount != 1:
            raise PaymentNotPendingError(f"Payment {payment_id} is no longer PENDING.")

    _run(update)


def mark_link_expired(payment_id: int) -> None:
    """Record that the row's link expired. payment_status is not changed."""
    _run(lambda cur: cur.execute(
        """
        UPDATE payments
        SET gateway_status = 'link_expired', updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND payment_status = 'PENDING' AND gateway_status IS DISTINCT FROM 'link_cancelled'
        """,
        (payment_id,),
    ))


def mark_payment_cancelled(payment_id: int) -> None:
    """Cancel a PENDING payment. Cancel its link first (cancel_payment_link)."""
    _run(lambda cur: cur.execute(
        """
        UPDATE payments
        SET payment_status = 'CANCELLED', updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND payment_status = 'PENDING'
        """,
        (payment_id,),
    ))
