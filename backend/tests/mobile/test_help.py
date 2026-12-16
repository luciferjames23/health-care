"""Hospital information, the front desk, the emergency number and call-back requests (contract #27)."""
import logging
import re
from datetime import timedelta

import pytest

from mobile_api.services import callback_service, chat_help, chat_texts, token_service
from test_chat import EMERGENCY, PHONE, STRANGER, agent, chat, is_call_card, states  # noqa: F401 - fixtures

URL = "/api/mobile/v1/callbacks"
DESK, URGENT, MAP = "+910000000001", "+910000000002", "https://maps.example.org/?q=1"
LANGUAGES = ["en", "ta", "hi", "te", "ml", "kn", "ur"]
SETTINGS = {"EMERGENCY_PHONE": URGENT, "SUPPORT_PHONE": DESK, "ADDRESS": "1 Example Street", "MAP_URL": MAP,
            "VISITING_HOURS": "4 to 7 pm", "OPD_HOURS": "9 am to 5 pm", "FACILITIES": "Pharmacy,Laboratory"}


@pytest.fixture(autouse=True)
def hospital(monkeypatch, clock):
    for name, value in SETTINGS.items():
        monkeypatch.setenv(f"HOSPITAL_{name}", value)
    monkeypatch.setattr(callback_service, "_now", clock)


@pytest.fixture
def no_settings(monkeypatch):
    for name in SETTINGS:
        monkeypatch.delenv(f"HOSPITAL_{name}")


@pytest.fixture
def ask(client, agent):  # noqa: F811
    def post(phone=PHONE, **body):
        headers = {"Authorization": f"Bearer {token_service.make_access_token(phone, 1)}"}
        return client.post(URL, headers=headers, json={"patient_id": 1, "preferred_time": "NOW", **body})
    return post


def reply(response):
    assert response.status_code == 200, response.text
    return response.json()["reply"]


def ids(answer):
    return [q["id"] for q in answer["quick_replies"]]


def links(card):
    return [(link["kind"], link.get("target")) for link in card["links"]]


def saved(fake_db):
    return [(c["patient_id"], c["phone"], c["preferred_time"], c["note"], c["status"]) for c in fake_db.callbacks]


# ── the endpoint ──

def test_a_request_is_saved_and_the_front_desk_is_told(ask, fake_db):
    r = ask(patient_id=2, preferred_time="MORNING", note="  About a bill ")
    assert (r.status_code, r.json()) == (201, {"id": 1, "patient_id": 2, "preferred_time": "MORNING", "status": "NEW"})
    assert saved(fake_db) == [(2, PHONE, "MORNING", "About a bill", "NEW")]
    (entry,) = fake_db.escalations
    assert (entry["request_id"], entry["patient_id"]) == (1, 2) and entry["conversation_id"]
    assert entry["details"] == "Preferred time: Morning\nNote: About a bill"


@pytest.mark.parametrize("note", [None, "", "   "])
def test_the_note_is_optional(ask, fake_db, note):
    assert ask(note=note).status_code == 201
    assert fake_db.callbacks[0]["note"] is None and fake_db.escalations[0]["details"] == "Preferred time: Now"


def test_three_requests_per_hour_and_account(ask, fake_db, clock):
    assert [ask(patient_id=p).status_code for p in (1, 2, 1, 2)] == [201, 201, 201, 429]
    assert ask().json()["error_code"] == "RATE_LIMITED"
    assert len(fake_db.callbacks) == len(fake_db.escalations) == 3
    assert ask(phone=STRANGER, patient_id=50).status_code == 201  # an own limit
    clock.advance(minutes=61)
    assert ask().status_code == 201


@pytest.mark.parametrize("patient_id", [50, 99999])
def test_only_for_patients_of_the_account(ask, fake_db, patient_id):
    r = ask(patient_id=patient_id)
    assert (r.status_code, r.json()["error_code"]) == (403, "FORBIDDEN_PATIENT")
    assert fake_db.callbacks == fake_db.escalations == fake_db.conversations == []


