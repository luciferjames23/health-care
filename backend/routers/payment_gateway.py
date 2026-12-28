"""Staff APIs for Razorpay payment orders (Test Mode). The webhook is in razorpay_webhook.py."""
from fastapi import APIRouter, Depends, HTTPException, Query

from api.auth_helper import get_current_user
from services import payment_gateway_service as pgs
from services import razorpay_booking_service

router = APIRouter(prefix="/api/payments", tags=["Payment gateway"])


def require_staff_user(user: dict = Depends(get_current_user)) -> dict:
    # Patient-portal tokens also decode in get_current_user; these endpoints are staff-only.
    if str(user.get("role", "")).strip().upper() == "PATIENT":
        raise HTTPException(status_code=403, detail="Hospital staff access is required.")
    return user


_STATUS_BY_ERROR = (
    (pgs.PaymentNotFoundError, 404),
    (pgs.PaymentNotPendingError, 409),
    (pgs.InvalidPaymentAmountError, 422),
    (pgs.PaymentGatewayDisabledError, 409),
    (pgs.PaymentGatewayConfigError, 503),
    (pgs.RazorpayGatewayError, 502),
)


def _to_http(err: pgs.PaymentGatewayError) -> HTTPException:
    for cls, code in _STATUS_BY_ERROR:
        if isinstance(err, cls):
            return HTTPException(status_code=code, detail=str(err))
    return HTTPException(status_code=500, detail="Payment gateway error.")


@router.post("/razorpay/reconcile-bookings")
def reconcile_razorpay_bookings(user: dict = Depends(require_staff_user)):
    """Book paid Razorpay payments whose appointment was not booked (same as the background job)."""
    if not pgs.is_razorpay_enabled():
        raise HTTPException(status_code=409, detail="Razorpay payments are disabled (PAYMENT_MODE is not 'razorpay').")
    return razorpay_booking_service.reconcile_paid_unbooked_payments()


@router.post("/{payment_id}/razorpay-order")
def create_razorpay_order(payment_id: int, user: dict = Depends(require_staff_user)):
    if payment_id <= 0:
        raise HTTPException(status_code=400, detail="Invalid payment ID.")
    try:
        return pgs.create_order_for_payment(payment_id)
    except pgs.PaymentGatewayError as e:
        raise _to_http(e)


@router.get("/{payment_id}/status")
def payment_status(
    payment_id: int,
    refresh: bool = Query(False, description="Also fetch the order from Razorpay (read-only)."),
    user: dict = Depends(require_staff_user),
):
    if payment_id <= 0:
        raise HTTPException(status_code=400, detail="Invalid payment ID.")
    try:
        return pgs.get_payment_status(payment_id, refresh=refresh)
    except pgs.PaymentGatewayError as e:
        raise _to_http(e)
