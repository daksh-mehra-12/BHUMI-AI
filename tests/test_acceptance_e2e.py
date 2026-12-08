import datetime
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_gemini
import assistant
import browser as browser_mod
import db_store
import file_manager
import lifecycle as lifecycle_mod
import logger as logger_mod
import personality
import priority_tasks
import productivity
import server
import system as system_mod
import whatsapp_service


@pytest.fixture
def e2e_env(tmp_path, monkeypatch):
    db_file = tmp_path / "e2e_bhumi.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    db_store.init_db(str(db_file))
    productivity._APPROACHING_NOTIFIED.clear()
    lifecycle_mod.lifecycle.init_from_settings()
    lifecycle_mod.lifecycle._last_wake_ts = 0.0
    lifecycle_mod.lifecycle.activate_explicit_ui_session()
    with priority_tasks._CHECKIN_CTX_LOCK:
        priority_tasks._LAST_CHECKIN_TASK_ID = None
    yield tmp_path
    productivity.shutdown_scheduler()


def test_e2e_01_reminder_sleep_delivery_and_followup_loop(e2e_env):
    # TEST 1 + Phase 2D exact end-to-end follow-up conversation
    r = assistant.handle_query("2 minute baad assignment submit karna yaad dilana", speak_output=False)
    assert r["success"] is True
    rid = r["data"]["id"]

    # Enter sleep mode before reminder fires
    bye = assistant.handle_query("Ab so jao", speak_output=False)
    assert bye["lifecycle_state"] == "WAKE_WORD_ONLY"
    productivity.pop_pending_notifications()

    # Background scheduler triggers reminder even while sleeping (notification queued silently)
    productivity._fire_reminder_by_id(rid)
    notifs = productivity.pop_pending_notifications()
    assert len(notifs) == 1
    assert notifs[0]["kind"] == "reminder"
    assert notifs[0]["silent"] is True  # Voice stays quiet during sleep unless explicitly opted-in

    # Wake up via Hey Bhumi and run Phase 2D conversation loop
    wake = assistant.handle_query("Hey Bhumi", speak_output=False, input_source="voice_wake")
    assert wake["lifecycle_state"] == "ACTIVE_CONVERSATION"

    r_not_yet = assistant.handle_query("Abhi nahi hua", speak_output=False)
    assert "kitni der baad" in r_not_yet["message"].lower()

    r_snooze = assistant.handle_query("30 minute baad", speak_output=False)
    assert "30 minute" in r_snooze["message"].lower()
    rems = db_store.list_reminders_db(status_filter="pending")
    assert any(item["id"] == rid for item in rems)

    # Second fire at +30m -> mark completed -> stops all further follow-ups
    productivity._fire_reminder_by_id(rid)
    r_done = assistant.handle_query("Haan ho gaya", speak_output=False)
    assert "completed" in r_done["message"].lower()
    assert db_store.get_active_reminder_followup() is None
    hist = db_store.list_reminder_history(limit=20)
    assert any(h["event_type"] == "completed" and h["reminder_id"] == rid for h in hist)


def test_e2e_02_and_03_reminder_restart_recall_and_overdue_recovery(e2e_env):
    # TEST 2: Persist across restart + recall via natural Hinglish queries
    res = assistant.handle_query("Kal subah 7 baje utha dena", speak_output=False)
    assert res["success"] is True
    rid = res["data"]["id"]

    # Insert an overdue reminder simulating missed execution while Windows/app was off
    past_dt = datetime.datetime.now(productivity.IST) - datetime.timedelta(minutes=25)
    overdue_id = db_store.add_reminder("Evening medicine lena", past_dt, timezone="Asia/Kolkata", is_critical=True)

    # Shutdown & simulate restart with default policy ('deliver')
    productivity.shutdown_scheduler()
    db_store.set_setting("missed_reminder_policy", "deliver")
    productivity.pop_pending_notifications()
    init_res = productivity.init_scheduler()
    assert init_res["recovered_reminders"] >= 2

    # TEST 3: Overdue reminder recovered & logged cleanly
    hist = db_store.list_reminder_history(limit=20)
    assert any(h["event_type"] == "recovered_overdue" and h["reminder_id"] == overdue_id for h in hist)

    # TEST 2 Recall queries from SQLite across new conversation
    q1 = assistant.handle_query("Kal kya remind karna hai?", speak_output=False)
    assert "utha dena" in q1["message"].lower()
    q2 = assistant.handle_query("Next reminder kab hai?", speak_output=False)
    assert q2["success"] is True
    assert "utha dena" in q2["message"].lower()
    q3 = assistant.handle_query("Kya maine medicine ke liye reminder lagaya tha?", speak_output=False)
    assert "medicine" in q3["message"].lower()
    q_missing = assistant.handle_query("Kya maine rocket ke liye reminder lagaya tha?", speak_output=False)
    assert "nahi mila" in q_missing["message"].lower()
    assert any(r["id"] == rid for r in db_store.list_reminders_db())


