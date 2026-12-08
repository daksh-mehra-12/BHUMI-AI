import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assistant
import db_store
import productivity
from whatsapp_service import BaseWhatsAppDriver, CDPWhatsAppDriver, WhatsAppService


class FakeWhatsAppDriver(BaseWhatsAppDriver):
    """Deterministic in-memory driver simulating logged-in WhatsApp Web states & sends."""

    def __init__(self, initial_state="connected"):
        self.state = initial_state
        self.chats = []
        self.active_messages = []
        self.sent_log = []
        self.fail_next_send = False
        self.has_compose_box = True
        self.error = ""

    def inspect_state(self):
        return {
            "state": self.state,
            "activeChat": self.chats[0]["title"] if self.chats else "",
            "chats": list(self.chats),
            "activeMessages": list(self.active_messages),
            "hasComposeBox": self.has_compose_box,
            "error": self.error,
        }

    def open_chat(self, contact_name: str):
        return True, contact_name

    def send_text_message(self, contact_name: str, text: str):
        if self.state != "connected":
            return False, f"State is {self.state}"
        if self.fail_next_send:
            return False, "Simulated send DOM verification failure"
        self.sent_log.append((contact_name, text))
        return True, contact_name


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    from lifecycle import lifecycle
    db_file = tmp_path / "test_bhumi.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    db_store.init_db(str(db_file))
    lifecycle.init_from_settings()
    yield db_file, tmp_path
    productivity.shutdown_scheduler()


def test_whatsapp_disabled_blocks_read_and_send(isolated_env):
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver()
    drv.chats = [{"title": "Rahul", "lastMessage": "Secret", "timestamp": "10:00", "unreadCount": 1}]
    svc.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", False)

    poll_res = svc.poll_once(speak_incoming=False)
    assert poll_res["state"] == "disabled"
    assert poll_res["new_messages"] == []

    send_res = svc.send_message("Rahul", "Hello")
    assert send_res["success"] is False
    assert drv.sent_log == []


def test_whatsapp_poll_dedupes_and_queries(isolated_env):
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver()
    drv.chats = [
        {"title": "Rahul", "lastMessage": "Bhai 10 baje milte hain", "timestamp": "10:15", "unreadCount": 1},
        {"title": "Mummy", "lastMessage": "Khana kha liya?", "timestamp": "10:18", "unreadCount": 1},
    ]
    svc.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", True)

    first = svc.poll_once(speak_incoming=False)
    assert first["state"] == "connected"
    assert len(first["new_messages"]) == 2

    # Second poll on unchanged chat list must NOT duplicate messages
    second = svc.poll_once(speak_incoming=False)
    assert len(second["new_messages"]) == 0

    who = svc.query_who_messaged()
    assert who["success"] is True
    assert set(who["senders"]) == {"Rahul", "Mummy"}

    rahul_q = svc.query_contact_messages("Rahul")
    assert "10 baje milte hain" in rahul_q["message"]

    summary = svc.summarize_unread(use_ai=False)
    assert summary["count"] == 2
    assert "Mummy" in summary["summary"]

    reply_draft = svc.suggest_reply("Rahul")
    assert reply_draft["success"] is True
    assert reply_draft["auto_sent"] is False


def test_whatsapp_ambiguity_and_sensitive_confirmation(isolated_env):
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver()
    svc.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", True)

    db_store.upsert_contact("Rahul Sharma", whatsapp_title="Rahul Sharma")
    db_store.upsert_contact("Rahul Verma", whatsapp_title="Rahul Verma")

    amb = svc.send_message("Rahul", "Hello!")
    assert amb["success"] is False
    assert amb.get("ambiguous") is True
    assert amb.get("require_confirmation") is True
    assert set(amb["candidates"]) == {"Rahul Sharma", "Rahul Verma"}
    assert drv.sent_log == []

    # Sensitive text requires explicit confirmation even for exact match
    sens = svc.send_message("Rahul Sharma", "Here is OTP 994421 for UPI bank transfer")
    assert sens["success"] is False
    assert sens.get("require_confirmation") is True
    assert drv.sent_log == []

    # Confirmed send succeeds and records verified outgoing message
    ok_res = svc.send_message("Rahul Sharma", "Here is OTP 994421 for UPI bank transfer", confirmed=True)
    assert ok_res["success"] is True
    assert drv.sent_log[-1] == ("Rahul Sharma", "Here is OTP 994421 for UPI bank transfer")


