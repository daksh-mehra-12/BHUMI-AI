import datetime
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assistant
import db_store
import priority_tasks
import proactive_engine
import productivity
import server
import voice_models
from lifecycle import AssistantState, lifecycle
from voice_pipeline import AudioPreprocessor, VoiceEngine

IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture
def isolated_v41(tmp_path, monkeypatch):
    db_file = tmp_path / "v41_test.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    db_store.init_db(str(db_file))
    lifecycle.init_from_settings()
    lifecycle._state = AssistantState.ACTIVE_CONVERSATION
    lifecycle.touch_activity()
    proactive_engine.clear_active_proactive_context()
    productivity.pop_pending_notifications()
    yield db_file
    proactive_engine.clear_active_proactive_context()
    productivity.shutdown_scheduler()
    productivity.pop_pending_notifications()


def test_natural_hindi_english_hinglish_reminder_phrases(isolated_v41):
    # 1. "Bhumi, mujhe raat 10 baje medicine yaad dilana"
    r1 = assistant.handle_query("Bhumi, mujhe raat 10 baje medicine yaad dilana", speak_output=False)
    assert r1["success"] is True
    rems = productivity.list_reminders("pending")
    assert any("medicine" in r["task"].lower() for r in rems)
    med = next(r for r in rems if "medicine" in r["task"].lower())
    assert datetime.datetime.fromisoformat(med["trigger_at"]).astimezone(IST).hour == 22

    # 2. "Kal subah 8 baje utha dena"
    r2 = assistant.handle_query("Kal subah 8 baje utha dena", speak_output=False)
    assert r2["success"] is True
    rems = productivity.list_reminders("pending")
    wake_rem = next(r for r in rems if r["id"] != med["id"])
    wake_dt = datetime.datetime.fromisoformat(wake_rem["trigger_at"]).astimezone(IST)
    tomorrow = datetime.datetime.now(IST).date() + datetime.timedelta(days=1)
    assert wake_dt.date() == tomorrow
    assert wake_dt.hour == 8 and wake_dt.minute == 0

    # 3. "30 minutes baad paani yaad dilana"
    before = datetime.datetime.now(IST)
    r3 = assistant.handle_query("30 minutes baad paani yaad dilana", speak_output=False)
    assert r3["success"] is True
    water_rem = [r for r in productivity.list_reminders("pending") if "paani" in r["task"].lower()]
    assert len(water_rem) == 1
    w_dt = datetime.datetime.fromisoformat(water_rem[0]["trigger_at"]).astimezone(IST)
    delta_min = (w_dt - before).total_seconds() / 60.0
    assert 29.0 <= delta_min <= 31.5

    # 4. Weekday with ambiguity ("Sunday ko assignment complete karne ka reminder lagana") -> "5 PM"
    r4 = assistant.handle_query("Sunday ko assignment complete karne ka reminder lagana", speak_output=False)
    assert r4["success"] is False
    assert r4["data"]["require_clarification"] is True
    r4_clar = assistant.handle_query("5 PM", speak_output=False)
    assert r4_clar["success"] is True
    rems = productivity.list_reminders("pending")
    assign_rem = next(r for r in rems if "assignment" in r["task"].lower())
    a_dt = datetime.datetime.fromisoformat(assign_rem["trigger_at"]).astimezone(IST)
    assert a_dt.weekday() == 6  # Sunday
    assert a_dt.hour == 17 and a_dt.minute == 0

    # 5. Recurring ("Har din raat 9 baje DSA practice yaad dilana")
    r5 = assistant.handle_query("Har din raat 9 baje DSA practice yaad dilana", speak_output=False)
    assert r5["success"] is True
    dsa_rem = next(r for r in productivity.list_reminders("pending") if "dsa practice" in r["task"].lower())
    assert dsa_rem["recurrence"] == "daily"
    assert datetime.datetime.fromisoformat(dsa_rem["trigger_at"]).astimezone(IST).hour == 21

    # 6. Exact date with ambiguous 11 baje ("Mujhe <future date> ko 11 baje interview ke liye remind karna") -> "11 AM"
    future_date = datetime.datetime.now(IST).date() + datetime.timedelta(days=5)
    date_phrase = f"{future_date.day} {future_date.strftime('%B')}"
    r6 = assistant.handle_query(f"Mujhe {date_phrase} ko 11 baje interview ke liye remind karna", speak_output=False)
    assert r6["success"] is False
    assert r6["data"]["require_clarification"] is True
    r6_clar = assistant.handle_query("11 AM", speak_output=False)
    assert r6_clar["success"] is True
    iv_rem = next(r for r in productivity.list_reminders("pending") if "interview" in r["task"].lower())
    iv_dt = datetime.datetime.fromisoformat(iv_rem["trigger_at"]).astimezone(IST)
    assert iv_dt.month == future_date.month and iv_dt.day == future_date.day and iv_dt.hour == 11

    # 7. Multiple reminders in one sentence
    r7 = assistant.handle_query("Raat 10 baje vitamins aur kal subah 8 baje walk yaad dilana", speak_output=False)
    assert r7["success"] is True
    assert len(r7["data"]["ids"]) == 2
    all_tasks = [r["task"].lower() for r in productivity.list_reminders("pending")]
    assert any("vitamins" in t for t in all_tasks)
    assert any("walk" in t for t in all_tasks)

    # 8. Real ASR voice reminder quirks ("1247 per Yad dilao", "12:48 per Yad dilaya", "hone par yaad dila diyo")
    r8 = assistant.handle_query("Mujhe Na 1247 per Yad dilao ki khana khana hai", speak_output=False)
    assert r8["success"] is True
    assert r8["category"] == "productivity"
    r8_rem = next(r for r in productivity.list_reminders("pending") if "khana" in r["task"].lower())
    r8_dt = datetime.datetime.fromisoformat(r8_rem["trigger_at"]).astimezone(IST)
    assert r8_dt.minute == 47 and r8_dt.hour in (0, 12)

    r9 = assistant.handle_query("1:15 hone par meeting join yaad dila diyo", speak_output=False)
    assert r9["success"] is True
    assert r9["category"] == "productivity"
    r9_rem = next(r for r in productivity.list_reminders("pending") if "meeting" in r["task"].lower())
    r9_dt = datetime.datetime.fromisoformat(r9_rem["trigger_at"]).astimezone(IST)
    assert r9_dt.minute == 15

    r10 = assistant.handle_query("is time hone par khana yaad dila diyo", speak_output=False)
    assert r10["category"] == "productivity"
    assert r10["data"]["require_clarification"] is True
    r10_clar = assistant.handle_query("1:20 AM", speak_output=False)
    assert r10_clar["success"] is True


