"""
Razorpay client factory.

Builds a razorpay.Client from Config (backend/.env). Secrets are never logged
or included in error messages.
"""
import logging

import requests

from config.config import Config

logger = logging.getLogger(__name__)

RAZORPAY_TIMEOUT_SECONDS = 10  # connect and read timeout, applied to every SDK call


class _TimeoutSession(requests.Session):
    """The Razorpay SDK sends every call through its session and sets no timeout itself."""

    def request(self, method, url, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = RAZORPAY_TIMEOUT_SECONDS
        return super().request(method, url, **kwargs)


class RazorpayConfigError(RuntimeError):
    """Raised when Razorpay credentials are missing or the SDK is unavailable."""


def get_razorpay_client():
    key_id = (Config.RAZORPAY_KEY_ID or "").strip()
    key_secret = (Config.RAZORPAY_KEY_SECRET or "").strip()

    missing = [name for name, val in (("RAZORPAY_KEY_ID", key_id), ("RAZORPAY_KEY_SECRET", key_secret)) if not val]
    if missing:
        raise RazorpayConfigError(
            f"Razorpay is not configured: missing {', '.join(missing)} in backend/.env"
        )

    try:
        import razorpay
    except ImportError as e:
        raise RazorpayConfigError("The 'razorpay' package is not installed: pip install -r requirements.txt") from e

    mode = "TEST" if key_id.startswith("rzp_test_") else "LIVE"
    logger.info("Razorpay client initialised (mode=%s)", mode)
    return razorpay.Client(session=_TimeoutSession(), auth=(key_id, key_secret))
