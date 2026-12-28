"""Who may call what: login policy in main.py, sign-in, patient-only limits, webhook signature.

Offline (no DB / network):  cd backend && python -m pytest tests -q
main.py itself is only parsed, because importing it connects to the database.
"""
import ast
import hashlib
import hmac
import json
import os
import sys

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

import api.agent_routes as agent_routes  # noqa: E402
import api.auth_helper as auth_helper  # noqa: E402
import api.auth_routes as auth_routes  # noqa: E402
import api.whatsapp_routes as whatsapp_routes  # noqa: E402
import appointment_service  # noqa: E402
from routers import appointments_proto  # noqa: E402

PATIENT = {"user_id": 5, "username": "pat", "role": "PATIENT", "patient_id": 7, "patient_code": "MER-PAT-0000007"}
DOCTOR = {"user_id": 2, "username": "doc", "role": "DOCTOR"}
ADMIN = {"user_id": 1, "username": "boss", "role": "ADMIN"}


@pytest.fixture(autouse=True)
def no_dev_mode(monkeypatch):
    monkeypatch.delenv("RAG_DEV_MODE", raising=False)


def bearer(user):
    return {"Authorization": "Bearer " + auth_helper.encode_token(dict(user))}


def app_with(*routers):
    app = FastAPI()
    for router in routers:
        app.include_router(router)
    return TestClient(app)


# --- main.py mounting policy ---------------------------------------------------------------

# Routers that check access themselves or are public on purpose.
NO_BLANKET_LOGIN = {
    "mobile_api_router",             # own tokens, see tests/mobile/test_auth_required.py
    "proto_whatsapp_routes.router",  # Meta webhook, protected by its signature
    "razorpay_webhook_router",       # Razorpay webhook, protected by X-Razorpay-Signature
    "proto_auth_routes.router",      # login and forgot-password; /users and /profile checked below
    "patient_portal_router",         # require_patient_auth on every route
    "ag21_management_router",        # require_management on every route
}


def test_every_router_in_main_has_a_login_decision():
    tree = ast.parse(open(os.path.join(BACKEND, "main.py"), encoding="utf-8").read())
    policy, open_routes = {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func) in (
                "app.get", "app.post", "app.put", "app.patch", "app.delete", "app.api_route"):
            if not any(k.arg == "dependencies" for k in node.keywords):
                open_routes.add(ast.literal_eval(node.args[0]))
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "include_router":
            policy[ast.unparse(node.args[0])] = next(
                (ast.unparse(k.value) for k in node.keywords if k.arg == "dependencies"), None)
    assert open_routes == {"/", "/health", "/api/v1/health"}
    assert {name for name, rule in policy.items() if rule is None} == NO_BLANKET_LOGIN
    assert policy["r"] == "STAFF_ONLY"  # the routers_to_mount loop
    assert {name for name, rule in policy.items() if rule == "SIGNED_IN"} == {
        "proto_agent_routes.router", "proto_appointments_router"}


# --- tokens and roles ----------------------------------------------------------------------

@pytest.fixture
def staff_client():
    app = FastAPI()

    @app.get("/staff", dependencies=[Depends(auth_helper.require_staff)])
    def staff():
        return {"ok": True}
    return TestClient(app)


@pytest.mark.parametrize("headers,status", [
    ({}, 401),
    ({"Authorization": "Bearer demo-session-token"}, 401),
    ({"Authorization": "Bearer not.a.token"}, 401),
    (bearer(PATIENT), 403),
    (bearer({"user_id": 9, "username": "norole"}), 403),
    (bearer(DOCTOR), 200),
])
def test_staff_routes(staff_client, headers, status):
    assert staff_client.get("/staff", headers=headers).status_code == status


@pytest.mark.parametrize("value,status", [("", 401), ("0", 401), ("1", 200)])
def test_dev_mode_must_be_switched_on_explicitly(staff_client, monkeypatch, value, status):
    monkeypatch.setenv("RAG_DEV_MODE", value)
    assert staff_client.get("/staff").status_code == status


def test_own_signing_key_is_used(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "a-key-only-this-test-knows")
    assert auth_helper.load_secret_key() == "a-key-only-this-test-knows"