def _get_rem(rid: int):
    return next((r for r in db_store.list_reminders_db() if r["id"] == rid), None)


def test_reminder_persistence_recovery_recall_voice_edit_and_real_delivery(isolated_v41):
    # Initialize real APScheduler
    productivity.init_scheduler()

    # Schedule a real reminder ~1.2s in the future and confirm real non-mocked trigger delivery
    soon = datetime.datetime.now(IST) + datetime.timedelta(seconds=1.2)
    created = productivity.set_reminder(
        "drink herbal tea",
        speak_out=False,
        trigger_at=soon,
        delivery_pref="voice_and_desktop",
    )
    assert created["success"] is True
    rem_id = created["id"]

    fired = []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        notes = productivity.pop_pending_notifications()
        for n in notes:
            if n.get("kind") == "reminder" and n.get("meta", {}).get("reminder_id") == rem_id:
                fired.append(n)
        if fired:
            break
        time.sleep(0.2)

    assert len(fired) >= 1, "Scheduled reminder did not fire automatically within timeout"
    row = _get_rem(rem_id)
    assert row["status"] == "triggered"
    assert row["last_notified_at"] is not None

    # Follow-up flow: "Abhi nahi hua" -> "30 minutes" -> re-trigger -> "Haan ho gaya"
    fu1 = assistant.handle_query("Abhi nahi hua", speak_output=False)
    assert fu1["success"] is True
    assert "kitni der" in fu1["message"].lower()

    before_snooze = datetime.datetime.now(IST)
    fu2 = assistant.handle_query("30 minutes", speak_output=False)
    assert fu2["success"] is True
    snoozed_row = _get_rem(rem_id)
    assert snoozed_row["status"] == "pending"
    s_dt = datetime.datetime.fromisoformat(snoozed_row["trigger_at"]).astimezone(IST)
    assert 28.0 <= (s_dt - before_snooze).total_seconds() / 60.0 <= 32.0

    # Add tomorrow medicine & recurring daily walk to verify restart recovery & recall
    tomorrow_dt = (datetime.datetime.now(IST) + datetime.timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
    rec_created = productivity.set_reminder("morning walk", speak_out=False, trigger_at=tomorrow_dt, recurrence="daily")
    med_created = productivity.set_reminder("evening medicine", speak_out=False, trigger_at=tomorrow_dt + datetime.timedelta(hours=11))

    # Simulate restart: shutdown APScheduler, re-init + recover from SQLite
    productivity.shutdown_scheduler()
    productivity.init_scheduler()
    recovered_count = productivity.recover_pending_reminders()
    assert recovered_count >= 3

    # Natural SQLite-grounded recall queries via assistant
    q_all = assistant.handle_query("Saare pending reminders batao", speak_output=False)
    assert q_all["success"] is True and "morning walk" in q_all["message"].lower()
    q_tmr = assistant.handle_query("Kal kya yaad dilana hai?", speak_output=False)
    assert q_tmr["success"] is True and "evening medicine" in q_tmr["message"].lower()
    q_nxt = assistant.handle_query("Mera next reminder kab hai?", speak_output=False)
    assert q_nxt["success"] is True and len(q_nxt["data"]["reminders"]) == 1
    q_med = assistant.handle_query("Kya maine medicine ka reminder lagaya tha?", speak_output=False)
    assert q_med["success"] is True and "medicine" in q_med["message"].lower()

    # Voice snooze and voice delete
    v_snooze = assistant.handle_query("is reminder ko 15 minutes snooze kar do", speak_output=False)
    assert v_snooze["success"] is True
    v_del = assistant.handle_query("medicine reminder delete kar do", speak_output=False)
    assert v_del["success"] is True
    assert _get_rem(med_created["id"]) is None

    # Recurring firing advances next occurrence + follow-up completion stops further followups
    prev_dt = datetime.datetime.fromisoformat(_get_rem(rec_created["id"])["trigger_at"]).astimezone(IST)
    productivity._fire_reminder_by_id(rec_created["id"])
    rec_updated = _get_rem(rec_created["id"])
    assert rec_updated["status"] == "pending"
    next_dt = datetime.datetime.fromisoformat(rec_updated["trigger_at"]).astimezone(IST)
    assert (next_dt - prev_dt).total_seconds() >= 23 * 3600

    # Non-recurring firing sets follow-up state -> "Haan ho gaya" marks completed & clears follow-up
    read_created = productivity.set_reminder("read release notes", speak_out=False, trigger_at=tomorrow_dt + datetime.timedelta(hours=2))
    productivity._fire_reminder_by_id(read_created["id"])
    assert db_store.get_active_reminder_followup()["id"] == read_created["id"]

    fu_done = assistant.handle_query("Haan ho gaya", speak_output=False)
    assert fu_done["success"] is True
    assert _get_rem(read_created["id"])["status"] == "completed"
    assert _get_rem(read_created["id"])["completed_at"] is not None
    assert db_store.get_active_reminder_followup() is None

    # Past-due recovery on startup
    past_dt = datetime.datetime.now(IST) - datetime.timedelta(minutes=10)
    db_store.add_reminder("submit tax form", past_dt)
    productivity.pop_pending_notifications()
    productivity.recover_pending_reminders()
    notes = productivity.pop_pending_notifications()
    assert any("submit tax form" in n["message"].lower() for n in notes)


def test_proactive_companion_engine_and_suppression_rules(isolated_v41):
    # Create an active today priority study task ("DSA practice")
    today_str = priority_tasks._today_ist()
    db_store.add_priority_task(title="DSA practice", priority_level="HIGH", task_date=today_str, order_index=0, category="study")

    # Proactive check-in should initiate with grounded DSA practice context
    res = proactive_engine.evaluate_and_emit(trigger="manual", bypass_cooldown=True)
    assert res["initiated"] is True
    assert "DSA practice" in res["message"]
    assert len(db_store.list_proactive_logs(limit=10)) == 1

    # Low mood resistance -> empathetic 20-minute micro-start offer
    r_mood = assistant.handle_query("Nahi yaar, mood nahi hai", speak_output=False)
    assert r_mood["success"] is True
    assert "20 minutes" in r_mood["message"].lower()

    # Re-create another priority task & test progress reply -> remaining plan offer
    t2 = db_store.add_priority_task(title="System design notes", priority_level="MEDIUM", task_date=today_str, order_index=1, category="study")
    proactive_engine.evaluate_and_emit(trigger="manual", bypass_cooldown=True)
    r_pct = assistant.handle_query("60%", speak_output=False)
    assert r_pct["success"] is True
    assert "40%" in r_pct["message"]
    updated = next(t for t in db_store.list_priority_tasks() if t["id"] == t2["id"])
    assert updated["progress_pct"] == 60

    # Completed task must NOT be proactively prompted again
    db_store.update_priority_task(t2["id"], status="COMPLETED", progress_pct=100)
    t3 = db_store.add_priority_task(title="Finish slides", priority_level="LOW", task_date=today_str, order_index=2, category="study")
    db_store.update_priority_task(t3["id"], status="COMPLETED", progress_pct=100)

    # Suppression checks:
    # 1) Cooldown blocks automatic trigger
    ok, reason = proactive_engine.can_initiate_proactive(trigger="manual", bypass_cooldown=False)
    assert ok is False and "cooldown_active" in reason

    # 2) Busy mode blocks
    proactive_engine.update_proactive_settings({"busy_mode": True})
    ok_busy, reason_busy = proactive_engine.can_initiate_proactive(trigger="manual", bypass_cooldown=True)
    assert ok_busy is False and reason_busy == "busy_mode"
    proactive_engine.update_proactive_settings({"busy_mode": False})

    # 3) DND blocks
    db_store.set_setting("dnd_enabled", True)
    ok_dnd, reason_dnd = proactive_engine.can_initiate_proactive(trigger="manual", bypass_cooldown=True)
    assert ok_dnd is False and reason_dnd == "dnd_or_shutdown"
    db_store.set_setting("dnd_enabled", False)

    # 4) Daily limit enforcement (already sent 2 today)
    proactive_engine.update_proactive_settings({"daily_max": 2})
    ok_cap, reason_cap = proactive_engine.can_initiate_proactive(trigger="manual", bypass_cooldown=True)
    assert ok_cap is False and reason_cap == "daily_limit_reached"


def test_structured_memory_export_reset_and_v41_api_endpoints(isolated_v41):
    # Explicit categorized memory save via natural commands
    p_res = assistant.handle_query("save preference I prefer concise Hinglish answers", speak_output=False)
    assert p_res["success"] is True and p_res["data"]["category"] == "preference"
    g_res = assistant.handle_query("save goal Crack Google SWE interview", speak_output=False)
    assert g_res["success"] is True and g_res["data"]["category"] == "goal"

    # Random conversation should NOT pollute long-term personal memory table
    assistant.handle_query("what time is it", speak_output=False)
    mems = db_store.list_memories()
    assert len(mems) == 2

    with TestClient(server.app) as client:
        # Performance telemetry endpoint
        perf = client.get("/api/performance/metrics")
        assert perf.status_code == 200
        pdata = perf.json()["metrics"]
        assert "startup_ms" in pdata and "process_ram_mb" in pdata

        # Streaming SSE command endpoint
        with client.stream("POST", "/api/command/stream", json={"query": "what time is it"}) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())
            assert '"type": "final"' in body
            assert "Abhi time hai" in body

        # Proactive settings API
        cfg_up = client.post("/api/proactive/settings", json={"updates": {"busy_mode": False, "cooldown_min": 15, "daily_max": 5}})
        assert cfg_up.status_code == 200
        assert cfg_up.json()["settings"]["cooldown_min"] == 15

        # Memory export, command frequency stats, and reset
        exp = client.get("/api/memory/export")
        assert exp.status_code == 200
        assert len(exp.json()["memories"]) == 2

        cmds = client.get("/api/memory/commands")
        assert cmds.status_code == 200
        assert any("what time is it" in c["command_key"] for c in cmds.json()["commands"])

        rst = client.post("/api/memory/reset")
        assert rst.status_code == 200
        assert len(db_store.list_memories()) == 0


