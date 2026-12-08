import datetime
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assistant
import db_store
import productivity
import server
import voice
from lifecycle import (
    AssistantState,
    LifecycleManager,
    is_directed_app_shutdown,
    is_directed_goodbye,
    lifecycle,
)
from tests.test_whatsapp_and_db import FakeWhatsAppDriver
from whatsapp_service import WhatsAppService


@pytest.fixture
def clean_lifecycle(tmp_path, monkeypatch):
    db_file = tmp_path / "lifecycle_test.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    db_store.init_db(str(db_file))
    lifecycle.init_from_settings()
    lifecycle._last_wake_ts = 0.0
    lifecycle._wake_debounce_sec = 1.8
    lifecycle.touch_activity()
    yield db_file
    productivity.shutdown_scheduler()


@pytest.mark.parametrize(
    "phrase",
    [
        "Bye",
        "Goodbye",
        "Good night",
        "See you",
        "Exit",
        "Stop listening",
        "Go to sleep",
        "That's all",
        "Talk to you later",
        "Bas Bhumi",
        "Ab so jao",
        "Chalo bye",
        "Band ho jao",
        "Hey Bhumi, ab so jao",
        "Ok Bhumi goodbye",
        "बाय",
        "गुड बाय",
        "गुड नाइट",
        "अब सो जाओ",
        "बंद हो जाओ",
        "बस भूमि",
        "चलो बाय",
        "सुनना बंद करो",
    ],
)
def test_all_english_hindi_hinglish_goodbye_phrases(clean_lifecycle, phrase):
    assert is_directed_goodbye(phrase) is True
    assert is_directed_app_shutdown(phrase) is False


@pytest.mark.parametrize(
    "non_goodbye",
    [
        'He said "good night" to everyone',
        "Rahul told me bye at the station yesterday",
        "Mummy ko good night bhej do",
        "Play goodbye song on youtube",
        "What does good night mean in Hindi?",
        "Friend texted see you later on WhatsApp",
        "Save a note saying talk to you later",
        "Close application",
        "Shut down BHUMI",
    ],
)
def test_background_and_quoted_goodbye_words_ignored(clean_lifecycle, non_goodbye):
    assert is_directed_goodbye(non_goodbye) is False


def test_goodbye_locks_to_wake_word_only_and_wake_reactivates_fresh_session(clean_lifecycle):
    first_session = lifecycle.get_snapshot()["session_id"]

    res = assistant.handle_query("Ab so jao Bhumi", speak_output=False)
    assert res["success"] is True
    assert res["sleep_mode"] is True
    assert res["wake_locked"] is True
    assert res["stop_continuous_listening"] is True
    assert res["exit"] is False
    assert res["lifecycle_state"] == AssistantState.WAKE_WORD_ONLY.value

    # Passive background conversation MUST NOT wake or run commands
    bg1 = assistant.handle_query("what time is it right now", speak_output=False, input_source="voice_passive")
    assert bg1["ignored"] is True
    assert bg1["wake_locked"] is True

    bg2 = assistant.handle_query("bhumi ka matlab kya hota hai", speak_output=False, input_source="voice_passive")
    assert bg2["ignored"] is True

    # Single-word "Bhumi" / "भूमि" wakes cleanly while casual third-person mention is rejected
    assert voice.extract_wake_command("bhumi acha naam hai", strict=True)[0] is False
    assert voice.extract_wake_command("Bhumi", strict=True)[0] is True
    assert voice.extract_wake_command("Hey Bhumi", strict=True)[0] is True
    assert voice.extract_wake_command("भूमि", strict=True)[0] is True

    # Configured single-word wake phrase reactivates a fresh ACTIVE_CONVERSATION session
    wake_res = assistant.handle_query("Bhumi", speak_output=False, input_source="voice_wake")
    assert wake_res["success"] is True
    assert wake_res["wake_only"] is True
    assert wake_res["lifecycle_state"] == AssistantState.ACTIVE_CONVERSATION.value
    new_session = lifecycle.get_snapshot()["session_id"]
    assert new_session != first_session

    # Continuous ordinary conversation works again once awake
    follow = assistant.handle_query("what is current time", speak_output=False, input_source="voice_passive")
    assert follow.get("ignored") is not True
    assert follow["success"] is True


def test_duplicate_wake_word_triggers_debounced(clean_lifecycle):
    lifecycle.begin_goodbye()
    lifecycle.complete_goodbye_to_sleep()

    ok1, reason1 = lifecycle.try_activate_from_wake_word("Hey Bhumi")
    assert ok1 is True and reason1 == "activated"

    # Immediate duplicate within debounce window is dropped safely
    ok2, reason2 = lifecycle.try_activate_from_wake_word("Hey Bhoomi")
    assert ok2 is False and reason2 == "duplicate_wake_debounced"

    # Once debounce window expires, wake trigger succeeds again
    lifecycle._last_wake_ts -= 3.0
    ok3, _ = lifecycle.try_activate_from_wake_word("Hey Bhumi")
    assert ok3 is True