@pytest.mark.parametrize("bad_key", ["", "   ", "known-to-everyone"])
def test_unsafe_signing_key(monkeypatch, capsys, bad_key):
    monkeypatch.setattr(auth_helper, "_PUBLIC_KEY_HASHES", {hashlib.sha256(b"known-to-everyone").hexdigest()})
    monkeypatch.setenv("JWT_SECRET_KEY", bad_key)
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(RuntimeError):
        auth_helper.load_secret_key()

    monkeypatch.setenv("ENVIRONMENT", "")
    first, second = auth_helper.load_secret_key(), auth_helper.load_secret_key()
    assert first != second and len(first) >= 48 and bad_key.strip() != first
    warning = capsys.readouterr().err
    assert "SECURITY WARNING" in warning and first not in warning and "known-to-everyone" not in warning


# --- /api/auth -----------------------------------------------------------------------------

class Cursor:
    """Answers the login query with one user row and records every statement."""
    def __init__(self, row):
        self.row, self.statements = row, []

    def execute(self, sql, params=()):
        self.statements.append(sql)

    def fetchone(self):
        return self.row if len(self.statements) == 1 else None

    def fetchall(self):
        return []

    def close(self):
        pass


@pytest.fixture
def login(monkeypatch):
    def attempt(password, password_hash, username="admin"):
        cursor = Cursor((1, username, password_hash, True, "Admin") + (None,) * 12)

        class Connection:
            def cursor(self, **_):
                return cursor

            def commit(self):
                pass

            def close(self):
                pass
        monkeypatch.setattr(auth_routes.db_config, "get_db_connection", Connection)
        response = app_with(auth_routes.router).post(
            "/api/auth/login", json={"username": username, "password": password})
        return response, cursor.statements
    return attempt


def test_login_with_the_real_password(login):
    response, _ = login("right-horse", auth_helper.get_hashed_password("right-horse"))
    assert response.status_code == 200 and response.json()["token"]


# "admin" is the account's own username: it used to be accepted as a password for every account.
@pytest.mark.parametrize("password", ["admin", "ADMIN", "doc1", "doc2"])
@pytest.mark.parametrize("stored", ["bcrypt", None])
def test_no_fallback_password_and_no_silent_reset(login, password, stored):
    response, statements = login(password, auth_helper.get_hashed_password("right-horse") if stored else None)
    assert response.status_code == 401
    assert not any("UPDATE" in sql for sql in statements)


@pytest.mark.parametrize("own_account,status", [(False, 401), (True, 200)])
def test_patient_login_never_uses_the_shared_patient_account(monkeypatch, own_account, status):
    """The shared 'patient' account's password must not open a record that has no account of its own."""
    password_hash = auth_helper.get_hashed_password("right-horse")

    class PatientCursor(Cursor):
        def execute(self, sql, params=()):
            super().execute(sql, params)
            self.row = None
            if "FROM patients p" in sql:
                self.row = (7, "MER-PAT-0000007", "Pat", "Ient", None, None)
            elif "LOWER(r.name) = 'patient'" in sql:
                if own_account:
                    self.row = (5, "MER-PAT-0000007", password_hash, True, "Patient", None, None)
                elif "= 'patient')" in sql:  # the removed fallback
                    self.row = (9, "patient", password_hash, True, "Patient", None, None)

        def fetchone(self):
            return self.row

    class Connection:
        def cursor(self, **_):
            return PatientCursor(None)

        def commit(self):
            pass

        def close(self):
            pass
    monkeypatch.setattr(auth_routes.db_config, "get_db_connection", Connection)
    response = app_with(auth_routes.router).post(
        "/api/auth/login", json={"username": "MER-PAT-0000007", "password": "right-horse"})
    assert response.status_code == status


def test_frontend_bundle_has_no_default_password():
    path = os.path.join(os.path.dirname(BACKEND), "frontend", "public", "hospital-bundle.js")
    with open(path, encoding="utf-8") as f:
        bundle = f.read()
    assert "DEMO_PASSWORD" not in bundle and "api.signIn" not in bundle


def test_select_account_is_gone():
    assert app_with(auth_routes.router).post("/api/auth/select-account", json={"username": "x"}).status_code == 404


@pytest.mark.parametrize("user,status", [(None, 401), (PATIENT, 403), (DOCTOR, 403), (ADMIN, 200)])
def test_user_list_is_admin_only(monkeypatch, user, status):
    class Connection:
        def cursor(self, **_):
            return Cursor(None)

        def close(self):
            pass
    monkeypatch.setattr(auth_routes.db_config, "get_db_connection", Connection)
    response = app_with(auth_routes.router).get("/api/auth/users", headers=bearer(user) if user else {})
    assert response.status_code == status