def test_audio_dsp_vectorization_and_queue_drop_safety():
    # Verify vectorized STFT log-mel matches shape & finite values rapidly
    samples = np.random.default_rng(7).normal(0, 0.05, size=16000).astype(np.float32)
    mel = voice_models.compute_whisper_log_mel(samples)
    assert mel.shape == (80, 3000)
    assert np.isfinite(mel).all()

    # Verify high-pass preprocessor preserves shape and removes DC offset across streaming frames
    prep = AudioPreprocessor()
    dc_frame = np.ones(480, dtype=np.int16) * 2000
    for _ in range(12):
        out, rms, db_lvl = prep.process_frame(dc_frame, noise_reduction=False)
    assert out.shape == (480,)
    assert abs(float(out.astype(np.float32).mean())) < 150.0

    # Verify bounded utterance queue (maxlen=6) never exceeds capacity on burst enqueue
    ve = VoiceEngine()
    chunk = np.zeros(3200, dtype=np.int16)
    for _ in range(40):
        ve._enqueue_utterance(chunk)
    assert len(ve._utterance_q) == 6


def test_hinglish_conversational_app_opening_and_desktop_startupinfo(isolated_v41):
    import system as system_mod

    # Conversational Hinglish app open requests must route deterministically to system.open_app / browser.open_website
    c1 = assistant.handle_query("Bhumi Mein Kah Raha Tha ki calculator open kar sakti hai tu", speak_output=False)
    assert c1["category"] == "system"
    assert c1["data"]["target"] == "calc"

    c2 = assistant.handle_query("chrome open kar", speak_output=False)
    assert c2["category"] == "system" and c2["data"]["target"] == "chrome"

    c3 = assistant.handle_query("notepad khol do", speak_output=False)
    assert c3["category"] == "system" and c3["data"]["target"] == "notepad"

    c4 = assistant.handle_query("vs code chala de", speak_output=False)
    assert c4["category"] == "system" and c4["data"]["target"] == "code"

    c5 = assistant.handle_query("youtube khol de", speak_output=False)
    assert c5["success"] is True and c5["category"] == "browser" and "youtube.com" in c5["url"]

    # Windows STARTUPINFO always targets visible WinSta0\Default, while pytest safely blocks real window spawning
    assert system_mod.is_interactive_desktop() is False
    if os.name == "nt":
        si = system_mod.get_default_desktop_startupinfo()
        assert si is not None and "WinSta0\\Default" in si.lpDesktop


