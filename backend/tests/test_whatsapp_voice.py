"""
Tests for the WhatsApp voice-message path (api/whatsapp_routes.py).

All external I/O (Meta Graph API, STT providers, agent core, PostgreSQL) is stubbed,
so these run offline:  cd backend && python -m pytest tests -q
"""
import os
import sys
import threading
import time

import pytest
from fastapi import BackgroundTasks

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import api.whatsapp_routes as routes  # noqa: E402


class Recorder:
    """Captures outbound WhatsApp sends in call order."""

    def __init__(self):
        self.calls = []

    def __call__(self, name):
        def _send(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return {"success": True, "message_id": f"wamid.out.{len(self.calls)}"}
        return _send

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def env(monkeypatch, tmp_path):
    rec = Recorder()
    audio_file = tmp_path / "download_media123.ogg"
    audio_file.write_bytes(b"OggS-fake-voice-bytes")

    monkeypatch.setattr(routes.whatsapp_client, "send_button_message", rec("button"))
    monkeypatch.setattr(routes.whatsapp_client, "send_text_message", rec("text"))
    monkeypatch.setattr(routes.whatsapp_client, "send_audio_message", rec("audio"))
    monkeypatch.setattr(routes.whatsapp_client, "send_typing_indicator", rec("typing"))
    monkeypatch.setattr(routes.whatsapp_client, "download_media", lambda media_id: str(audio_file))
    monkeypatch.setattr(routes, "record_whatsapp_message_id", lambda *a, **k: None)
    monkeypatch.setattr(routes, "record_outbound_wamid", lambda *a, **k: None)
    monkeypatch.setattr(routes, "_get_session_language", lambda session_id: "ENGLISH")
    monkeypatch.setattr(routes.agent_service, "log_message_to_db", lambda *a, **k: None)
    return {"rec": rec, "audio_file": audio_file, "mp": monkeypatch}


def _set_stt(monkeypatch, fn):
    class _Provider:
        def transcribe(self, path, language=None):
            return fn(path)
    monkeypatch.setattr(routes.speech_to_text, "get_stt_provider", lambda: _Provider())


def _stt_ok(text="I want to book an appointment", lang="ENGLISH"):
    return lambda path: {"success": True, "text": text, "language": lang, "confidence": 0.98, "error": None}


def _stt_fail(path):
    return {"success": False, "text": "", "language": "ENGLISH", "confidence": 0.0, "error": "GROQ_STT_FAILED"}


def _audio_payload(msg_id="wamid.voice.1", media_id="media123"):
    return {"entry": [{"changes": [{"value": {"messages": [{
        "from": "919000000001", "id": msg_id, "type": "audio",
        "audio": {"id": media_id, "mime_type": "audio/ogg; codecs=opus"}
    }]}}]}]}


def _text_payload(msg_id="wamid.text.1", interactive=False):
    msg = {"from": "919000000001", "id": msg_id}
    if interactive:
        msg.update({"type": "interactive", "interactive": {"type": "list_reply", "list_reply": {"id": "btn_cat_appts", "title": "Appointments"}}})
    else:
        msg.update({"type": "text", "text": {"body": "hi"}})
    return {"entry": [{"changes": [{"value": {"messages": [msg]}}]}]}


# ---------------------------------------------------------------------------
# Webhook dispatch
# ---------------------------------------------------------------------------
@pytest.fixture
def webhook(monkeypatch, tmp_path):
    monkeypatch.setattr(routes, "claim_inbound_wamid", lambda msg_id: True)
    monkeypatch.setattr(routes, "get_or_create_whatsapp_session", lambda num: "SESS-1")
    monkeypatch.setattr(routes, "backend_dir", str(tmp_path))  # keep the webhook audit log out of backend/scratch


def test_audio_webhook_returns_immediately_and_queues_typing_before_voice(webhook, monkeypatch):
    def _must_not_run_inline(*a, **k):
        raise AssertionError("voice pipeline must not run inside the webhook request")
    monkeypatch.setattr(routes, "process_voice_reply", _must_not_run_inline)

    tasks = BackgroundTasks()
    started = time.perf_counter()
    result = routes.handle_whatsapp_webhook(_audio_payload(), tasks)
    elapsed = time.perf_counter() - started

    assert result["status"] == "success"
    assert result["detail"] == "Voice message queued"
    assert elapsed < 1.0
    funcs = [t.func for t in tasks.tasks]
    assert funcs[0] is routes.whatsapp_client.send_typing_indicator
    assert funcs[1] is _must_not_run_inline
    assert tasks.tasks[0].args == ("wamid.voice.1",)


def test_duplicate_audio_webhook_queues_nothing(webhook, monkeypatch):
    monkeypatch.setattr(routes, "claim_inbound_wamid", lambda msg_id: False)
    tasks = BackgroundTasks()
    result = routes.handle_whatsapp_webhook(_audio_payload(), tasks)
    assert result["detail"] == "Duplicate message ignored"
    assert tasks.tasks == []


def test_interactive_webhook_still_dispatches_to_reply_pipeline(webhook):
    tasks = BackgroundTasks()
    routes.handle_whatsapp_webhook(_text_payload(interactive=True), tasks)
    funcs = [t.func for t in tasks.tasks]
    assert funcs == [routes.whatsapp_client.send_typing_indicator, routes.process_and_send_reply]
    assert tasks.tasks[1].args == ("SESS-1", "919000000001", "wamid.text.1", "Appointments", "btn_cat_appts")


def test_text_webhook_still_uses_aggregator(webhook, monkeypatch):
    seen = {}

    def _add(phone, text, metadata=None):
        seen.update(phone=phone, text=text)
        return None  # buffered within the aggregation window
    monkeypatch.setattr(routes._aggregator, "add", _add)
    tasks = BackgroundTasks()
    routes.handle_whatsapp_webhook(_text_payload(), tasks)
    assert seen == {"phone": "919000000001", "text": "hi"}
    assert [t.func for t in tasks.tasks] == [routes.whatsapp_client.send_typing_indicator]


# ---------------------------------------------------------------------------
# Voice pipeline
# ---------------------------------------------------------------------------
def test_voice_success_reuses_text_reply_pipeline(env):
    _set_stt(env["mp"], _stt_ok("नमस्ते", "HINDI"))
    captured = {}

    def _reply(session, num, msg_id, text, button_id=None, language_override=None):
        captured.update(session=session, num=num, msg_id=msg_id, text=text, lang=language_override)
        return {"response": "Hello", "intent": "GREETING", "language": "HINDI"}
    env["mp"].setattr(routes, "process_and_send_reply", _reply)

    res = routes.process_voice_reply("SESS-1", "919000000001", "wamid.voice.1", {"id": "media123"})

    assert res["status"] == "success"
    assert res["transcript"] == "नमस्ते"
    assert captured == {"session": "SESS-1", "num": "919000000001", "msg_id": "wamid.voice.1", "text": "नमस्ते", "lang": "HINDI"}
    # Mock TTS is simulated: no silent audio clip is uploaded/sent to the patient.
    assert "audio" not in env["rec"].names()
    assert not env["audio_file"].exists(), "temp audio must be cleaned up"


def test_voice_stt_failure_sends_localized_fallback(env):
    _set_stt(env["mp"], _stt_fail)
    env["mp"].setattr(routes, "_get_session_language", lambda s: "TAMIL")
    env["mp"].setattr(routes, "process_and_send_reply", lambda *a, **k: pytest.fail("agent must not run"))

    res = routes.process_voice_reply("SESS-1", "919000000001", "wamid.voice.2", {"id": "media123"})

    assert res["status"] == "error"
    assert env["rec"].names() == ["button"]
    assert env["rec"].calls[0][1][1] == routes._VOICE_FALLBACK_MESSAGES["NOT_UNDERSTOOD"]["TAMIL"]


def test_voice_stt_timeout_sends_fallback_within_deadline(env):
    release = threading.Event()

    def _hanging_stt(path):
        release.wait(5)
        return _stt_ok()(path)
    _set_stt(env["mp"], _hanging_stt)
    env["mp"].setattr(routes, "_VOICE_STT_TIMEOUT_SECONDS", 0.3)
    env["mp"].setattr(routes, "process_and_send_reply", lambda *a, **k: pytest.fail("agent must not run"))

    started = time.perf_counter()
    try:
        res = routes.process_voice_reply("SESS-1", "919000000001", "wamid.voice.3", {"id": "media123"})
    finally:
        release.set()
    elapsed = time.perf_counter() - started

    assert res["detail"] == "STT transcription failed"
    assert elapsed < 2.0
    assert env["rec"].names() == ["button"]


def test_voice_download_failure_sends_fallback(env):
    env["mp"].setattr(routes.whatsapp_client, "download_media", lambda media_id: None)
    res = routes.process_voice_reply("SESS-1", "919000000001", "wamid.voice.4", {"id": "media123"})
    assert res["detail"] == "Media download failed"
    assert env["rec"].calls[0][1][1] == routes._VOICE_FALLBACK_MESSAGES["MEDIA_UNAVAILABLE"]["ENGLISH"]


def test_voice_missing_media_id_sends_fallback(env):
    res = routes.process_voice_reply("SESS-1", "919000000001", "wamid.voice.5", {})
    assert res["detail"] == "Missing voice media id"
    assert env["rec"].names() == ["button"]


def test_voice_unexpected_error_still_replies(env):
    _set_stt(env["mp"], _stt_ok())

    def _boom(*a, **k):
        raise RuntimeError("db down")
    env["mp"].setattr(routes.agent_service, "log_message_to_db", _boom)

    res = routes.process_voice_reply("SESS-1", "919000000001", "wamid.voice.6", {"id": "media123"})
    assert res["detail"] == "Voice pipeline error"
    assert env["rec"].names() == ["button"]


def test_voice_agent_failure_gets_single_error_reply(env):
    """When the agent raises, process_and_send_reply sends its own error reply; voice adds none."""
    _set_stt(env["mp"], _stt_ok())

    def _agent_boom(**kwargs):
        raise TimeoutError("LLM timeout")
    env["mp"].setattr(routes.agent_service, "process_agent_message", _agent_boom)

    res = routes.process_voice_reply("SESS-1", "919000000001", "wamid.voice.7", {"id": "media123"})
    assert res["detail"] == "Reply pipeline failed"
    assert env["rec"].names() == ["text"]
