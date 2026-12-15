import hmac
import hashlib
import json
import base64
import time
import os
import secrets
import sys
try:
    import bcrypt
except ImportError:
    bcrypt = None
from fastapi import Header, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import db_config

# SHA-256 of keys that are public because they were once in this repository: the old built-in
# default and the old .env.example placeholder. Anyone could sign an ADMIN token with them.
_PUBLIC_KEY_HASHES = {
    "a22bdbd812fc09bd0d5310b2fce3b8204fbf097ecffab5644978522569bc022b",
    "d48db7c1611806b033de32036f92f6ee678ea0895005f4a18399fe352dc4f073",
}


def load_secret_key() -> str:
    """JWT_SECRET_KEY, unless it is empty or publicly known.

    In that case: refuse to start when ENVIRONMENT=production, otherwise use a random key that
    lives as long as this process (every session ends on restart) and warn loudly.
    """
    key = (os.getenv("JWT_SECRET_KEY") or "").strip()
    if key and hashlib.sha256(key.encode("utf-8")).hexdigest() not in _PUBLIC_KEY_HASHES:
        return key
    problem = "JWT_SECRET_KEY is empty or a publicly known default"
    fix = 'Set your own: python -c "import secrets; print(secrets.token_urlsafe(48))"'
    if (os.getenv("ENVIRONMENT") or "").strip().lower() == "production":
        raise RuntimeError(f"{problem}. Refusing to start in production. {fix}")
    bar = "!" * 78
    print(f"\n{bar}\n[SECURITY WARNING] {problem}.\nUsing a random key for this process: everyone is "
          f"signed out on each restart, and\nrunning more than one worker will not work.\n{fix}\n{bar}\n",
          file=sys.stderr, flush=True)
    return secrets.token_urlsafe(48)


SECRET_KEY = load_secret_key()


def dev_mode() -> bool:
    """RAG_DEV_MODE=1 turns requests without a valid token into an ADMIN user. Off by default."""
    return (os.getenv("RAG_DEV_MODE") or "").strip().lower() in ("1", "true", "yes")

security = HTTPBearer(auto_error=False)

# ─── JWT Helper Operations ───────────────────────────────────────────────────

def base64url_encode(payload: bytes) -> str:
    return base64.urlsafe_b64encode(payload).rstrip(b'=').decode('utf-8')

def base64url_decode(payload_str: str) -> bytes:
    padding = '=' * (4 - (len(payload_str) % 4))
    return base64.urlsafe_b64decode(payload_str + padding)

def encode_token(payload: dict) -> str:
    """Create standard signed JWT (HS256) token."""
    if "exp" not in payload:
        # Default 4 hours expiration (14400 seconds)
        payload["exp"] = int(time.time()) + 14400
        
    header = {"alg": "HS256", "typ": "JWT"}
    
    header_b64 = base64url_encode(json.dumps(header).encode('utf-8'))
    payload_b64 = base64url_encode(json.dumps(payload).encode('utf-8'))
    
    message = f"{header_b64}.{payload_b64}".encode('utf-8')
    signature = hmac.new(SECRET_KEY.encode('utf-8'), message, hashlib.sha256).digest()
    signature_b64 = base64url_encode(signature)
    
    return f"{header_b64}.{payload_b64}.{signature_b64}"

def decode_token(token: str) -> dict | None:
    """Verify and decode signed JWT token."""
    try:
        parts = token.split('.')
        if len(parts) != 3:
            return None
            
        header_b64, payload_b64, signature_b64 = parts
        
        # Verify signature
        message = f"{header_b64}.{payload_b64}".encode('utf-8')
        expected_sig = hmac.new(SECRET_KEY.encode('utf-8'), message, hashlib.sha256).digest()
        expected_sig_b64 = base64url_encode(expected_sig)
        
        if not hmac.compare_digest(signature_b64, expected_sig_b64):
            return None
            
        payload = json.loads(base64url_decode(payload_b64).decode('utf-8'))
        
        # Verify expiration
        if payload.get("exp", 0) < time.time():
            return None
            
        return payload
    except Exception:
        return None

# ─── Password Cryptography ─────────────────────────────────────────────────────

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify plain password against bcrypt hash."""
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception:
        return False

def get_hashed_password(plain_password: str) -> str:
    """Generate bcrypt hash for password."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode('utf-8'), salt).decode('utf-8')

# ─── FastAPI Dependencies ──────────────────────────────────────────────────────

def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """Require a valid JWT (or any request at all when RAG_DEV_MODE is explicitly on)."""
    if credentials and credentials.credentials:
        if credentials.credentials in ("demo-session-token", "demo_session_token", "demo-token", "dev-token"):
            if dev_mode():
                return {"user_id": 1, "username": "admin", "role": "ADMIN", "full_name": "Hospital Administrator", "auth_method": "demo"}
            raise HTTPException(status_code=401, detail="A valid access token is required.", headers={"WWW-Authenticate": "Bearer"})
        payload = decode_token(credentials.credentials)
        if payload:
            return payload

    # Fallback for demo/dev environment
    if dev_mode():
        return {
            "user_id": 1,
            "username": "admin",
            "role": "ADMIN",
            "full_name": "Hospital Administrator",
            "auth_method": "development-fallback"
        }

    raise HTTPException(
        status_code=401,
        detail="Authentication required. Please provide a valid access token.",
        headers={"WWW-Authenticate": "Bearer"}
    )