def test_notifications_silent_in_sleep_and_dnd_unless_critical_exception(clean_lifecycle):
    # Active mode allows normal notifications
    assert lifecycle.should_speak_notification("general") is True
    assert lifecycle.should_speak_notification("whatsapp") is True

    # Enter WAKE_WORD_ONLY sleep mode
    lifecycle.begin_goodbye()
    lifecycle.complete_goodbye_to_sleep()

    assert lifecycle.should_speak_notification("whatsapp") is False
    assert lifecycle.should_speak_notification("reminder", critical=True) is False
    assert lifecycle.should_emit_desktop_notification("reminder", critical=True) is False

    # Reminder executes silently in DB while sleeping
    past = datetime.datetime.now() - datetime.timedelta(seconds=3)
    rid = db_store.add_reminder("Evening medicine", past, status="pending")
    productivity._fire_reminder_by_id(rid)
    rems = productivity.list_reminders()
    assert any(x["id"] == rid and x["status"] == "triggered" for x in rems)
    notifs = productivity.pop_pending_notifications()
    assert notifs and notifs[-1]["silent"] is True

    # WhatsApp poller in sleep mode records silently without speaking
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver()
    drv.chats = [{"title": "Amit", "lastMessage": "Ping during sleep", "timestamp": "23:10", "unreadCount": 1}]
    svc.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", True)
    poll_out = svc.poll_once(speak_incoming=True)
    assert len(poll_out["new_messages"]) == 1

    # Opt-in critical reminder exception works in sleep mode, still stays silent in DND
    db_store.set_setting("allow_critical_reminders_during_sleep", True)
    assert lifecycle.should_speak_notification("reminder", critical=True) is True
    assert lifecycle.should_speak_notification("whatsapp", critical=False) is False

    lifecycle.enter_do_not_disturb(True)
    assert lifecycle.state == AssistantState.DO_NOT_DISTURB
    assert lifecycle.should_speak_notification("reminder", critical=True) is False


def test_sleep_vs_app_shutdown_confirmation_and_safe_restart(clean_lifecycle):
    # Reminder present -> app shutdown must ask confirmation instead of exiting silently
    future = datetime.datetime.now() + datetime.timedelta(minutes=20)
    db_store.add_reminder("Important meeting", future, status="pending")

    ask_exit = assistant.handle_query("Shut down BHUMI", speak_output=False)
    assert ask_exit["success"] is False
    assert ask_exit.get("require_confirmation") is True
    assert lifecycle.state != AssistantState.APPLICATION_SHUTDOWN

    # Confirming shuts down lifecycle & scheduler safely
    conf = assistant.handle_query("haan confirm", speak_output=False)
    assert conf["success"] is True
    assert conf["data"]["app_exit"] is True
    assert lifecycle.state == AssistantState.APPLICATION_SHUTDOWN

    # Simulate application restart honoring start_in_standby setting
    db_store.set_setting("dnd_enabled", False)
    db_store.set_setting("start_in_standby", True)
    restarted = LifecycleManager()
    assert restarted.init_from_settings() == AssistantState.WAKE_WORD_ONLY


def test_api_lifecycle_tts_silence_and_sleep_routes(clean_lifecycle):
    with TestClient(server.app) as client:
        # Reset settings to active conversation
        client.post("/api/lifecycle/wake")
        assert client.get("/api/lifecycle/state").json()["state"] == "ACTIVE_CONVERSATION"

        # Goodbye via /api/command locks backend to WAKE_WORD_ONLY
        bye_res = client.post("/api/command", json={"query": "Goodbye", "speak_output": False})
        assert bye_res.status_code == 200
        assert bye_res.json()["sleep_mode"] is True
        assert bye_res.json()["lifecycle_state"] == "WAKE_WORD_ONLY"

        # Non-farewell TTS is blocked with 204 during sleep standby
        tts_blocked = client.get("/api/tts?text=Hello")
        assert tts_blocked.status_code == 204

        # Passive voice command in sleep mode is ignored without side effects
        passive = client.post("/api/command", json={"query": "open youtube", "input_source": "voice_passive"})
        assert passive.status_code == 200
        assert passive.json()["ignored"] is True

        # Wake word reactivates session cleanly
        wake = client.post("/api/command", json={"query": "Hey Bhumi", "input_source": "voice_wake"})
        assert wake.status_code == 200
        assert wake.json()["lifecycle_state"] == "ACTIVE_CONVERSATION"

        # Manual mute & DND endpoints
        assert client.post("/api/lifecycle/dnd?enabled=true").json()["state"] == "DO_NOT_DISTURB"
        assert client.post("/api/lifecycle/mute?muted=true").json()["manual_mute"] is True
        assert client.get("/api/tts?text=Hello").status_code == 204