def test_desktop_app_routing_permissions_and_phonetic_wake(isolated_v41):
    import system as system_mod
    from voice_pipeline import extract_wake_command

    # 1. Filler-word trailing queries & explicit desktop-mode routing
    r_yt = assistant.handle_query("open YouTube bro", speak_output=False)
    assert r_yt["success"] is True and r_yt["category"] == "browser" and "youtube.com" in r_yt["url"]

    r_wa_web = assistant.handle_query("open whatsapp", speak_output=False)
    assert r_wa_web["success"] is True and r_wa_web["category"] == "browser" and "web.whatsapp.com" in r_wa_web["url"]

    r_wa_app = assistant.handle_query("open whatsapp desktop", speak_output=False)
    assert r_wa_app["category"] == "system" and r_wa_app["data"]["target"] == "whatsapp:"

    if os.name == "nt":
        resolved_wa = system_mod._resolve_win_executable("whatsapp:")
        assert resolved_wa == "whatsapp:" or resolved_wa.startswith("shell:AppsFolder\\")

    # 2. Permissions endpoints & voice/text enable-all command
    r_perm = assistant.handle_query("sab permission allow karo", speak_output=False)
    assert r_perm["success"] is True
    assert db_store.get_setting("allow_desktop_automation") is True
    assert db_store.get_setting("allow_browser_automation") is True
    assert db_store.get_setting("allow_full_desktop_access") is True

    with TestClient(server.app) as client:
        gp = client.get("/api/permissions")
        assert gp.status_code == 200
        perms = gp.json()["permissions"]
        assert perms["allow_desktop_automation"] is True
        assert perms["allow_browser_automation"] is True

        db_store.set_setting("allow_desktop_automation", False)
        blocked = system_mod.open_app("open notepad", speak_out=False)
        assert blocked["success"] is False and blocked.get("permission_denied") is True

        en = client.post("/api/permissions/enable-all")
        assert en.status_code == 200 and en.json()["success"] is True
        assert en.json()["permissions"]["allow_desktop_automation"] is True

    # 3. Phonetic & Devanagari wake variants work reliably without false-waking on confusable words
    assert extract_wake_command("Bhoomee", strict=True)[0] is True
    assert extract_wake_command("Boomi", strict=True)[0] is True
    assert extract_wake_command("भुमि", strict=True)[0] is True
    assert extract_wake_command("भुमि open YouTube", strict=True) == (True, "open YouTube")
    assert extract_wake_command("booming", strict=True)[0] is False
    assert extract_wake_command("boom", strict=True)[0] is False
    assert extract_wake_command("roommate", strict=True)[0] is False
    assert extract_wake_command("mummy", strict=True)[0] is False
    assert extract_wake_command("bhumi acha naam hai", strict=True)[0] is False