def test_unverified_recipient_requires_confirmation_and_duplicate_send_is_blocked(isolated_env):
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver(initial_state="connected")
    drv.chats = [{"title": "Rahul", "lastMessage": "", "timestamp": "10:00", "unreadCount": 0}]
    svc.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", True)

    unknown = svc.send_message("Unlisted Person", "Hello")
    assert unknown["success"] is False
    assert unknown["require_confirmation"] is True
    assert unknown["unknown_recipient"] is True

    first = svc.send_message("Rahul", "Hello")
    assert first["success"] is True
    duplicate = svc.send_message("Rahul", "Hello")
    assert duplicate["success"] is False
    assert duplicate["duplicate"] is True


def test_unknown_whatsapp_call_requires_confirmation(isolated_env):
    class CallDriver(FakeWhatsAppDriver):
        def __init__(self):
            super().__init__(initial_state="connected")
            self.call_log = []

        def place_call(self, contact_name: str, video: bool = False):
            self.call_log.append((contact_name, video))
            return True, "Call accepted by driver"

    svc = WhatsAppService()
    driver = CallDriver()
    svc.configure_driver(driver)
    db_store.set_setting("whatsapp_enabled", True)

    unverified = svc.call_contact("Unlisted Person")
    assert unverified["success"] is False
    assert unverified["require_confirmation"] is True
    assert unverified["unknown_recipient"] is True
    assert driver.call_log == []

    confirmed = svc.call_contact("Unlisted Person", confirmed=True)
    assert confirmed["success"] is True
    assert driver.call_log == [("Unlisted Person", False)]


def test_whatsapp_session_expiry_and_failed_send_never_fakes_success(isolated_env):
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver(initial_state="qr_required")
    svc.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", True)

    res = svc.send_message("Amit", "Hello Amit")
    assert res["success"] is False
    assert res["state"] == "qr_required"

    drv.state = "connected"
    drv.fail_next_send = True
    fail_res = svc.send_message("Amit", "Hello Amit", confirmed=True)
    assert fail_res["success"] is False
    assert "send nahi ho paaya" in fail_res["message"]


def test_whatsapp_hinglish_intents_and_confirmation_flow(isolated_env, monkeypatch):
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver()
    drv.chats = [
        {"title": "Rahul", "lastMessage": "Free ho aaj?", "timestamp": "11:00", "unreadCount": 1},
        {"title": "Amit", "lastMessage": "", "timestamp": "11:01", "unreadCount": 0},
        {"title": "Neha", "lastMessage": "", "timestamp": "11:02", "unreadCount": 0},
        {"title": "Mummy", "lastMessage": "", "timestamp": "11:03", "unreadCount": 0},
    ]
    svc.configure_driver(drv)
    monkeypatch.setattr(assistant, "whatsapp_service", svc)
    monkeypatch.setattr("whatsapp_service.whatsapp_service", svc)
    db_store.set_setting("whatsapp_enabled", True)

    r1 = assistant.handle_query("Bhumi, Rahul ko WhatsApp par hello bol do.", speak_output=False)
    assert r1["success"] is True
    assert drv.sent_log[-1] == ("Rahul", "hello")

    r2 = assistant.handle_query("Amit ko message kar do ki main 10 minute mein aa raha hoon.", speak_output=False)
    assert r2["success"] is True
    assert drv.sent_log[-1] == ("Amit", "main 10 minute mein aa raha hoon")

    r3 = assistant.handle_query("Neha ko reply kar do ki haan, main available hoon.", speak_output=False)
    assert r3["success"] is True
    assert drv.sent_log[-1] == ("Neha", "haan, main available hoon")

    r4 = assistant.handle_query("Mummy ko good morning bhej do.", speak_output=False)
    assert r4["success"] is True
    assert drv.sent_log[-1] == ("Mummy", "good morning")

    r5 = assistant.handle_query("WhatsApp par kisne message kiya?", speak_output=False)
    assert r5["success"] is True
    assert "Rahul" in r5["message"]

    # Last message reply when no explicit body -> safe draft suggestion (no auto-send)
    before_len = len(drv.sent_log)
    r6 = assistant.handle_query("WhatsApp par last message ka reply kar do.", speak_output=False)
    assert r6["success"] is True
    assert len(drv.sent_log) == before_len


