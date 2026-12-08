import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import pytest
import uvicorn
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assistant
from avatar_state import AvatarState, avatar_manager
import db_store
import desktop_companion
import lifecycle as lifecycle_mod
import personality
import productivity
import server


@pytest.fixture
def companion_env(tmp_path, monkeypatch):
    db_file = tmp_path / "companion_test.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    db_store.init_db(str(db_file))
    lifecycle_mod.lifecycle.init_from_settings()
    lifecycle_mod.lifecycle._last_wake_ts = 0.0
    lifecycle_mod.lifecycle.activate_explicit_ui_session()
    avatar_manager.set_state(AvatarState.IDLE, expression="warm_smile", source="test_reset")
    yield db_file
    productivity.shutdown_scheduler()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_avatar_state_machine_12_states_and_truth_guards(companion_env):
    emitted = []
    avatar_manager.register_listener(lambda snap: emitted.append((snap["event"], snap["state"], snap["mic_active"], snap["audio_active"])))

    # Attempting LISTENING without active mic MUST NOT fake listening
    snap_fake_mic = avatar_manager.set_state("LISTENING", mic_active=False, source="test")
    assert snap_fake_mic["state"] == "IDLE"

    # Attempting SPEAKING without active audio MUST NOT fake speaking
    snap_fake_audio = avatar_manager.set_state("SPEAKING", audio_active=False, source="test")
    assert snap_fake_audio["state"] == "IDLE"

    # Verify all 12 official states work cleanly with truthful flags
    for st in (
        AvatarState.IDLE,
        AvatarState.LISTENING,
        AvatarState.THINKING,
        AvatarState.SPEAKING,
        AvatarState.HAPPY,
        AvatarState.SAD,
        AvatarState.ANGRY,
        AvatarState.JEALOUS,
        AvatarState.SLEEPING,
        AvatarState.ERROR,
        AvatarState.SURPRISED,
        AvatarState.SHY,
    ):
        snap = avatar_manager.set_state(
            st.value,
            mic_active=(st == AvatarState.LISTENING),
            audio_active=(st == AvatarState.SPEAKING),
            error_message="Backend error" if st == AvatarState.ERROR else None,
            source="unit_test",
        )
        assert snap["state"] == st.value
        assert snap["event"] == f"AVATAR_{st.value}"

    assert any(ev[0] == "AVATAR_JEALOUS" for ev in emitted)
    assert any(ev[0] == "AVATAR_SHY" for ev in emitted)
    assert any(ev[0] == "AVATAR_SURPRISED" for ev in emitted)
    assert any(ev[0] == "AVATAR_ERROR" for ev in emitted)