def test_whatsapp_call_and_interactive_ask_read_reply_flow(isolated_v41, monkeypatch):
    from whatsapp_service import BaseWhatsAppDriver, WhatsAppService

    class CallAndReplyDriver(BaseWhatsAppDriver):
        def __init__(self):
            self.chats = [
                {"title": "Rahul", "lastMessage": "Kahan pahunche bhai?", "timestamp": "11:05 AM", "unreadCount": 1},
                {"title": "Priya", "lastMessage": "", "timestamp": "11:06 AM", "unreadCount": 0},
                {"title": "Manish", "lastMessage": "", "timestamp": "11:07 AM", "unreadCount": 0},
                {"title": "Neha", "lastMessage": "", "timestamp": "11:08 AM", "unreadCount": 0},
                {"title": "Amit", "lastMessage": "", "timestamp": "11:09 AM", "unreadCount": 0},
            ]
            self.sent_log = []
            self.call_log = []

        def inspect_state(self):
            return {"state": "connected", "activeChat": "Rahul", "chats": list(self.chats), "activeMessages": [], "hasComposeBox": True}

        def open_chat(self, contact_name: str):
            return True, contact_name

        def send_text_message(self, contact_name: str, text: str):
            self.sent_log.append((contact_name, text))
            return True, contact_name

        def place_call(self, contact_name: str, video: bool = False):
            self.call_log.append((contact_name, video))
            return True, f"Calling {contact_name}"

    svc = WhatsAppService()
    drv = CallAndReplyDriver()
    svc.configure_driver(drv)
    monkeypatch.setattr(assistant, "whatsapp_service", svc)
    monkeypatch.setattr(server, "whatsapp_service", svc)
    db_store.set_setting("whatsapp_enabled", True)

    # 1. Incoming message sets ASK_READ offer ("read karun?") instead of blurring reply prematurely
    polled = svc.poll_once(speak_incoming=False)
    assert len(polled["new_messages"]) == 1
    offer = svc.get_pending_inbox_state()
    assert offer is not None and offer["stage"] == "ASK_READ" and offer["sender"] == "Rahul"

    # 2. User says "Haan" -> reads message and switches to AWAIT_REPLY
    read_res = assistant.handle_query("Haan", speak_output=False)
    assert read_res["success"] is True
    assert "Kahan pahunche bhai?" in read_res["message"]
    assert read_res["data"]["awaiting_reply"] is True

    # 3. User dictates reply -> automatically sent to Rahul cleanly!
    rep_res = assistant.handle_query("usko bol de main 10 minute mein aa raha hoon", speak_output=False)
    assert rep_res["success"] is True
    assert drv.sent_log[-1] == ("Rahul", "main 10 minute mein aa raha hoon")
    assert svc.get_pending_inbox_state() is None

    # 4. Natural Hinglish voice send & multi-turn compose ("message karna hai" -> body)
    s_direct = assistant.handle_query("whatsapp par Priya ko hello kaise ho bhej de", speak_output=False)
    assert s_direct["success"] is True
    assert drv.sent_log[-1] == ("Priya", "hello kaise ho")

    s_naam = assistant.handle_query("Bhumi Manish naam ke contact ko message kar de Ki Main Jag Gaya Hun", speak_output=False)
    assert s_naam["success"] is True
    assert drv.sent_log[-1] == ("Manish", "Ki Main Jag Gaya Hun") or drv.sent_log[-1] == ("Manish", "Main Jag Gaya Hun")

    s_enable = assistant.handle_query("WhatsApp integration enable kar de", speak_output=False)
    assert s_enable["success"] is True and s_enable["category"] == "whatsapp"

    c_start = assistant.handle_query("whatsapp par Neha ko message karna hai", speak_output=False)
    assert c_start["success"] is True and c_start["data"]["awaiting_send_text"] is True
    c_body = assistant.handle_query("Aaj sham ko milte hain", speak_output=False)
    assert c_body["success"] is True
    assert drv.sent_log[-1] == ("Neha", "Aaj sham ko milte hain")

    # 5. Voice & Video WhatsApp call intents + REST API endpoint
    call_audio = assistant.handle_query("whatsapp par Rahul ko call lagao", speak_output=False)
    assert call_audio["success"] is True
    assert drv.call_log[-1] == ("Rahul", False)

    call_video = assistant.handle_query("Priya ko video call kar de", speak_output=False)
    assert call_video["success"] is True
    assert drv.call_log[-1] == ("Priya", True)

    # 6. Additional Hinglish/English WhatsApp message & call phrasing observed in live transcripts
    m_open_msg = assistant.handle_query("open WhatsApp and message Manish main Sahi hun aur Yahi hun", speak_output=False)
    assert m_open_msg["success"] is True
    assert drv.sent_log[-1] == ("Manish", "main Sahi hun aur Yahi hun")

    m_kar_bare = assistant.handle_query("Manish ko message kar main Yahi hun", speak_output=False)
    assert m_kar_bare["success"] is True
    assert drv.sent_log[-1] == ("Manish", "main Yahi hun")

    m_preface = assistant.handle_query("main bol raha hun Manish ko message kar de ki main yahin hun", speak_output=False)
    assert m_preface["success"] is True
    assert drv.sent_log[-1] == ("Manish", "main yahin hun") or drv.sent_log[-1] == ("Manish", "ki main yahin hun")

    c_open_call = assistant.handle_query("open WhatsApp and call Manish", speak_output=False)
    assert c_open_call["success"] is True
    assert drv.call_log[-1] == ("Manish", False)

    c_bare_kar = assistant.handle_query("Manish ko call kar", speak_output=False)
    assert c_bare_kar["success"] is True
    assert drv.call_log[-1] == ("Manish", False)

    with TestClient(server.app) as client:
        r_call = client.post("/api/whatsapp/call", json={"recipient": "Amit", "video": False})
        assert r_call.status_code == 200 and r_call.json()["success"] is True
        assert drv.call_log[-1] == ("Amit", False)


