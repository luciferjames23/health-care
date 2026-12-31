import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env from backend directory
BASE_DIR = Path(__file__).resolve().parent.parent
env_path = BASE_DIR / ".env"
load_dotenv(dotenv_path=env_path)

class Config:

    # Databricks Configuration
    DATABRICKS_SERVER_HOSTNAME = os.getenv("DATABRICKS_SERVER_HOSTNAME", "")
    DATABRICKS_HTTP_PATH = os.getenv("DATABRICKS_HTTP_PATH", "")
    DATABRICKS_ACCESS_TOKEN = os.getenv("DATABRICKS_ACCESS_TOKEN", "")
    DATABRICKS_WORKSPACE_ID = os.getenv("DATABRICKS_WORKSPACE_ID", "")
    DATABRICKS_CATALOG = os.getenv("DATABRICKS_CATALOG", "")
    DATABRICKS_SCHEMA = os.getenv("DATABRICKS_SCHEMA", "")

    # PostgreSQL Database Configuration
    POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
    POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", 5432))
    POSTGRES_DB = os.getenv("POSTGRES_DB", "")
    POSTGRES_USER = os.getenv("POSTGRES_USER", "")
    POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")

    # Razorpay (Test Mode keys start with rzp_test_). Never log the secrets.
    RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")

    # Payment mode: 'mock' (default, existing MOCKTXN flow) or 'razorpay'.
    PAYMENT_MODE = (os.getenv("PAYMENT_MODE", "mock") or "mock").strip().lower()


def check_payment_mode() -> None:
    """Called by main.py on import: production must never take or refund simulated payments."""
    production = (os.getenv("ENVIRONMENT") or "").strip().lower() == "production"
    if production and Config.PAYMENT_MODE != "razorpay":
        raise RuntimeError("PAYMENT_MODE must be 'razorpay' when ENVIRONMENT=production: any other value "
                           "simulates payments and refunds. Refusing to start.")
