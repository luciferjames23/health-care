"""
Background job: books paid Razorpay payments whose booking did not finish
(razorpay_booking_service.reconcile_paid_unbooked_payments), then sends or checks refunds
that are due (razorpay_refund_service.reconcile_refunds). Same pattern as
queue_scheduler.py: an asyncio loop started from main.py on startup.

Runs only when PAYMENT_MODE=razorpay. RAZORPAY_RECONCILE_ENABLED=false turns it off;
RAZORPAY_RECONCILE_INTERVAL_SECONDS sets the interval (default 60).
"""
import asyncio
import logging
import os
import threading

logger = logging.getLogger(__name__)

RECONCILE_INTERVAL = int(os.getenv("RAZORPAY_RECONCILE_INTERVAL_SECONDS", "60"))

_scheduler_running = False


def _run_cycle() -> None:
    from services import razorpay_booking_service, razorpay_refund_service
    try:
        razorpay_booking_service.reconcile_paid_unbooked_payments()
    except Exception as e:  # must not keep the refunds waiting
        logger.error("Razorpay booking reconcile failed (%s)", type(e).__name__)
    razorpay_refund_service.reconcile_refunds()


async def _reconcile_loop(interval_seconds: int = RECONCILE_INTERVAL):
    global _scheduler_running
    _scheduler_running = True
    logger.info("Razorpay reconcile job started. Interval: %ss.", interval_seconds)
    while _scheduler_running:
        try:
            await asyncio.to_thread(_run_cycle)
        except Exception as e:
            logger.error("Razorpay reconcile cycle failed (%s)", type(e).__name__)
        await asyncio.sleep(interval_seconds)


def is_enabled() -> bool:
    from services import payment_gateway_service
    flag = (os.getenv("RAZORPAY_RECONCILE_ENABLED", "true") or "true").strip().lower()
    return payment_gateway_service.is_razorpay_enabled() and flag not in ("0", "false", "no", "off")


def start_razorpay_reconcile_scheduler(app=None) -> bool:
    """Called from main.py on startup. Returns True when the job was started."""
    if not is_enabled():
        logger.info("Razorpay reconcile job not started (PAYMENT_MODE is not razorpay or it is disabled).")
        return False
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_reconcile_loop())
    except RuntimeError:
        def run_async_loop():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(_reconcile_loop())
        threading.Thread(target=run_async_loop, daemon=True, name="razorpay-reconcile").start()
    logger.info("Registered Razorpay reconcile background job.")
    return True


def stop_razorpay_reconcile_scheduler() -> None:
    global _scheduler_running
    _scheduler_running = False