def test_strict_sleep_goodbye_and_whisper_hallucination_guards(isolated_v41):
    import ai_gemini
    import numpy as np
    from lifecycle import AssistantState, is_directed_goodbye, lifecycle
    from voice_pipeline import VoiceEngine, _is_prompt_leak_or_hallucination

    for p in (
        "Bhumi, sleep, sleep, Bhumi.",
        "Bye, goodnight, tata.",
        "Bye, goodnight, tata. See you.",
        "Stop, exit.",
        "Bhumi so ja",
        "Disturb mat karo",
    ):
        assert is_directed_goodbye(p) is True, f"Expected goodbye match for {p!r}"

    res_bye = assistant.handle_query("Bhumi, sleep, sleep, Bhumi.", speak_output=False)
    assert res_bye["sleep_mode"] is True
    assert res_bye["lifecycle_state"] == AssistantState.WAKE_WORD_ONLY.value

    # Whisper prompt-leakage & YouTube silence hallucinations are filtered cleanly
    assert _is_prompt_leak_or_hallucination("Thanks for watching!", 0.65, is_standby=False) is True
    assert _is_prompt_leak_or_hallucination("You", 0.55, is_standby=False) is True
    assert _is_prompt_leak_or_hallucination("Bhoomi, Bhoomi,", 0.62, is_standby=True) is True
    assert _is_prompt_leak_or_hallucination("Bye", 0.85, is_standby=False) is False

    # Quiet/short buffers rejected immediately with full metric schema intact
    engine = VoiceEngine()
    short_pcm = np.zeros(800, dtype=np.int16)
    wk_short = engine.wake.score_utterance(short_pcm, sensitivity=0.68)
    assert wk_short["detected"] is False and wk_short["engine"] == "vad_too_short"
    assert "threshold" in wk_short and "latency_ms" in wk_short

    quiet_pcm = np.zeros(4000, dtype=np.int16)
    wk = engine.wake.score_utterance(quiet_pcm, sensitivity=0.68)
    assert wk["detected"] is False and wk["engine"] == "silence_rms"
    assert "threshold" in wk and "latency_ms" in wk

    # Leaked chain-of-thought non-JSON output from fallback LLM is sanitized
    class LeakingModel:
        def get_mode(self):
            return "cloud"

        def generate_text(self, *args, **kwargs):
            return True, 'User message: "512 test" Context: previous... Role: BHUMI', "gemini:gemma-4-26b-a4b-it", ""

    orig_mm = ai_gemini.model_manager
    ai_gemini.model_manager = LeakingModel()
    try:
        out = ai_gemini.ask_bhumi_agent("test")
        assert "User message:" not in out["reply"]
        assert "Role: BHUMI" not in out["reply"]
    finally:
        ai_gemini.model_manager = orig_mm