def test_companion_api_lifecycle_voice_wake_sleep_and_persistence(companion_env):
    events = []
    avatar_manager.register_listener(lambda s: events.append(dict(s)))

    with TestClient(server.app) as client:
        # 1. Companion HTML route serves minimal UI cleanly
        r_html = client.get("/companion")
        assert r_html.status_code == 200
        assert "BHUMI Desktop Companion" in r_html.text

        # 2. Live WebSocket /ws/avatar delivers initial snapshot + backend state updates
        with client.websocket_connect("/ws/avatar") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "avatar_state"

            # Ask emotional distress question -> Support Mode -> THINKING -> SAD/empathetic
            cmd_sad = client.post("/api/command", json={"query": "Aaj exam stress ki wajah se bahut pareshan hoon", "speak_output": False})
            assert cmd_sad.status_code == 200
            body_sad = cmd_sad.json()
            assert body_sad["support_mode"] is True
            assert body_sad["avatar_expression"] == "supportive"

            # Collect WS events pushed for THINKING -> SAD without blocking on extra reads
            seen_states = []
            for _ in range(6):
                ev = ws.receive_json()
                seen_states.append(ev.get("state"))
                if ev.get("state") == "SAD":
                    break
            assert "THINKING" in seen_states
            assert "SAD" in seen_states

        # 3. Playful jealousy expression emitted cleanly
        personality.PersonalitySettings.update_config(intensity="playfully_jealous", jealousy_enabled=True)
        cmd_j = client.post("/api/command", json={"query": "Gemini tumse zyada achha hai", "speak_output": False})
        assert cmd_j.status_code == 200
        assert cmd_j.json()["jealousy_active"] is True
        assert cmd_j.json()["avatar_state"] in ("JEALOUS", "ANGRY", "SHY", "SURPRISED", "HAPPY")

        # 4. Speaking interruption resets SPEAKING -> IDLE cleanly
        sp_on = client.post("/api/avatar/client-state", json={"state": "SPEAKING", "audio_active": True, "source": "test_tts"})
        assert sp_on.json()["state"] == "SPEAKING"
        sp_off = client.post("/api/avatar/client-state", json={"state": "IDLE", "audio_active": False, "source": "test_interrupt"})
        assert sp_off.json()["state"] == "IDLE"

        # 5. Goodbye -> SLEEPING, background passive speech ignored, Hey Bhumi wakes cleanly
        bye_res = client.post("/api/command", json={"query": "Ab so jao", "speak_output": False})
        assert bye_res.json()["sleep_mode"] is True
        assert client.get("/api/avatar/state").json()["state"] == "SLEEPING"

        passive = client.post("/api/command", json={"query": "hello dost chai piyoge", "input_source": "voice_passive"})
        assert passive.json()["ignored"] is True
        assert client.get("/api/avatar/state").json()["state"] == "SLEEPING"

        wake = client.post("/api/command", json={"query": "Hey Bhumi aaj kya time hai?", "input_source": "voice_wake"})
        assert wake.json()["success"] is True
        assert client.get("/api/avatar/state").json()["state"] != "SLEEPING"

        # 5b. AI backend provider failure emits honest ERROR state rather than faking ready
        fail_res = client.post("/api/command", json={"query": "Explain quantum entanglement deeply in physics"})
        assert fail_res.status_code == 200
        assert fail_res.json()["success"] is False
        assert client.get("/api/avatar/state").json()["state"] == "ERROR"

        # 6. Companion window + personality + quality settings persistence across DB re-init
        w1 = client.post("/api/companion/window", json={"action": "always_on_top", "value": False})
        w2 = client.post("/api/companion/window", json={"action": "click_through", "value": True})
        w3 = client.post("/api/companion/window", json={"action": "opacity", "value": 0.82})
        w4 = client.post("/api/companion/window", json={"action": "size", "value": 1.2})
        w5 = client.post("/api/companion/window", json={"action": "animation_quality", "value": "low"})
        w6 = client.post("/api/companion/window", json={"action": "bounds", "x": 420, "y": 140, "width": 410, "height": 580})
        p_upd = client.post("/api/personality", json={"expression_intensity": 1.35, "jealousy_intensity": 0.6})
        assert all(r.status_code == 200 for r in (w1, w2, w3, w4, w5, w6, p_upd))

        # Check CPU/RAM telemetry endpoint
        st = client.get("/api/companion/status").json()
        assert st["process_metrics"]["server_rss_mb"] > 0

    # Re-initialize DB connection simulating fresh app restart -> verify persistence
    db_store.init_db(str(companion_env))
    assert db_store.get_setting("companion_always_on_top") is False
    assert db_store.get_setting("companion_click_through") is True
    assert abs(float(db_store.get_setting("companion_transparency")) - 0.82) < 0.01
    assert abs(float(db_store.get_setting("companion_size")) - 1.2) < 0.01
    assert db_store.get_setting("animation_quality") == "low"
    assert db_store.get_setting("companion_x") == 420
    assert db_store.get_setting("companion_y") == 140
    assert abs(float(db_store.get_setting("expression_intensity")) - 1.35) < 0.01


