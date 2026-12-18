"""
Razorpay Test Mode smoke test: creates an order for 10000 paise (Rs 100, INR)
and prints only the order id.

Usage (from backend/):  python scripts/razorpay_smoke_test.py
"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config.config import Config
from services.razorpay_client import RazorpayConfigError, get_razorpay_client


def main() -> int:
    if not (Config.RAZORPAY_KEY_ID or "").startswith("rzp_test_"):
        print("Refusing to run: RAZORPAY_KEY_ID is not a Test Mode key (rzp_test_...).", file=sys.stderr)
        return 1
    try:
        client = get_razorpay_client()
        order = client.order.create({"amount": 10000, "currency": "INR", "receipt": "smoke_test"})
    except RazorpayConfigError as e:
        print(f"Config error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Order creation failed: {type(e).__name__}", file=sys.stderr)
        return 1
    print(order["id"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