def test_whatsapp_desktop_connected_status_and_studio_ui_defaults(isolated_v41, monkeypatch):
    import pathlib
    import whatsapp_service as ws_mod

    svc = ws_mod.WhatsAppService()

    class NoCdpDriver(ws_mod.BaseWhatsAppDriver):
        def inspect_state(self):
            return {"state": "browser_not_connected", "chats": [], "activeMessages": [], "error": ""}

    svc.configure_driver(NoCdpDriver())
    db_store.set_setting("whatsapp_enabled", True)

    monkeypatch.setattr(ws_mod, "_is_whatsapp_desktop_running", lambda: True)
    st = svc.get_status(refresh=True)
    assert st["connected"] is True
    assert st["state"] == "connected_desktop"
    assert st["transport"] == "windows_desktop"
    assert st["desktop_running"] is True

    root_dir = pathlib.Path(__file__).resolve().parents[1]
    html = (root_dir / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "immersive-root scene-studio" in html
    assert "autoConnectWhatsAppAndPerms()" in html


def test_whisper_repetition_loop_webcam_gestures_and_desktop_whatsapp(isolated_v41, monkeypatch):
    import base64
    import re
    import avatar_state
    import system as system_mod
    import vision_ocr
    import voice_pipeline
    import whatsapp_service as ws_mod

    # 1. Whisper repetition loop guard catches n-gram/sentence loops, passes normal Hinglish
    assert voice_pipeline._has_repetition_loop(
        "I am a PC-Cory on the line. I am a PC-Cory on the line. I am a PC-Cory on the line."
    ) is True
    assert voice_pipeline._has_repetition_loop("hello world how are you you you you you you") is True
    assert voice_pipeline._has_repetition_loop("Bhumi Ekta ko WhatsApp pe call lagao") is False

    # 2. Webcam frame ingestion + proactive pulse + avatar gesture snapshot contract
    assert vision_ocr.update_webcam_frame("too_short") is False
    sample_b64 = base64.b64encode(b"\xff\xd8\xff\xe0\x00\x10JFIF" + (b"\x00" * 160)).decode("ascii")
    assert vision_ocr.update_webcam_frame(sample_b64) is True
    got_b64, _ = vision_ocr.capture_webcam_frame_b64()
    assert got_b64 == sample_b64

    monkeypatch.setattr(
        vision_ocr,
        "analyze_webcam_presence",
        lambda image_b64=None, force=False: {
            "noticed": True,
            "message": "Waah aaj toh badiya lag rahe ho!",
            "tts_text": "Waah aaj toh badiya lag rahe ho!",
            "avatar_expression": "playful_wink",
            "gesture": "tease_hair",
            "mood": "playful",
        },
    )
    client = TestClient(server.app)
    res = client.post("/api/vision/webcam/pulse", json={"image_base64": sample_b64, "force": True})
    assert res.status_code == 200
    body = res.json()
    assert body["noticed"] is True
    assert body["gesture"] == "tease_hair"
    assert avatar_state.avatar_manager.get_snapshot()["gesture"] == "tease_hair"

    # 3. Closed CDP port rejects fast without blocking; non-Default desktop delegates cleanly
    assert ws_mod._cdp_port_reachable("http://127.0.0.1:59999", timeout=0.05) is False

    svc = ws_mod.WhatsAppService()
    monkeypatch.setattr(ws_mod.os, "name", "nt", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(system_mod, "get_desktop_name", lambda: "exebox-sandbox")
    monkeypatch.setattr(
        ws_mod,
        "_execute_windows_desktop_whatsapp",
        lambda **kw: (_ for _ in ()).throw(AssertionError("Must not run in-process off Default desktop")),
    )

    def fake_spawn(cmd, hide_console=True):
        m = re.findall(r'"([^"]+res\.json)"', cmd)
        assert m, f"Expected output JSON path in spawned cmd: {cmd}"
        with open(m[-1], "w", encoding="utf-8") as fh:
            json.dump({"ok": True, "detail": "WhatsApp Desktop call clicked for Ekta"}, fh)
        return True, 1234, ""

    monkeypatch.setattr(system_mod, "spawn_on_default_desktop", fake_spawn)
    ok_call, detail = svc._desktop_whatsapp_interact(contact_title="Ekta", call_mode="audio")
    assert ok_call is True
    assert "Ekta" in detail