def test_real_companion_page_all_12_states_and_lipsync_in_headless_chrome(companion_env):
    """Launches real FastAPI HTTP server + headless Chrome CDP to verify animated anime SVG rig, 12 states & lip-sync."""
    chrome = desktop_companion.find_app_browser()
    if not chrome:
        pytest.skip("Edge/Chrome executable not found")
    import websockets.sync.client as ws_sync

    port = _free_port()
    config = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning")
    uvi_server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=uvi_server.run, daemon=True)
    srv_thread.start()

    ready = False
    for _ in range(40):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/avatar/state", timeout=1.0) as r:
                if r.status == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.15)
    assert ready, "Uvicorn test server failed to become ready"

    td = tempfile.mkdtemp(prefix="bhumi_comp_dom_")
    cdp_port = _free_port()
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={td}",
            f"http://127.0.0.1:{port}/companion",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        ws_url = None
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=1.0) as r:
                    tabs = json.loads(r.read().decode("utf-8"))
                    page = next((t for t in tabs if t.get("type") == "page"), None)
                    if page and page.get("webSocketDebuggerUrl"):
                        ws_url = page["webSocketDebuggerUrl"]
                        break
            except Exception:
                time.sleep(0.2)
        assert ws_url, "CDP debugger failed to expose /companion page"

        req_id = 0

        def cdp_eval(conn, expr):
            nonlocal req_id
            req_id += 1
            cid = req_id
            conn.send(json.dumps({"id": cid, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True}}))
            while True:
                msg = json.loads(conn.recv(timeout=5))
                if msg.get("id") == cid:
                    res = msg.get("result", {}).get("result", {})
                    if "exceptionDetails" in msg.get("result", {}):
                        raise AssertionError(f"JS exception: {msg['result']['exceptionDetails']}")
                    return res.get("value")

        with ws_sync.connect(ws_url, open_timeout=5) as conn:
            # Wait for anime SVG rig initialization
            has_svg = False
            for _ in range(25):
                has_svg = bool(cdp_eval(conn, "Boolean(window.BhumiAvatar && document.querySelector('.bhumi-anime-svg'))"))
                if has_svg:
                    break
                time.sleep(0.15)
            assert has_svg, "BHUMI anime SVG rig failed to initialize inside /companion"

            # Verify live breathing motion (transforms actually change across RAF ticks)
            t1 = ""
            for _ in range(25):
                t1 = cdp_eval(conn, "document.querySelector('.bhumi-anime-svg g[id$=\"_root\"]')?.getAttribute('transform') || ''")
                if t1:
                    break
                time.sleep(0.04)
            time.sleep(0.28)
            t2 = cdp_eval(conn, "document.querySelector('.bhumi-anime-svg g[id$=\"_root\"]')?.getAttribute('transform') || ''")
            assert t1 != "" and t1 != t2, f"Expected live breathing transform animation, got '{t1}' vs '{t2}'"

            # Drive all 12 animation states + verify distinct state updates & lip-sync stop
            for st in ("IDLE", "LISTENING", "THINKING", "SPEAKING", "HAPPY", "SAD", "ANGRY", "JEALOUS", "SLEEPING", "ERROR", "SURPRISED", "SHY"):
                out = cdp_eval(conn, f"(() => {{ window.BhumiAvatar.setState('{st}'); return window.BhumiAvatar.state; }})()")
                assert out == st

            # Verify audio-driven speech boundary opens mouth and stops cleanly on IDLE
            cdp_eval(conn, "window.BhumiAvatar.setState('SPEAKING'); window.BhumiAvatar.setSynthSpeaking(true); window.BhumiAvatar.pulseSpeechBoundary(7);")
            time.sleep(0.18)
            mouth_open_d = cdp_eval(conn, "document.querySelector('.bhumi-anime-svg path[id$=\"_mouthOuter\"]')?.getAttribute('d') || ''")
            assert "Z" in mouth_open_d, f"Expected open speaking mouth SVG path, got: {mouth_open_d}"

            cdp_eval(conn, "window.BhumiAvatar.setState('IDLE');")
            time.sleep(0.22)
            mouth_closed_d = cdp_eval(conn, "document.querySelector('.bhumi-anime-svg path[id$=\"_mouthOuter\"]')?.getAttribute('d') || ''")
            assert "Z" not in mouth_closed_d, f"Mouth did not stop moving after IDLE: {mouth_closed_d}"

            # Verify crash isolation leaves DOM safely recovered without uncaught crash
            cdp_eval(conn, "window.BhumiAvatar.handleRendererCrash(new Error('Simulated renderer failure'));")
            err_state = cdp_eval(conn, "window.BhumiAvatar.state")
            assert err_state == "ERROR"
    finally:
        uvi_server.should_exit = True
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        shutil.rmtree(td, ignore_errors=True)


def test_windows_desktop_companion_shell_controls(companion_env):
    assert desktop_companion.find_app_browser() is not None
    wl, wt, wr, wb = desktop_companion.get_work_area()
    assert wr - wl >= 640 and wb - wt >= 480

    shell = desktop_companion.DesktopCompanionShell(port=8000, launch_server=False)
    # Default bounds land cleanly in bottom-right above taskbar
    x, y, w, h = shell._compute_target_bounds({"x": -1, "y": -1, "width": 380, "height": 540, "size": 1.0})
    assert x >= wl and y >= wt and x + w <= wr and y + h <= wb

    # Compact mode shrinks window cleanly
    cx, cy, cw, ch = shell._compute_target_bounds({"x": 100, "y": 100, "compact_mode": True, "size": 1.0})
    assert (cx, cy, cw, ch) == (100, 100, 250, 320)

    # Required launcher/icon assets & startup flag exist
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert os.path.exists(os.path.join(root, "assets", "bhumi_tray.ico"))
    assert os.path.exists(os.path.join(root, "start_companion.bat"))
    st_dir = str(companion_env.parent / "StartupTest")
    res = __import__("system").set_windows_autostart(True, startup_dir=st_dir, companion_mode=True)
    assert res["enabled"] is True
    with open(res["launcher_path"], "r", encoding="utf-8") as f:
        assert "start_companion.bat" in f.read()