def test_real_cdp_chrome_against_local_mock_whatsapp_dom(isolated_env):
    """Integration test launching real headless Chrome CDP against a mock WhatsApp Web HTML page."""
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if not os.path.exists(chrome):
        pytest.skip("Chrome executable not found")

    mock_html = """<!doctype html><html><head><title>WhatsApp Web Mock</title></head><body>
    <div id="pane-side">
      <div role="listitem" onclick="openChat('Amit Kumar')">
        <span title="Amit Kumar" dir="auto">Amit Kumar</span>
        <span dir="ltr">Meeting 4 PM pe hai?</span>
        <div data-testid="msg-meta">14:05</div>
        <span data-testid="icon-unread-count">1</span>
      </div>
    </div>
    <div id="main">
      <header><span title="No Chat">No Chat</span></header>
      <div id="msgs"></div>
      <footer>
        <div contenteditable="true" data-tab="10" id="compose"></div>
        <button data-testid="send" onclick="sendNow()">Send</button>
      </footer>
    </div>
    <script>
      function openChat(name) {
        document.querySelector('#main header span[title]').setAttribute('title', name);
        document.querySelector('#main header span[title]').textContent = name;
      }
      function sendNow() {
        const box = document.getElementById('compose');
        const txt = box.textContent.trim();
        if (!txt) return;
        const wrap = document.createElement('div');
        wrap.className = 'message-out';
        wrap.innerHTML = `<span class="selectable-text">${txt}</span>`;
        document.getElementById('msgs').appendChild(wrap);
        box.textContent = '';
      }
    </script></body></html>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(mock_html.encode("utf-8"))

        def log_message(self, format, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    td = tempfile.mkdtemp(prefix="bhumi_wa_cdp_")
    cdp_port = 9231
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={td}",
            "--no-first-run",
            "--no-default-browser-check",
            f"http://127.0.0.1:{port}/mock_whatsapp",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        ready = False
        for _ in range(30):
            try:
                r = requests.get(f"http://127.0.0.1:{cdp_port}/json", timeout=1)
                if r.status_code == 200 and any("mock_whatsapp" in (x.get("url") or "") for x in r.json()):
                    ready = True
                    break
            except Exception:
                time.sleep(0.25)
        assert ready, "Headless Chrome CDP failed to load mock_whatsapp"

        time.sleep(0.4)
        driver = CDPWhatsAppDriver(f"http://127.0.0.1:{cdp_port}", target_host_hint="mock_whatsapp")
        svc = WhatsAppService()
        svc.configure_driver(driver)
        db_store.set_setting("whatsapp_enabled", True)

        polled = svc.poll_once(speak_incoming=False)
        assert polled["state"] == "connected"
        assert len(polled["new_messages"]) == 1
        assert polled["new_messages"][0]["sender"] == "Amit Kumar"

        sent = svc.send_message("Amit Kumar", "Haan 4 PM confirm hai", confirmed=True)
        assert sent["success"] is True
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        srv.shutdown()
        shutil.rmtree(td, ignore_errors=True)


def test_persistent_reminders_survive_restart_and_db_backup_restore(isolated_env):
    _, tmp_path = isolated_env
    productivity.init_scheduler()

    # Overdue reminder simulated across downtime -> recovered & triggered on re-init
    past = datetime.datetime.now() - datetime.timedelta(seconds=5)
    db_store.upsert_memory("user_name", "Daksh")
    prod_res = productivity.add_todo("add todo Finish audit", speak_out=False)
    assert prod_res["success"] is True

    rid = db_store.add_reminder("Drink water checkup", past, status="pending")

    recovered = productivity.recover_pending_reminders()
    assert recovered >= 1
    reminders = productivity.list_reminders()
    assert any(x["id"] == rid and x["status"] == "triggered" for x in reminders)

    # Backup before mutating/clearing, then restore
    bkp = db_store.backup_database(label="pytest")
    assert bkp["success"] is True
    productivity.save_todos([])
    assert productivity.load_todos() == []

    restored = db_store.restore_database(bkp["filename"])
    assert restored["success"] is True
    assert any(t["task"] == "Finish audit" for t in productivity.load_todos())


def test_fernet_encrypted_settings_and_quiet_hours(isolated_env):
    db_store.set_setting("wa_custom_token", "super-secret-value-123", encrypted=True)
    assert db_store.get_setting("wa_custom_token") == "super-secret-value-123"
    public = db_store.get_all_public_settings()
    assert public["wa_custom_token"] == "[ENCRYPTED]"

    db_store.set_setting("quiet_hours_enabled", True)
    db_store.set_setting("quiet_hours_start", "23:00")
    db_store.set_setting("quiet_hours_end", "07:00")
    assert db_store.is_quiet_hours_active(datetime.datetime(2026, 1, 1, 23, 30)) is True
    assert db_store.is_quiet_hours_active(datetime.datetime(2026, 1, 1, 14, 0)) is False

    