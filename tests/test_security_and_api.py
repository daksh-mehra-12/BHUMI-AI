import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_gemini
import db_store
import file_manager
import logger as logger_mod
import productivity
import server
import system as system_mod
import utility


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "api_test.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    db_store.init_db(str(db_file))
    with TestClient(server.app) as c:
        yield c
    productivity.shutdown_scheduler()


def test_no_hardcoded_live_api_keys_in_source():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for fn in ("ai_gemini.py", "weather.py", "news.py", "assistant.py", "server.py"):
        txt = open(os.path.join(root, fn), encoding="utf-8").read()
        assert "AQ.Ab8" not in txt
        assert "fe48450374215cc8840e2b4cec21f02a" not in txt
        assert "pub_b42ca231db1d474dbb04b62c1e8ecbe5" not in txt


def test_ast_safe_calculator_blocks_code_execution():
    ok = utility.calculate("calculate 12 * (5 + 3)", speak_out=False)
    assert ok["success"] is True
    assert ok["result"] == 96

    pow_ok = utility.calculate("calculate 2^5", speak_out=False)
    assert pow_ok["success"] is True
    assert pow_ok["result"] == 32

    dos = utility.calculate("calculate 99999**99999", speak_out=False)
    assert dos["success"] is False

    inj = utility.calculate("calculate __import__('os').system('echo pwn')", speak_out=False)
    assert inj["success"] is False


def test_log_secret_redaction_and_password_uses_secrets():
    red = logger_mod.redact_sensitive("GEMINI_API_KEY=AIzaSyDummySecretKey1234567890 token=supersecret123")
    assert "AIzaSyDummy" not in red
    assert "supersecret123" not in red

    pwd = utility.generate_password(length=20, speak_out=False)
    assert pwd["success"] is True
    assert len(pwd["password"]) == 20


def test_path_sandboxing_blocks_traversal_and_core_files(tmp_path):
    trav = file_manager.delete_file("delete file ../../Windows/System32/drivers/etc/hosts", confirmed=True, speak_out=False)
    assert trav["success"] is False

    core = file_manager.delete_file("delete file server.py", confirmed=True, speak_out=False)
    assert core["success"] is False

    env_del = file_manager.delete_file("delete file .env", confirmed=True, speak_out=False)
    assert env_del["success"] is False


def test_system_destructive_actions_require_confirmation():
    bad_open = system_mod.open_app("open calc && whoami", speak_out=False)
    assert bad_open["success"] is False

    close_req = system_mod.close_app("close notepad", confirmed=False, speak_out=False)
    assert close_req["success"] is False
    assert close_req.get("require_confirmation") is True

    crit = system_mod.close_app("close svchost", confirmed=True, speak_out=False)
    assert crit["success"] is False

    lock_req = system_mod.lock_pc(confirmed=False, speak_out=False)
    assert lock_req["success"] is False
    assert lock_req.get("require_confirmation") is True


def test_api_endpoints_cors_settings_storage_whatsapp_confirm(client):
    # Restricted CORS check: arbitrary origin must not receive Access-Control-Allow-Origin: *
    cors_res = client.options(
        "/api/settings",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert cors_res.headers.get("access-control-allow-origin") != "*"

    greet = client.get("/api/bhumi/greet")
    assert greet.status_code == 200
    assert greet.json()["success"] is True

    st = client.get("/api/settings")
    assert st.status_code == 200
    assert st.json()["settings"]["idle_companion_enabled"] is False
    assert st.json()["settings"]["whatsapp_enabled"] is False

    upd = client.post("/api/settings", json={"updates": {"quiet_hours_enabled": True}})
    assert upd.status_code == 200
    assert upd.json()["settings"]["quiet_hours_enabled"] is True

    calc = client.post("/api/utility/calculate", json={"expression": "45 + 55"})
    assert calc.status_code == 200
    assert calc.json()["result"] == 100

    bkp = client.post("/api/storage/backup")
    assert bkp.status_code == 200
    assert bkp.json()["success"] is True

    stats = client.get("/api/storage/stats")
    assert stats.status_code == 200
    assert stats.json()["db_bytes"] > 0

    wa_st = client.get("/api/whatsapp/status")
    assert wa_st.status_code == 200
    assert wa_st.json()["state"] == "disabled"

    # Destructive command triggers confirmation queue cleanly
    cmd = client.post("/api/command", json={"query": "lock pc", "speak_output": False})
    assert cmd.status_code == 200
    assert cmd.json().get("require_confirmation") is True

    # Cancel confirmation cleanly
    cancel = client.post("/api/confirm", json={"approve": False})
    assert cancel.status_code == 200
    assert cancel.json().get("cancelled") is True


def test_productivity_memory_and_autoreply_opt_in_guards(client):
    # Todos + toggle + notes + reminders + snooze + memory CRUD
    t_add = client.post("/api/productivity/todos", json={"task": "Verify tests"})
    assert t_add.status_code == 200
    tid = t_add.json()["item"]["id"]

    t_tog = client.post(f"/api/productivity/todos/{tid}/toggle")
    assert t_tog.status_code == 200
    assert any(t["id"] == tid and t["completed"] is True for t in t_tog.json()["todos"])

    n_add = client.post("/api/productivity/notes", json={"content": "Important design note"})
    assert n_add.status_code == 200
    n_list = client.get("/api/productivity/notes").json()["notes"]
    assert any("Important design note" in x for x in n_list)

    r_add = client.post("/api/productivity/reminders", json={"query": "remind me to drink water in 15 minutes"})
    assert r_add.status_code == 200 and r_add.json()["success"] is True
    rid = r_add.json()["id"]
    r_snz = client.post(f"/api/productivity/reminders/{rid}/snooze?minutes=10")
    assert r_snz.status_code == 200 and r_snz.json()["success"] is True

    m_add = client.post("/api/memory", json={"key": "city", "value": "Delhi"})
    assert m_add.status_code == 200
    assert any(m["value"] == "Delhi" for m in client.get("/api/memory").json()["memories"])

    # Auto-reply rules stay disabled unless explicitly enabled globally + on rule
    from tests.test_whatsapp_and_db import FakeWhatsAppDriver
    from whatsapp_service import WhatsAppService
    svc = WhatsAppService()
    drv = FakeWhatsAppDriver()
    drv.chats = [{"title": "Friend", "lastMessage": "ping test", "timestamp": "12:00", "unreadCount": 1}]
    svc.configure_driver(drv)
    db_store.set_setting("whatsapp_enabled", True)
    db_store.set_setting("whatsapp_auto_reply_enabled", False)
    svc.add_auto_reply_rule("*", "Auto pong", keyword_pattern="ping", enabled=True)
    svc.poll_once(speak_incoming=False)
    assert drv.sent_log == []  # global auto-reply OFF -> zero sends!


def test_web_research_extracts_verified_source_links(monkeypatch):
    import browser as browser_mod
    import httpx

    sample_html = """
    <div class="result">
      <a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Ffastapi.tiangolo.com%2F">FastAPI Official Docs</a>
      <div class="result__snippet">FastAPI is a modern web framework for building APIs with Python.</div>
    </div>
    """

    class FakeResp:
        status_code = 200
        text = sample_html

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get(self, *a, **kw):
            return FakeResp()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    res = browser_mod.research_web("research FastAPI framework", speak_out=False)
    assert res["success"] is True
    assert len(res["sources"]) == 1
    assert res["sources"][0]["url"] == "https://fastapi.tiangolo.com/"
