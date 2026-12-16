"""Contract #6-9: list, read, update patients and add dependents."""
from datetime import date, datetime, timezone

import pytest

import utils.cache_service as cache_service
from mobile_api.services import hospital_time, repo, token_service

PHONE = "+919810009201"
OTHER_PHONE = "+919810009999"
BASE = "/api/mobile/v1"
TODAY = date(2026, 12, 15)
KAVYA = {"first_name": "Kavya", "last_name": "Rao", "date_of_birth": "2018-05-04",
         "gender": "Female", "relationship": "DAUGHTER"}


def created(day):
    return datetime(2026, 1, day, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def family(fake_db, clock, monkeypatch):
    monkeypatch.delenv("ALLOW_SELF_IDENTITY_EDIT", raising=False)
    monkeypatch.setattr(hospital_time, "today", lambda: TODAY)
    fake_db.add_patient(1, PHONE, first_name="Ravi", last_name="Rao", gender="Male", created_at=created(1),
                        date_of_birth=date(1985, 2, 3), email="ravi@example.com")
    fake_db.add_patient(2, PHONE, first_name="Meena", last_name="Rao", created_at=created(2),
                        relationship_to_contact="WIFE")
    fake_db.add_patient(3, OTHER_PHONE, first_name="Arun", last_name="Rao", is_dependent=True,
                        guardian_patient_id=1, relationship_to_contact="SON")
    fake_db.add_patient(50, OTHER_PHONE, first_name="Stranger", last_name="X")
    return fake_db


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {token_service.make_access_token(PHONE, 1)}"}


def row(fake_db, pid):
    return next(p for p in fake_db.patients if p["id"] == pid)


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert set(response.json()) == {"error_code", "message"}
    assert response.json()["error_code"] == code


# ── auth on every route ──

@pytest.mark.parametrize("method,path,body", [
    ("get", "/patients", None), ("get", "/patients/1", None),
    ("put", "/patients/1", {"first_name": "A"}), ("post", "/patients/dependents", KAVYA),
])
def test_login_required(client, fake_db, method, path, body):
    kwargs = {"json": body} if body else {}
    assert_error(getattr(client, method)(BASE + path, **kwargs), 401, "UNAUTHORIZED")
    assert len(fake_db.patients) == 4


# ── list / read ──

def test_list_has_primary_shared_phone_and_dependents(client, auth):
    r = client.get(f"{BASE}/patients", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["primary_patient_id"] == 1
    assert [(p["id"], p["relationship"], p["is_self"]) for p in body["patients"]] == [
        (1, "SELF", True), (2, "SPOUSE", False), (3, "SON", False)]
    assert body["patients"][0] == {
        "id": 1, "patient_code": "PT00001", "name": "Ravi Rao", "relationship": "SELF", "is_self": True,
        "date_of_birth": "1985-02-03", "gender": "Male"}


def test_get_one(client, auth):
    body = client.get(f"{BASE}/patients/1", headers=auth).json()
    assert (body["first_name"], body["last_name"], body["email"]) == ("Ravi", "Rao", "ravi@example.com")
    assert body["is_self"] is True


@pytest.mark.parametrize("pid", [50, 99999])
def test_forbidden_patient(client, auth, fake_db, pid):
    assert_error(client.get(f"{BASE}/patients/{pid}", headers=auth), 403, "FORBIDDEN_PATIENT")
    assert_error(client.put(f"{BASE}/patients/{pid}", headers=auth, json={"first_name": "Hacked"}),
                 403, "FORBIDDEN_PATIENT")
    assert row(fake_db, 50)["first_name"] == "Stranger"


# ── add dependent ──

def test_add_dependent(client, auth, fake_db):
    r = client.post(f"{BASE}/patients/dependents", headers=auth, json=KAVYA)
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["name"], body["relationship"], body["is_self"], body["date_of_birth"], body["gender"]) == (
        "Kavya Rao", "DAUGHTER", False, "2018-05-04", "Female")
    saved = row(fake_db, body["id"])
    assert saved["guardian_patient_id"] == 1 and saved["is_dependent"] is True
    assert saved["phone"] == saved["guardian_phone"] == PHONE
    listed = client.get(f"{BASE}/patients", headers=auth).json()
    assert listed["primary_patient_id"] == 1
    assert body["id"] in [p["id"] for p in listed["patients"]]


def test_adding_the_same_person_twice_returns_the_first(client, auth, fake_db):
    first = client.post(f"{BASE}/patients/dependents", headers=auth, json=KAVYA)
    again = client.post(f"{BASE}/patients/dependents", headers=auth, json={**KAVYA, "first_name": " kavya "})
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    assert len(fake_db.patients) == 5


def test_duplicate_of_a_dependent_with_another_phone(client, auth, fake_db):
    row(fake_db, 3)["date_of_birth"] = date(2012, 1, 31)
    r = client.post(f"{BASE}/patients/dependents", headers=auth, json={
        **KAVYA, "first_name": "arun", "date_of_birth": "2012-01-31"})
    assert (r.status_code, r.json()["id"]) == (200, 3)
    assert len(fake_db.patients) == 4


def test_at_most_six_dependents(client, auth, fake_db):
    def add(name):
        return client.post(f"{BASE}/patients/dependents", headers=auth, json={**KAVYA, "first_name": name})

    for name in ("A", "B", "C", "D"):  # there are two already
        assert add(name).status_code == 201
    refused = add("E")
    assert_error(refused, 409, "DEPENDENT_LIMIT")
    assert "6" in refused.json()["message"]
    assert add("D").status_code == 200  # a repeated request still gets its answer
    assert len(fake_db.patients) == 8


@pytest.mark.parametrize("relationship,gender,saved", [
    ("SPOUSE", "Female", "SPOUSE"), ("OTHER", "Male", "OTHER"),
    ("CHILD", "Male", "SON"), ("CHILD", "Female", "DAUGHTER"), ("CHILD", "Other", "CHILD"),
    ("PARENT", "Male", "FATHER"), ("PARENT", "Female", "MOTHER"), ("PARENT", "Other", "PARENT"),
])
def test_relationships_of_the_app(client, auth, relationship, gender, saved):
    r = client.post(f"{BASE}/patients/dependents", headers=auth, json={
        **KAVYA, "relationship": relationship, "gender": gender})
    assert (r.status_code, r.json()["relationship"]) == (201, saved)


def test_relationship_follows_a_corrected_gender(client, auth, fake_db):
    for pid, gender, relationship in ((3, "Female", "DAUGHTER"), (3, "Other", "CHILD"), (3, "Male", "SON"),
                                      (2, "Male", "SPOUSE")):
        r = client.put(f"{BASE}/patients/{pid}", headers=auth, json={"gender": gender})
        assert (r.status_code, r.json()["relationship"]) == (200, relationship)


def test_the_chat_has_a_label_for_every_relationship():
    from mobile_api.services import chat_booking, patient_scope
    assert set(chat_booking._RELATION_LABELS) == set(patient_scope.RELATIONSHIPS)


def test_dependent_belongs_to_the_signed_in_account_only(client, auth, fake_db):
    """The owner comes from the token: an owner in the body is ignored."""
    r = client.post(f"{BASE}/patients/dependents", headers=auth, json={
        **KAVYA, "guardian_patient_id": 50, "guardian_phone": OTHER_PHONE, "phone": OTHER_PHONE, "id": 50})
    new_id = r.json()["id"]
    saved = dict(row(fake_db, new_id))
    assert (r.status_code, saved["guardian_patient_id"], saved["phone"]) == (201, 1, PHONE)

    other = {"Authorization": f"Bearer {token_service.make_access_token(OTHER_PHONE, 50)}"}
    assert_error(client.get(f"{BASE}/patients/{new_id}", headers=other), 403, "FORBIDDEN_PATIENT")
    assert_error(client.put(f"{BASE}/patients/{new_id}", headers=other, json={"first_name": "Hacked"}),
                 403, "FORBIDDEN_PATIENT")
    assert new_id not in [p["id"] for p in client.get(f"{BASE}/patients", headers=other).json()["patients"]]
    assert row(fake_db, new_id) == saved


def test_cannot_add_yourself(client, auth, fake_db):
    me = {**KAVYA, "first_name": "Ravi", "date_of_birth": "1985-02-03"}
    assert_error(client.post(f"{BASE}/patients/dependents", headers=auth, json=me), 422, "VALIDATION_ERROR")
    assert len(fake_db.patients) == 4


@pytest.mark.parametrize("relationship", ["COUSIN", "SELF", "", "daughter", None])
def test_bad_relationship(client, auth, fake_db, relationship):
    r = client.post(f"{BASE}/patients/dependents", headers=auth, json={**KAVYA, "relationship": relationship})
    assert_error(r, 422, "VALIDATION_ERROR")
    assert r.json()["message"].startswith("relationship:")
    assert len(fake_db.patients) == 4


@pytest.mark.parametrize("change", [
    {"first_name": "  "}, {"first_name": "123"}, {"first_name": "x" * 51}, {"gender": "Unknown"},
    {"date_of_birth": "2026-12-16"}, {"date_of_birth": "1906-12-14"}, {"date_of_birth": "2026-02-30"},
    {"date_of_birth": "04/05/2018"}, {"date_of_birth": 1500000000}, {"date_of_birth": None},
])
def test_add_dependent_bad_input(client, auth, fake_db, change):
    r = client.post(f"{BASE}/patients/dependents", headers=auth, json={**KAVYA, **change})
    assert_error(r, 422, "VALIDATION_ERROR")
    assert "Value error" not in r.json()["message"]
    assert len(fake_db.patients) == 4


def test_newborn_and_single_name(client, auth):
    baby = {**KAVYA, "date_of_birth": TODAY.isoformat(), "gender": "female"}
    del baby["last_name"]
    r = client.post(f"{BASE}/patients/dependents", headers=auth, json=baby)
    assert r.status_code == 201
    assert (r.json()["name"], r.json()["gender"]) == ("Kavya", "Female")


# ── update ──

def test_update_allowed_fields(client, auth, fake_db):
    changes = {"first_name": "Arjun", "last_name": "Kumar", "date_of_birth": "2012-01-31", "gender": "Male",
               "email": "arun@example.com"}
    r = client.put(f"{BASE}/patients/3", headers=auth, json=changes)
    assert r.status_code == 200
    assert {k: r.json()[k] for k in changes} == changes
    assert r.json()["relationship"] == "SON"
    assert row(fake_db, 3)["last_name"] == "Kumar"


def test_update_leaves_other_fields_alone(client, auth, fake_db):
    before = dict(row(fake_db, 3))
    r = client.put(f"{BASE}/patients/3", headers=auth, json={
        "last_name": "Raman", "phone": OTHER_PHONE, "whatsapp_number": OTHER_PHONE, "status": "INACTIVE",
        "guardian_patient_id": 50, "id": 50, "patient_code": "PT00050"})
    assert r.status_code == 200
    assert row(fake_db, 3) == {**before, "last_name": "Raman"}


@pytest.mark.parametrize("change", [
    {"first_name": "New"}, {"last_name": "New"}, {"date_of_birth": "1990-01-01"}, {"gender": "Other"}])
def test_put_does_not_change_the_main_patient(client, auth, fake_db, change):
    before = dict(row(fake_db, 1))
    assert_error(client.put(f"{BASE}/patients/1", headers=auth, json=change), 422, "VALIDATION_ERROR")
    assert row(fake_db, 1) == before


def test_update_cannot_make_a_duplicate(client, auth, fake_db):
    new_id = client.post(f"{BASE}/patients/dependents", headers=auth, json=KAVYA).json()["id"]
    before = dict(row(fake_db, 3))
    same = {"first_name": " KAVYA", "last_name": "rao", "date_of_birth": KAVYA["date_of_birth"]}
    assert_error(client.put(f"{BASE}/patients/3", headers=auth, json=same), 409, "DUPLICATE_PATIENT")
    assert row(fake_db, 3) == before
    # Saving a patient without changes is not a duplicate of itself.
    assert client.put(f"{BASE}/patients/{new_id}", headers=auth, json=same).status_code == 200


def test_email_can_be_cleared(client, auth, fake_db):
    for value in (None, ""):
        row(fake_db, 1)["email"] = "ravi@example.com"
        assert client.put(f"{BASE}/patients/1", headers=auth, json={"email": value}).status_code == 200
        assert row(fake_db, 1)["email"] is None


@pytest.mark.parametrize("body", [
    {}, {"phone": OTHER_PHONE}, {"date_of_birth": "2026-12-16"}, {"first_name": ""}, {"first_name": None},
    {"gender": None}, {"email": "not-an-email"}, {"gender": "X"},
])
def test_update_bad_input(client, auth, fake_db, body):
    before = dict(row(fake_db, 3))
    assert_error(client.put(f"{BASE}/patients/3", headers=auth, json=body), 422, "VALIDATION_ERROR")
    assert row(fake_db, 3) == before


def test_whatsapp_lookup_cache_is_cleared(client, auth):
    for call in (lambda: client.put(f"{BASE}/patients/3", headers=auth, json={"last_name": "R"}),
                 lambda: client.post(f"{BASE}/patients/dependents", headers=auth, json=KAVYA)):
        cache_service.set_cache("pat_phone_9810009201", ["stale"])
        assert call().status_code in (200, 201)
        assert cache_service.get_cache("pat_phone_9810009201") is None


# ── repo guard (the fake replaces repo functions, so keep a reference to the real one) ──

REAL_PATIENT_UPDATE = repo.patient_update


def test_repo_refuses_other_columns():
    with pytest.raises(ValueError):
        REAL_PATIENT_UPDATE(None, 1, {"phone": OTHER_PHONE})