@pytest.mark.parametrize("body", [{"preferred_time": "NIGHT"}, {"preferred_time": None}, {"patient_id": 0},
                                  {"note": "x" * 201}])
def test_bad_input(ask, fake_db, body):
    r = ask(**body)
    assert (r.status_code, r.json()["error_code"]) == (422, "VALIDATION_ERROR") and fake_db.callbacks == []


def test_it_is_saved_also_when_the_dashboard_entry_fails_and_nothing_personal_is_logged(
        ask, fake_db, monkeypatch, caplog):
    def fail(*args):
        raise RuntimeError(f"{PHONE} Secretnote")
    monkeypatch.setattr(callback_service.repo, "callback_notify", fail)
    caplog.set_level(logging.DEBUG)
    assert ask(note="Secretnote").status_code == 201
    assert len(fake_db.callbacks) == 1 and "RuntimeError" in caplog.text
    assert "Secretnote" not in caplog.text and PHONE not in caplog.text


# ── cards in the chat ──

@pytest.mark.parametrize("body", [{"quick_reply_id": "btn_hosp_info"}, {"text": "Hospital Information"}])
def test_hospital_information(chat, agent, body):  # noqa: F811
    answer = reply(chat(**body))
    (card,) = answer["cards"]
    assert [row["value"] for row in card["rows"]] == [
        "1 Example Street", "9 am to 5 pm", "4 to 7 pm", "Pharmacy, Laboratory", DESK, URGENT]
    assert links(card) == [("map", MAP), ("call", DESK), ("help", None)]
    assert ids(answer) == ["btn_cat_staff", "btn_book_appt", "btn_main_menu"]
    assert agent.calls == [] and chat.history().json()[-1]["cards"] == [card]


def test_missing_values_have_no_row_and_no_button(chat, no_settings):  # noqa: F811
    (info,) = reply(chat(quick_reply_id="btn_hosp_info"))["cards"]
    (staff,) = reply(chat(quick_reply_id="btn_cat_staff"))["cards"]
    for card in (info, staff):
        assert card["rows"] == [] and links(card) == [("help", None)]


@pytest.mark.parametrize("body", [{"quick_reply_id": "btn_cat_staff"}, {"quick_reply_id": "btn_talk_staff_exec"},
                                  {"text": "Talk to hospital staff"}, {"text": "स्टाफ से बात करें", "language": "hi"}])
def test_talk_to_staff(chat, agent, body):  # noqa: F811
    answer = reply(chat(**body))
    assert links(answer["cards"][0]) == [("call", DESK), ("help", None)]
    assert ids(answer) == ["hs_callback", "btn_main_menu"] and agent.calls == []


@pytest.mark.parametrize("text", ["I want to talk to staff about my bill", "hospital timings"])
def test_questions_still_go_to_the_agent(chat, agent, text):  # noqa: F811
    chat(text)
    assert len(agent.calls) == 1


@pytest.mark.parametrize("language", LANGUAGES)
def test_fixed_texts_in_every_language(chat, language):  # noqa: F811
    answers = [reply(chat(quick_reply_id=b, language=language)) for b in (
        "btn_hosp_info", "btn_cat_staff", "hs_callback", "hs_patient_1", "hs_time_1_NOW", "hs_skip")]
    for answer in answers:
        words = [answer["text"], *(q["title"] for q in answer["quick_replies"] if not q["id"].startswith("hs_patient"))]
        for card in answer["cards"]:
            words += [card["title"], *(r["label"] for r in card["rows"]), *(link["title"] for link in card["links"])]
        assert not any(re.search(r"[*_`#{}]", word) for word in words)
        if language != "en":
            assert not any(word.isascii() for word in words), words


# ── call back in the chat ──

