"""Razorpay webhook endpoint (Test Mode). Public: authenticated by the signature only."""
import json
import logging

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from services import razorpay_webhook_service as webhook_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/razorpay", tags=["Razorpay webhook"])


@router.post("/webhook")
async def receive_razorpay_webhook(request: Request):
    raw_body = await request.body()

    try:
        valid = webhook_service.verify_signature(raw_body, request.headers.get("X-Razorpay-Signature"))
    except webhook_service.WebhookNotConfiguredError:
        logger.error("Razorpay webhook refused: RAZORPAY_WEBHOOK_SECRET is not configured")
        raise HTTPException(status_code=503, detail="Webhook is not configured.")
    if not valid:
        logger.warning("Razorpay webhook refused: missing or invalid signature")
        raise HTTPException(status_code=400, detail="Invalid signature.")

    try:
        payload = json.loads(raw_body)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        logger.warning("Razorpay webhook refused: body is not a JSON object")
        raise HTTPException(status_code=400, detail="Invalid JSON payload.")

    event_id = webhook_service.event_key(request.headers.get("X-Razorpay-Event-Id"), raw_body)
    try:
        # Synchronous database work: run it off the event loop.
        result = await run_in_threadpool(webhook_service.process_event, event_id, payload)
    except Exception as e:
        # Class name only: database error messages can quote values. 500 makes Razorpay retry.
        logger.error("Razorpay webhook processing failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Webhook processing failed.") from None
    return {"status": "ok", "result": result}