@pytest.mark.parametrize("flag,environment,client_ip,headers,status", [
    ("1", "", "127.0.0.1", {}, 200),
    ("", "", "127.0.0.1", {}, 404),
    ("1", "production", "127.0.0.1", {}, 404),
    ("1", "", "192.168.1.50", {}, 404),
    ("1", "", "127.0.0.1", {"Cf-Connecting-Ip": "203.0.113.9"}, 404),
    ("1", "", "127.0.0.1", {"X-Forwarded-For": "203.0.113.9"}, 404),
])
def test_login_account_list_is_opt_in_and_local_only(monkeypatch, flag, environment, client_ip, headers, status):
    class StaffCursor(Cursor):
        def fetchall(self):
            return [("boss", "The Boss", "Admin")]

    class Connection:
        def cursor(self, **_):
            return StaffCursor(None)

        def close(self):
            pass
    monkeypatch.setattr(auth_routes.db_config, "get_db_connection", Connection)
    monkeypatch.setenv("LOGIN_ACCOUNT_LIST", flag)
    monkeypatch.setenv("ENVIRONMENT", environment)
    app = FastAPI()
    app.include_router(auth_routes.router)
    response = TestClient(app, client=(client_ip, 5000)).get("/api/auth/login-accounts", headers=headers)
    assert response.status_code == status
    if status == 200:
        assert response.json() == {"accounts": [{"username": "boss", "name": "The Boss", "role": "Admin"}]}


def test_profile_needs_login():
    assert app_with(auth_routes.router).get("/api/auth/profile?username=admin").status_code == 401


# --- /api/appointments ---------------------------------------------------------------------

@pytest.fixture
def bookings(monkeypatch):
    """Booking APT1 belongs to patient 7, APT2 to patient 8."""
    calls = []

    def get_appointment(booking_id, patient_id=None):
        owner = {"APT1": 7, "APT2": 8}.get(booking_id)
        if owner is None:
            raise appointment_service.EntityNotFoundError("missing", "APPOINTMENT_NOT_FOUND")
        if patient_id and patient_id != owner:
            raise appointment_service.AppointmentError("denied", "ACCESS_DENIED")
        return {"booking_id": booking_id}
    monkeypatch.setattr(appointment_service, "get_appointment", get_appointment)
    for name in ("cancel_appointment", "reschedule_appointment", "book_appointment", "get_patient_appointments"):
        monkeypatch.setattr(appointment_service, name,
                            lambda *a, _name=name, **k: calls.append((_name, a, k)) or {"ok": True})
    return calls


CANCEL = {"reason": "x", "cancelled_by_user_id": 99}
MOVE = {"new_date": "2027-01-01", "new_time": "10:00", "reason": "x"}
BOOK = {"doctor_id": 1, "department_id": 1, "appointment_date": "2027-01-01", "appointment_time": "10:00"}


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/doctors/1/slots?date=2027-01-01", None),
    ("GET", "/api/doctors/1/availability?date=2027-01-01", None),
    ("POST", "/api/appointments", {**BOOK, "patient_id": 7}),
    ("GET", "/api/appointments/APT1", None),
    ("GET", "/api/patients/7/appointments", None),
    ("POST", "/api/appointments/APT1/cancel", CANCEL),
    ("POST", "/api/appointments/APT1/reschedule", MOVE),
])
def test_appointments_need_login(bookings, method, path, body):
    app = FastAPI()
    app.include_router(appointments_proto.router, dependencies=[Depends(auth_helper.get_current_user)])  # as main.py
    assert TestClient(app).request(method, path, json=body).status_code == 401
    assert bookings == []


@pytest.mark.parametrize("method,path,body,status", [
    ("GET", "/api/appointments/APT1", None, 200),
    ("GET", "/api/appointments/APT2", None, 404),
    ("GET", "/api/appointments/APT2?patient_id=8", None, 404),
    ("GET", "/api/appointments/NOPE", None, 404),
    ("POST", "/api/appointments/APT1/cancel", CANCEL, 200),
    ("POST", "/api/appointments/APT2/cancel", CANCEL, 404),
    ("POST", "/api/appointments/APT1/reschedule", MOVE, 200),
    ("POST", "/api/appointments/APT2/reschedule", MOVE, 404),
    ("GET", "/api/patients/7/appointments", None, 200),
    ("GET", "/api/patients/mer-pat-0000007/appointments", None, 200),
    ("GET", "/api/patients/8/appointments", None, 403),
    ("POST", "/api/appointments", {**BOOK, "patient_id": 7}, 201),
    ("POST", "/api/appointments", {**BOOK, "patient_id": 8}, 403),
])
def test_patients_only_reach_their_own_bookings(bookings, method, path, body, status):
    response = app_with(appointments_proto.router).request(method, path, json=body, headers=bearer(PATIENT))
    assert response.status_code == status
    if status >= 400:
        assert bookings == []
    if path.endswith("/cancel") and status == 200:
        assert bookings[0][2]["cancelled_by_user_id"] is None  # a patient cannot pose as staff