def to_note(chat, patient_id=2):  # noqa: F811
    assert ids(reply(chat(quick_reply_id="hs_callback"))) == [
        "hs_patient_1", "hs_patient_2", "hs_patient_3", "hs_cancel"]
    times = reply(chat(quick_reply_id=f"hs_patient_{patient_id}"))
    assert ids(times)[:4] == [f"hs_time_{patient_id}_{t}" for t in ("NOW", "MORNING", "AFTERNOON", "EVENING")]
    answer = reply(chat(quick_reply_id=f"hs_time_{patient_id}_EVENING"))
    assert "Do not write medical details here" in answer["text"] and ids(answer) == ["hs_skip", "hs_cancel"]


@pytest.mark.parametrize("body,note", [({"quick_reply_id": "hs_skip"}, None),
                                       ({"text": "Please book appointment forms"}, "Please book appointment forms")])
def test_request_inside_the_chat(chat, agent, fake_db, body, note):  # noqa: F811
    to_note(chat)
    assert reply(chat(**body))["text"] == chat_texts.CALLBACK_SAVED
    assert saved(fake_db) == [(2, PHONE, "EVENING", note, "NEW")]
    assert fake_db.escalations[0]["conversation_id"] == fake_db.conversations[0]["id"]
    chat(quick_reply_id="hs_skip")  # a second tap
    chat("thanks")  # no longer the note
    assert len(fake_db.callbacks) == 1 and len(agent.calls) == 1


def test_one_patient_is_not_asked_for(chat, fake_db):  # noqa: F811
    fake_db.patients = [p for p in fake_db.patients if p["id"] in (1, 50)]
    assert ids(reply(chat(quick_reply_id="hs_callback")))[0] == "hs_time_1_NOW"


def test_a_long_note_is_asked_again(chat, fake_db):  # noqa: F811
    to_note(chat)
    assert reply(chat("x" * 201))["text"] == chat_texts.NOTE_TOO_LONG and fake_db.callbacks == []
    chat("x" * 200)
    assert len(fake_db.callbacks) == 1


@pytest.mark.parametrize("leaving", [{"quick_reply_id": "hs_cancel"}, {"text": "cancel"},
                                     {"quick_reply_id": "btn_main_menu"}, {"quick_reply_id": "hs_callback"},
                                     {"text": "I can't breathe"}])
def test_after_leaving_the_next_text_is_not_the_note(chat, agent, fake_db, leaving):  # noqa: F811
    to_note(chat)
    agent.answers = [EMERGENCY] if leaving.get("text") == "I can't breathe" else []
    chat(**leaving)
    chat("hello")
    assert fake_db.callbacks == []


def test_the_limit_is_shared_with_the_help_screen(chat, ask, fake_db):  # noqa: F811
    for _ in range(3):
        ask()
    to_note(chat)
    assert reply(chat("note"))["text"] == chat_texts.CALLBACK_LIMIT and len(fake_db.callbacks) == 3


@pytest.mark.parametrize("button", ["hs_patient_50", "hs_time_50_NOW"])
def test_other_patients_are_refused_in_the_chat(chat, fake_db, button):  # noqa: F811
    r = chat(quick_reply_id=button)
    assert (r.status_code, r.json()["error_code"]) == (403, "FORBIDDEN_PATIENT") and fake_db.flows == {}


# ── emergency ──

def test_an_emergency_word_shows_the_call_button(chat, agent):  # noqa: F811
    agent.answers = [EMERGENCY]
    answer = reply(chat("I can't breathe"))
    assert answer["text"] == EMERGENCY["response"] and is_call_card(answer["cards"])
    assert links(answer["cards"][0]) == [("call", URGENT)]


@pytest.mark.parametrize("patient_id", [1, 3])  # 3: without the agent
def test_the_call_button_falls_back_to_112(chat, agent, no_settings, patient_id):  # noqa: F811
    agent.answers = [EMERGENCY] * 2
    (card,) = reply(chat("I can't breathe", patient_id=patient_id))["cards"]
    assert card["title"] == chat_texts.LOCAL_EMERGENCY and links(card) == [("call", "112")]


def test_times_match_the_service():
    assert set(chat_help.TIMES) == set(callback_service.TIMES)
