import os
import pathlib
import sys
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_gemini
import assistant
import db_store
from lifecycle import AssistantState, lifecycle
import server
import voice
import voice_models
from voice_pipeline import DualStageVAD, EchoGuard, VoiceEngine, extract_wake_command


def _synthesize_sapi_pcm(text: str, wav_path: pathlib.Path) -> np.ndarray:
    """Render real 16kHz mono int16 speech audio via Windows SAPI5 SpFileStream."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    fmt = win32com.client.Dispatch("SAPI.SpAudioFormat")
    fmt.Type = 18  # SAFT16kHz16BitMono
    stream.Format = fmt
    stream.Open(str(wav_path), 3, False)
    sp = win32com.client.Dispatch("SAPI.SpVoice")
    sp.Rate = 0
    sp.AudioOutputStream = stream
    sp.Speak(text)
    stream.Close()

    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype=np.int16).copy()


@pytest.fixture
def v4_env(tmp_path, monkeypatch):
    db_file = tmp_path / "bhumi_v4_test.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    db_store.init_db(str(db_file))
    lifecycle.init_from_settings()
    lifecycle._last_wake_ts = 0.0
    lifecycle.activate_explicit_ui_session()
    yield tmp_path


def test_default_wake_word_is_bhumi_not_hey_bhumi(v4_env):
    assert db_store.DEFAULT_SETTINGS["wake_word"] == "Bhumi"
    assert db_store.get_setting("wake_word") == "Bhumi"

    # Single-word Bhumi wakes reliably; third-person descriptive mention does not
    assert extract_wake_command("Bhumi", strict=True) == (True, "")
    assert extract_wake_command("bhumi open youtube", strict=True) == (True, "open youtube")
    assert extract_wake_command("भूमि", strict=True) == (True, "")
    assert extract_wake_command("bhumi acha naam hai", strict=True)[0] is False

    # Wake greeting & goodbye copy match V4 spec (no "Hey Bhumi" default)
    greet = ai_gemini.generate_proactive_message("wake")
    assert "Haan bolo, sun rahi hoon" in greet["message"]
    assert "hey bhumi" not in greet["message"].lower()

    bye = assistant.handle_query("Bye Bhumi", speak_output=False)
    assert "bas Bhumi bol dena" in bye["message"]
    assert "hey bhumi" not in bye["message"].lower()
    assert bye["gesture"] == "waving_goodbye"

    # Check UI & launcher scripts removed stale "Hey Bhumi" default
    root = pathlib.Path(__file__).resolve().parent.parent
    for rel in ("frontend/index.html", "frontend/companion.html", "run.py", "start_bhumi.bat", "start_companion.bat"):
        txt = (root / rel).read_text(encoding="utf-8", errors="ignore").lower()
        assert "hey bhumi" not in txt, f"Found stale 'Hey Bhumi' in {rel}"


def test_real_audio_vad_wake_and_false_positive_rejection(v4_env):
    engine = VoiceEngine()
    wav_dir = v4_env / "wavs"
    wav_dir.mkdir(exist_ok=True)

    pcm_bhumi = _synthesize_sapi_pcm("Bhumi", wav_dir / "bhumi.wav")
    pcm_bhumi_cmd = _synthesize_sapi_pcm("Bhumi, what is the time", wav_dir / "bhumi_cmd.wav")
    pcm_boom_word = _synthesize_sapi_pcm("Booming", wav_dir / "boom_word.wav")
    pcm_booming = _synthesize_sapi_pcm("Booming sound in theater", wav_dir / "booming.wav")
    pcm_roommate = _synthesize_sapi_pcm("My roommate is busy right now", wav_dir / "roommate.wav")

    # 1) Silero Neural VAD distinguishes spoken audio vs flat noise
    vad = DualStageVAD()
    vad.reset()
    max_speech_prob = 0.0
    for i in range(0, len(pcm_bhumi) - 320, 320):
        _, prob, _ = vad.evaluate_frame(pcm_bhumi[i : i + 320], noise_floor_rms=60.0, sensitivity=0.65)
        max_speech_prob = max(max_speech_prob, prob)
    assert max_speech_prob >= 0.45

    vad.reset()
    low_noise = np.random.randint(-12, 12, size=1600, dtype=np.int16)
    noise_probs = [vad.evaluate_frame(low_noise[i : i + 320], noise_floor_rms=50.0)[1] for i in range(0, 1280, 320)]
    assert max(noise_probs) < 0.35

    # 2) Wake detector accepts single-word "Bhumi" & extracts trailing command, rejects confusable speech
    r_wake = engine.wake.score_utterance(pcm_bhumi, sensitivity=0.68)
    assert r_wake["detected"] is True, f"Expected single-word 'Bhumi' wake, got {r_wake}"

    r_cmd = engine.wake.score_utterance(pcm_bhumi_cmd, sensitivity=0.68)
    assert r_cmd["detected"] is True, f"Expected 'Bhumi, what is the time' wake, got {r_cmd}"
    assert "time" in r_cmd["command"].lower(), f"Expected 'time' command, got {r_cmd}"

    r_boom_word = engine.wake.score_utterance(pcm_boom_word, sensitivity=0.68)
    assert r_boom_word["detected"] is False, f"False wake on single word 'Booming': {r_boom_word}"

    r_boom = engine.wake.score_utterance(pcm_booming, sensitivity=0.68)
    assert r_boom["detected"] is False, f"False wake on 'Booming': {r_boom}"

    r_room = engine.wake.score_utterance(pcm_roommate, sensitivity=0.68)
    assert r_room["detected"] is False, f"False wake on 'Roommate': {r_room}"

    # 3) Acoustic MFCC-DTW calibration enrollment persists and scores consistently
    cal = engine.wake.save_calibration_sample(pcm_bhumi)
    assert cal["success"] is True and cal["samples"] >= 1
    r_enrolled = engine.wake.score_utterance(pcm_bhumi, sensitivity=0.68)
    assert r_enrolled["detected"] is True
    assert r_enrolled["dtw_score"] >= 0.85


def test_echo_guard_and_barge_in(v4_env):
    guard = EchoGuard()
    guard.notify_tts_start("Haan bolo, sun rahi hoon! Aaj ka mausam accha hai.", duration_est_sec=4.0)
    assert guard.is_tts_playing() is True

    # Self-echo must be dropped
    assert guard.is_self_echo("Haan bolo sun rahi hoon aaj ka mausam") is True
    assert guard.echo_rejected_count == 1

    # Distinct user interruption passes self-echo check
    assert guard.is_self_echo("Open Chrome please") is False

    # Double-talk barge-in respects 320ms onset grace period, then fires when speech exceeds echo floor
    for _ in range(10):
        guard.update_echo_floor(160.0)
    assert guard.should_trigger_barge_in(680.0, speech_prob=0.92, consecutive_speech_frames=5) is False
    guard._tts_started_ts -= 0.5
    assert guard.should_trigger_barge_in(170.0, speech_prob=0.60, consecutive_speech_frames=5) is False
    assert guard.should_trigger_barge_in(680.0, speech_prob=0.92, consecutive_speech_frames=7) is True

    guard.notify_tts_stop()
    assert guard.is_tts_playing() is False


def test_auto_asr_avoids_unneeded_online_fallback_and_uses_one_language(v4_env, monkeypatch):
    from voice_pipeline import HybridASR

    asr = HybridASR()
    google_languages = []
    monkeypatch.setattr(
        asr,
        "transcribe_whisper",
        lambda *args, **kwargs: {
            "success": True, "text": "Rahul ko message bhejo", "confidence": 0.51,
            "language": "hi", "engine": "whisper-tiny",
        },
    )
    monkeypatch.setattr(
        asr,
        "transcribe_google",
        lambda pcm, language: google_languages.append(language) or {"success": False, "text": ""},
    )
    monkeypatch.setattr(asr, "transcribe_vosk", lambda pcm: pytest.fail("Vosk should not be needed"))

    local_result = asr.transcribe(np.zeros(16000, dtype=np.int16))
    assert local_result["engine"] == "whisper-tiny"
    assert google_languages == []

    monkeypatch.setattr(
        asr,
        "transcribe_whisper",
        lambda *args, **kwargs: {
            "success": False, "text": "", "confidence": 0.0, "language": "hi",
        },
    )
    monkeypatch.setattr(
        asr,
        "transcribe_google",
        lambda pcm, language: google_languages.append(language) or {
            "success": True, "text": "Rahul ko message bhejo", "confidence": 0.8, "engine": "google-stt",
        },
    )
    online_result = asr.transcribe(np.zeros(16000, dtype=np.int16))
    assert online_result["engine"] == "google-stt"
    assert google_languages == ["hi-IN"]


def test_voice_turn_claim_suppresses_duplicate_while_request_is_running(v4_env):
    first = server._claim_voice_turn("Open YouTube please")
    assert first is not None
    assert server._claim_voice_turn("Open YouTube please") is None
    server._release_voice_turn(first)
    second = server._claim_voice_turn("Open YouTube please")
    assert second is not None
    server._release_voice_turn(second)


def test_continuous_conversation_without_repeating_wake_and_api_routes(v4_env):
    with TestClient(server.app) as client:
        # Goodbye enters WAKE_WORD_STANDBY
        bye = client.post("/api/command", json={"query": "Ab so jao", "speak_output": False, "input_source": "text"}).json()
        assert bye["lifecycle_state"] == AssistantState.WAKE_WORD_ONLY.value

        # Passive voice without wake stays ignored
        passive = client.post("/api/command", json={"query": "open calculator", "speak_output": False, "input_source": "voice_passive"}).json()
        assert passive["ignored"] is True

        # Single word "Bhumi" wakes session
        wake = client.post("/api/command", json={"query": "Bhumi", "speak_output": False, "input_source": "voice_wake"}).json()
        assert wake["success"] is True
        assert wake["lifecycle_state"] == AssistantState.ACTIVE_CONVERSATION.value
        assert "Haan bolo, sun rahi hoon" in wake["message"]

        # Follow-up passive utterances execute continuously WITHOUT repeating "Bhumi"
        turn2 = client.post("/api/command", json={"query": "calculate 15 + 27", "speak_output": False, "input_source": "voice_passive"}).json()
        assert turn2["success"] is True
        assert turn2["data"]["result"] == 42

        # V4 Device, Diagnostics, Models, Settings & Client Playback APIs return real structured data
        devs = client.get("/api/voice/devices").json()
        assert "devices" in devs and isinstance(devs["devices"], list)

        diag = client.get("/api/voice/diagnostics").json()
        assert "input_level_rms" in diag
        assert "models" in diag
        assert diag["models"]["silero_vad"]["installed"] is True
        assert diag["models"]["whisper_tiny"]["installed"] is True

        upd = client.post("/api/voice/settings", json={"updates": {"vad_sensitivity": 0.72, "avatar_outfit": "hoodie", "environment_theme": "night"}}).json()
        assert upd["success"] is True
        assert upd["settings"]["vad_sensitivity"] == 0.72
        assert upd["settings"]["avatar_outfit"] == "hoodie"

        pb_on = client.post("/api/tts/client-playback", json={"active": True, "text": "Hello Bhumi"}).json()
        assert pb_on["tts_playing"] is True
        pb_off = client.post("/api/tts/client-playback", json={"active": False}).json()
        assert pb_off["tts_playing"] is False

        barge = client.post("/api/voice/barge-in").json()
        assert barge["success"] is True and barge["type"] == "barge_in"


def test_external_3d_avatar_loader_and_physical_gestures_are_wired():
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(project_root, "frontend", "avatar.js"), encoding="utf-8") as handle:
        avatar_js = handle.read()
    with open(os.path.join(project_root, "frontend", "index.html"), encoding="utf-8") as handle:
        index_html = handle.read()

    assert "three-vrm" in avatar_js
    assert ".glb" in avatar_js and ".vrm" in avatar_js
    assert "Licensed GLB / VRM 3D Avatar" in index_html
    assert "ges === 'nod'" in avatar_js
    assert "ges === 'shake_head'" in avatar_js
    assert "ges === 'waving_goodbye'" in avatar_js