def test_e2e_04_05_06_priority_workflow_contextual_checkin_and_reports(e2e_env):
    # TEST 4: Set 3 priority tasks, update 50%, complete one, keep third pending
    c = assistant.handle_query(
        "Hey Bhumi, aaj ki priority tasks hain: 1. Java DSA complete karna. 2. Assignment submit karna. 3. Aptitude practice karni.",
        speak_output=False,
    )
    assert c["success"] is True
    assert len(c["data"]["tasks"]) == 3

    u1 = assistant.handle_query("Assignment 50% ho gaya", speak_output=False)
    assert u1["data"]["task"]["progress_pct"] == 50

    u2 = assistant.handle_query("DSA complete ho gaya", speak_output=False)
    assert u2["data"]["task"]["status"] == "COMPLETED"

    # TEST 5: Proactive check-in triggers & contextual response WITHOUT repeating task title updates exact pending task!
    ci = priority_tasks.generate_smart_checkin_prompt(bypass_interval=True)
    assert ci is not None
    checked_title = ci["task"]["title"]
    assert checked_title != "Java DSA complete karna"  # Completed DSA MUST NOT be asked again!

    u_ctx = assistant.handle_query("Ab 80% ho gaya", speak_output=False)
    assert u_ctx["success"] is True
    assert u_ctx["data"]["task"]["id"] == ci["task"]["id"]
    assert u_ctx["data"]["task"]["progress_pct"] == 80

    # TEST 6: Mark checked task complete -> stops asking about completed tasks!
    u_finish = assistant.handle_query(f"{checked_title.split()[0]} complete ho gaya", speak_output=False)
    assert u_finish["data"]["task"]["status"] == "COMPLETED"

    # Verify Daily & Weekly reports + Check-in history
    rep_d = assistant.handle_query("aaj ki report batao", speak_output=False)
    assert "Total 3 tasks" in rep_d["message"]
    assert "2 completed" in rep_d["message"]
    rep_w = assistant.handle_query("weekly productivity summary", speak_output=False)
    assert "Weekly" in rep_w["message"]
    assert len(db_store.list_priority_checkin_history()) >= 2


def test_e2e_07_and_12_goodbye_wake_lock_and_dnd(e2e_env):
    # TEST 7: Say goodbye -> ordinary speech rejected -> Hey Bhumi wakes cleanly -> continuous conversation
    bye = assistant.handle_query("Bye", speak_output=False)
    assert bye["lifecycle_state"] == "WAKE_WORD_ONLY"

    passive = assistant.handle_query("what is the time right now", speak_output=False, input_source="voice_passive")
    assert passive["ignored"] is True
    assert passive["wake_locked"] is True

    wake = assistant.handle_query("Hey Bhumi, open google", speak_output=False, input_source="voice_passive")
    assert wake["success"] is True
    assert wake.get("ignored") is not True
    assert lifecycle_mod.lifecycle.state == lifecycle_mod.AssistantState.ACTIVE_CONVERSATION

    cont = assistant.handle_query("calculate 10 + 15", speak_output=False, input_source="voice_passive")
    assert cont["success"] is True
    assert cont["data"]["result"] == 25

    # TEST 12: DND silences TTS, reminders spoken alerts & proactive check-ins
    with TestClient(server.app) as client:
        dnd_on = client.post("/api/lifecycle/dnd?enabled=true")
        assert dnd_on.status_code == 200
        tts = client.get("/api/tts?text=Hello")
        assert tts.status_code == 204
    assert priority_tasks.generate_smart_checkin_prompt(bypass_interval=True) is None


def test_e2e_08_and_09_whatsapp_incoming_followup_and_verified_send(e2e_env):
    # TEST 8 & TEST 9: Mock isolated WhatsApp Web driver verifying detection, suggestion, confirmation & verified send
    class E2EDriver:
        def __init__(self):
            self.sent = []

        def inspect_state(self):
            return {
                "state": "connected",
                "activeChat": "Rahul",
                "hasComposeBox": True,
                "chats": [
                    {"title": "Rahul", "lastMessage": "Kal 5 PM call karunga", "unreadCount": 1, "timestamp": "09:10 AM", "messageType": "text"}
                ],
                "activeMessages": [],
            }

        def send_text_message(self, target_chat, message_text):
            self.sent.append((target_chat, message_text))
            return True, f"Sent verified to {target_chat}"

    drv = E2EDriver()
    whatsapp_service.whatsapp_service.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", True)
    db_store.upsert_contact("Rahul", whatsapp_title="Rahul", priority=True)

    poll = whatsapp_service.whatsapp_service.poll_once(speak_incoming=False)
    assert len(poll["new_messages"]) == 1
    assert poll["new_messages"][0]["sender"] == "Rahul"

    # Follow-up suggestion generated, NOT auto-mutated into tasks
    fups = db_store.list_followups(status_filter="suggested")
    assert len(fups) == 1

    # Voice follow-up command captures approved follow-up
    fu_voice = assistant.handle_query("next week Neha ko follow up karna", speak_output=False)
    assert fu_voice["success"] is True
    assert fu_voice["category"] == "followups"

    # Clear authorized WhatsApp send executes and verifies
    send_res = assistant.handle_query("Rahul ko WhatsApp par hello bol do", speak_output=False)
    assert send_res["success"] is True
    assert ("Rahul", "hello") in drv.sent