def test_staff_reach_every_booking(bookings):
    client = app_with(appointments_proto.router)
    assert client.post("/api/appointments/APT2/cancel", json=CANCEL, headers=bearer(DOCTOR)).status_code == 200
    assert bookings[0][2]["cancelled_by_user_id"] == 99


# --- /api/agent/chat -----------------------------------------------------------------------

def test_patient_chat_cannot_pose_as_someone_else(monkeypatch):
    seen = []

    def agent(**kwargs):
        seen.append(kwargs)
        return {"success": True, "conversation_id": kwargs["conversation_code"], "language": "ENGLISH", "intent": "GREETING",
                "response": "hi", "missing_information": [], "tool_called": None}
    monkeypatch.setattr(agent_routes.agent_service, "process_agent_message", agent)
    client = app_with(agent_routes.router)
    body = {"conversation_id": "WA_919876543210_1", "patient_id": "MER-PAT-0000008", "message": "hi"}

    assert client.post("/api/agent/chat", json=body).status_code == 401
    assert seen == []

    response = client.post("/api/agent/chat", json=body, headers=bearer(PATIENT))
    assert response.json()["conversation_id"] == body["conversation_id"]
    assert seen[0]["patient_code"] == PATIENT["patient_code"]
    code = seen[0]["conversation_code"]
    assert not any(c.isdigit() for c in code) and len(code) <= 50

    client.post("/api/agent/chat", json=body, headers=bearer(PATIENT))
    client.post("/api/agent/chat", json=body, headers=bearer({**PATIENT, "patient_id": 8}))
    client.post("/api/agent/chat", json=body, headers=bearer(DOCTOR))
    assert seen[1]["conversation_code"] == code           # the conversation continues
    assert seen[2]["conversation_code"] != code           # but is never shared between patients
    assert seen[3]["conversation_code"] == body["conversation_id"]


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/agent/config"), ("GET", "/api/agent/config/x"), ("PUT", "/api/agent/config/x"),
    ("POST", "/api/agent/config/x/publish"), ("POST", "/api/agent/config/x/playground")])
def test_agent_config_is_staff_only(method, path):
    assert app_with(agent_routes.router).request(method, path, json={}, headers=bearer(PATIENT)).status_code == 403


# --- WhatsApp webhook signature ------------------------------------------------------------

BODY = json.dumps({"entry": []}).encode()
APP_SECRET = "test-app-secret"
GOOD = "sha256=" + hmac.new(APP_SECRET.encode(), BODY, hashlib.sha256).hexdigest()


@pytest.mark.parametrize("required,mock,signature,status", [
    ("1", False, GOOD, 200),
    ("1", False, None, 403),
    ("1", False, "sha256=" + "0" * 64, 403),
    ("1", False, GOOD[len("sha256="):], 403),
    ("1", False, "sha256=\u00e9".encode("latin-1"), 403),
    ("1", True, None, 200),
    ("0", False, None, 200),
    (None, False, "sha256=wrong", 200),
])
def test_webhook_signature(monkeypatch, required, mock, signature, status):
    handled = []
    monkeypatch.setattr(whatsapp_routes.whatsapp_client, "is_mock_mode", lambda: mock)
    monkeypatch.setattr(whatsapp_routes, "handle_whatsapp_webhook", lambda *a: handled.append(a) or {"status": "ok"})
    monkeypatch.setenv("META_APP_SECRET", APP_SECRET)
    monkeypatch.delenv("WEBHOOK_REQUIRE_SIGNATURE", raising=False)
    if required is not None:
        monkeypatch.setenv("WEBHOOK_REQUIRE_SIGNATURE", required)
    headers = {"Content-Type": "application/json"}
    if signature:
        headers["X-Hub-Signature-256"] = signature
    response = app_with(whatsapp_routes.router).post("/api/whatsapp/webhook", content=BODY, headers=headers)
    assert response.status_code == status
    assert len(handled) == (1 if status == 200 else 0)