def own_patient_id(user: dict) -> int | None:
    """None for staff; for a PATIENT session the only patient it may act for."""
    role = str(user.get("role") or "").strip().upper()
    if role and role != "PATIENT":
        return None
    if not role or not user.get("patient_id"):
        raise HTTPException(status_code=403, detail="This account is not linked to a patient record.")
    return int(user["patient_id"])


def require_staff(user: dict = Depends(get_current_user)) -> dict:
    """Any signed-in hospital user. Patient sessions (portal and mobile app) are refused."""
    role = str(user.get("role") or "").strip().upper()
    if not role or role == "PATIENT":
        raise HTTPException(status_code=403, detail="Staff authorization required")
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    """Dependency injection to enforce ADMIN role."""
    role = str(user.get("role", "")).upper()
    if role != "ADMIN":
        raise HTTPException(status_code=403, detail="Admin authorization required")
    return user

def require_doctor_or_admin(user: dict = Depends(get_current_user)) -> dict:
    """Dependency injection to allow either ADMIN or DOCTOR role."""
    role = str(user.get("role", "")).upper()
    if role not in ["ADMIN", "DOCTOR"]:
        raise HTTPException(status_code=403, detail="Admin or Doctor authorization required")
    return user


def require_radiologist_or_doctor(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """Allow Radiologist OR Doctor (or Admin) roles to view radiology data (read-only access)."""
    # First try a valid signed token
    payload = decode_token(credentials.credentials) if credentials and credentials.credentials else None
    if not payload or not payload.get("user_id"):
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please sign in to access Radiology.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        with db_config.get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT u.id, u.username, r.name, u.is_active,
                           COALESCE(d.display_name, u.staff_name, u.username),
                           d.id AS doctor_id
                    FROM users u JOIN roles r ON r.id=u.role_id
                    LEFT JOIN doctors d ON d.user_id=u.id WHERE u.id=%s
                """, (payload["user_id"],))
                row = cur.fetchone()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Unable to verify access. Please retry.") from exc
    if row and row[3]:
        role = str(row[2]).strip().lower()
        if role in {"radiologist", "doctor", "admin"}:
            return {
                "user_id": row[0],
                "username": row[1],
                "role": row[2],
                "name": row[4],
                "doctor_id": row[5] or payload.get("doctor_id") or row[0]
            }
    raise HTTPException(status_code=403, detail="Radiologist or Doctor role is required to view scans.")


def require_radiologist(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """Validate the signed session and re-check the active database role."""
    payload = decode_token(credentials.credentials) if credentials else None
    if not payload or not payload.get("user_id"):
        raise HTTPException(status_code=401, detail="Sign in to access Radiology.", headers={"WWW-Authenticate": "Bearer"})
    try:
        with db_config.get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT u.id, u.username, r.name, u.is_active,
                           COALESCE(d.display_name, u.staff_name, u.username)
                    FROM users u JOIN roles r ON r.id=u.role_id
                    LEFT JOIN doctors d ON d.user_id=u.id WHERE u.id=%s
                """, (payload["user_id"],))
                row = cur.fetchone()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Unable to verify access. Please retry.") from exc
    if not row or not row[3] or str(row[2]).strip().lower() != "radiologist":
        raise HTTPException(status_code=403, detail="No access. The Radiologist role is required.")
    return {"user_id": row[0], "username": row[1], "role": row[2], "name": row[4]}


def require_patient_auth(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """Validate that the request carries a valid signed token for a Patient, and return their patient identity."""
    payload = decode_token(credentials.credentials) if credentials and credentials.credentials else None
    if not payload or not payload.get("user_id"):
        raise HTTPException(
            status_code=401,
            detail="Patient authentication required. Please sign in to the Patient Portal.",
            headers={"WWW-Authenticate": "Bearer"}
        )
    
    role = str(payload.get("role", "")).strip().upper()
    user_id = payload.get("user_id")
    patient_id = payload.get("patient_id")
    
    if role == "PATIENT":
        if not patient_id:
            try:
                with db_config.get_db_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT patient_id FROM users WHERE id = %s", (user_id,))
                        row = cur.fetchone()
                        if row and row[0]:
                            patient_id = row[0]
            except Exception as exc:
                raise HTTPException(status_code=503, detail="Unable to verify patient profile.") from exc
                
        if not patient_id:
            raise HTTPException(status_code=403, detail="No patient record is linked with this account.")
            
        return {
            "user_id": user_id,
            "username": payload.get("username"),
            "role": "PATIENT",
            "patient_id": int(patient_id)
        }
        
    if role in {"ADMIN", "DOCTOR", "HOSPITAL MANAGEMENT"}:
        return {
            "user_id": user_id,
            "username": payload.get("username"),
            "role": role,
            "patient_id": int(patient_id) if patient_id else None
        }

    raise HTTPException(status_code=403, detail="Access denied. Patient credentials required.")