def test_e2e_10_11_13_14_cleanup_persistence_failures_services_and_security(e2e_env):
    # TEST 10: Safe delete & organize temp files while protecting core app & unrelated files
    safe_dir = os.path.join(os.getcwd(), "tmp_e2e_cleanup_dir")
    os.makedirs(safe_dir, exist_ok=True)
    tmp_txt = os.path.join(safe_dir, "temp_note.txt")
    keep_doc = os.path.join(safe_dir, "keep_unrelated.pdf")
    try:
        with open(tmp_txt, "w", encoding="utf-8") as f:
            f.write("temporary")
        with open(keep_doc, "w", encoding="utf-8") as f:
            f.write("important")

        # Organize folder asks confirmation first, then organizes cleanly
        org_ask = file_manager.organize_folder(safe_dir, confirmed=False, speak_out=False)
        assert org_ask["require_confirmation"] is True
        org_do = file_manager.organize_folder(safe_dir, confirmed=True, speak_out=False)
        assert org_do["success"] is True
        assert os.path.exists(os.path.join(safe_dir, "Documents", "temp_note.txt"))
        assert os.path.exists(os.path.join(safe_dir, "Documents", "keep_unrelated.pdf"))

        # Delete verified temp file via confirmation gate; core module blocked
        del_ok = file_manager.delete_file(os.path.join(safe_dir, "Documents", "temp_note.txt"), confirmed=True, speak_out=False)
        assert del_ok["success"] is True
        assert os.path.exists(os.path.join(safe_dir, "Documents", "keep_unrelated.pdf"))

        core_block = file_manager.delete_file("personality.py", confirmed=True, speak_out=False)
        assert core_block["success"] is False
    finally:
        import shutil
        shutil.rmtree(safe_dir, ignore_errors=True)

    # TEST 11: Persistence of Memory (save, PATCH edit, semantic search), Research Notes & Personality after re-init
    mem = db_store.upsert_memory("college_goal", "Crack top software engineering placement", category="project", importance=5)
    db_store.update_memory_by_id(mem["id"], value="Crack Backend AI Engineering Placement")
    hits = db_store.search_memories_semantic("Backend AI Placement")
    assert any(h["id"] == mem["id"] and "Backend" in h["content"] for h in hits)

    rn = db_store.add_research_note("FastAPI SQLite WAL", "FastAPI with WAL sqlite3 works cleanly on Windows", [{"title": "FastAPI", "url": "https://fastapi.tiangolo.com"}])
    assert db_store.list_research_notes(keyword="FastAPI")[0]["id"] == rn["id"]
    personality.PersonalitySettings.update_config(intensity="cute", jealousy_enabled=True)

    db_path = db_store.get_db_path()
    db_store.init_db(db_path)
    assert personality.PersonalitySettings.get_config()["personality_intensity"] == "cute"
    assert len(db_store.list_memories()) == 1

    # TEST 13: Provider failures & WhatsApp disconnect fail cleanly without crashing
    db_store.set_setting("ai_mode", "cloud")
    fail_ai = ai_gemini.ask_bhumi_agent("Explain quantum field equations")
    assert fail_ai["success"] is False
    assert fail_ai["reply"]

    class BrokenDriver:
        def inspect_state(self):
            return {"state": "browser_not_connected", "error": "CDP unreachable"}

    db_store.set_setting("whatsapp_enabled", True)
    whatsapp_service.whatsapp_service.configure_driver(BrokenDriver())
    wa_st = whatsapp_service.whatsapp_service.get_status(refresh=True)
    assert wa_st["connected"] is False
    assert wa_st["state"] == "browser_not_connected"

    # TEST 14 + Phase 12: Startup helper (isolated dir), service endpoints & zero credential exposure
    st_dir = str(e2e_env / "WinStartup")
    on_res = system_mod.set_windows_autostart(True, startup_dir=st_dir)
    assert on_res["enabled"] is True
    assert os.path.exists(on_res["launcher_path"])
    off_res = system_mod.set_windows_autostart(False, startup_dir=st_dir)
    assert off_res["enabled"] is False

    red = logger_mod.redact_sensitive("GEMINI_API_KEY=AIzaSySecretTokenValue123456")
    assert "AIzaSySecretTokenValue" not in red

    with TestClient(server.app) as client:
        svc = client.get("/api/services/status")
        assert svc.status_code == 200
        assert "scheduler_running" in svc.json()
        res_sched = client.post("/api/services/scheduler/restart")
        assert res_sched.status_code == 200
        assert res_sched.json()["scheduler_running"] is True
        res_mem = client.patch(f"/api/memory/{mem['id']}", json={"value": "Crack Full-Stack AI Placement"})
        assert res_mem.status_code == 200
        assert "Full-Stack" in res_mem.json()["memory"]["value"]
        res_rn = client.get("/api/research/notes")
        assert res_rn.status_code == 200
        assert len(res_rn.json()["notes"]) >= 1
