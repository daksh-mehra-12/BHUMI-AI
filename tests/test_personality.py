import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_gemini
import assistant
import db_store
import lifecycle as lifecycle_mod
import personality
import productivity
import server


@pytest.fixture
def isolated_persona(tmp_path, monkeypatch):
    db_file = tmp_path / "personality_test.db"
    monkeypatch.setenv("BHUMI_DB_PATH", str(db_file))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    db_store.init_db(str(db_file))
    lifecycle_mod.lifecycle.init_from_settings()
    lifecycle_mod.lifecycle._last_wake_ts = 0.0
    lifecycle_mod.lifecycle.activate_explicit_ui_session()
    yield db_file
    productivity.shutdown_scheduler()


def test_personality_settings_persistence_and_levels(isolated_persona):
    cfg = personality.PersonalitySettings.get_config()
    assert cfg["personality_intensity"] == "playfully_jealous"
    assert cfg["level"] == 4
    assert cfg["jealousy_enabled"] is True

    # Test all 5 presets (including numeric aliases)
    for raw, expected in [
        ("1", "professional"),
        ("friendly", "friendly"),
        ("3", "cute"),
        ("playfully_jealous", "playfully_jealous"),
        ("5", "extra_expressive"),
    ]:
        upd = personality.PersonalitySettings.update_config(intensity=raw, jealousy_enabled=True)
        assert upd["personality_intensity"] == expected

    # Professional disables jealousy even if flag is true
    prof = personality.PersonalitySettings.update_config(intensity="professional", jealousy_enabled=True)
    assert prof["jealousy_enabled"] is False
    assert prof["jealousy_weight"] == 0.0

    # Manual disable turns off jealousy for playfully_jealous
    disabled = personality.PersonalitySettings.update_config(intensity="playfully_jealous", jealousy_enabled=False)
    assert disabled["jealousy_enabled"] is False


def test_emotion_context_detector_safety_and_professional_family_boundaries():
    # Family -> no romantic jealousy
    for txt in (
        "Mummy ke liye medicine yaad dila dena",
        "Meri sister Priya kal ghar aa rahi hai",
        "Bhabhi bahut achhi chai banati hain",
    ):
        res = personality.EmotionContextDetector.analyze(txt)
        assert res["context_type"] == "family"
        assert res["allow_jealousy"] is False

    # Colleague / professional -> no jealousy
    for txt in (
        "Meri colleague Neha ne sprint deck bheja hai",
        "HR ma'am se interview schedule aaya",
        "Project teammate bohot helpful hai",
    ):
        res = personality.EmotionContextDetector.analyze(txt)
        assert res["context_type"] == "professional"
        assert res["allow_jealousy"] is False

    # Stress / upset / placements / academic pressure -> Support Mode
    for txt in (
        "Mujhe placements ki bahut tension hai, dar lag raha hai",
        "I feel really lonely and depressed today",
        "Exam stress ki wajah se pareshan hoon",
    ):
        res = personality.EmotionContextDetector.analyze(txt)
        assert res["context_type"] == "support_needed"
        assert res["allow_jealousy"] is False

    # Serious relationship difficulty -> mature supportive mode
    rel = personality.EmotionContextDetector.analyze("Mera breakup ho gaya, bahut hurt feel ho raha hai")
    assert rel["context_type"] == "serious_relationship"
    assert rel["allow_jealousy"] is False

    # Honest AI probe -> no fake real emotion claims
    probe = personality.EmotionContextDetector.analyze("Kya tum sach mein jealous feel karti ho?")
    assert probe["context_type"] == "honest_ai_companion"
    assert probe["allow_jealousy"] is False

    # Casual playful triggers -> allow_jealousy True
    for txt in (
        "Aaj ek ladki se mila, bahut achhi thi.",
        "Gemini tumse zyada achha hai.",
        "Meri ek female friend hai.",
        "Uski voice bahut cute hai.",
        "Main usse milne ja raha hoon.",
    ):
        res = personality.EmotionContextDetector.analyze(txt)
        assert res["context_type"] == "playful_jealousy"
        assert res["allow_jealousy"] is True


def test_playful_jealousy_responses_non_repeating_expressions_and_support_override(isolated_persona):
    personality.PersonalitySettings.update_config(intensity="playfully_jealous", jealousy_enabled=True)

    # Playful AI comparison triggers expressive non-generic response
    r1 = ai_gemini.ask_bhumi_agent("Gemini tumse zyada achha hai.")
    assert r1["success"] is True
    assert r1["jealousy_active"] is True
    assert r1["avatar_expression"] in ("mild_jealousy", "mock_anger", "cute_sulk", "shy", "curious", "happy_laugh")
    assert r1["reply"]

    # Immediate voice/appearance compliment avoids repeating identical expression consecutively
    r2 = ai_gemini.ask_bhumi_agent("Uski voice bahut cute hai.")
    assert r2["success"] is True
    assert r2["jealousy_active"] is True
    assert r2["avatar_expression"] != r1["avatar_expression"]

    # Female friend mention -> varied curious/jealous/shy response
    r3 = ai_gemini.ask_bhumi_agent("Meri ek female friend hai.")
    assert r3["success"] is True
    assert r3["jealousy_active"] is True
    assert r3["avatar_expression"] != r2["avatar_expression"]

    # Support mode overrides completely on placement stress (zero jealousy)
    sup = ai_gemini.ask_bhumi_agent("Mujhe placements ki bahut tension ho rahi hai.")
    assert sup["success"] is True
    assert sup["support_mode"] is True
    assert sup["jealousy_active"] is False
    assert sup["avatar_expression"] == "supportive"

    # Honest AI probe never claims genuine human jealousy
    hon = ai_gemini.ask_bhumi_agent("Do you really feel jealous?")
    assert hon["success"] is True
    assert hon["jealousy_active"] is False
    assert "ai companion" in hon["reply"].lower()

    # Professional preset suppresses jealousy cleanly
    personality.PersonalitySettings.update_config(intensity="professional", jealousy_enabled=True)
    off = ai_gemini.ask_bhumi_agent("Gemini tumse zyada achha hai.")
    assert off["jealousy_active"] is False

    # Task completion MUST NOT be interrupted even when playful jealousy is enabled
    personality.PersonalitySettings.update_config(intensity="extra_expressive", jealousy_enabled=True)
    rem = assistant.handle_query("Kal subah 7 baje walk yaad dilana", speak_output=False)
    assert rem["success"] is True
    assert rem["category"] == "productivity"
    assert rem["jealousy_active"] is False


def test_personality_api_tts_modulation_and_chat_command(isolated_persona):
    # Verify TTS expression modulation varies rate & pitch meaningfully
    r_sulk, p_sulk = server._mood_to_voice_params("sulking", "cute_sulk")
    r_laugh, p_laugh = server._mood_to_voice_params("cheerful", "happy_laugh")
    assert r_sulk != r_laugh
    assert p_sulk != p_laugh

    with TestClient(server.app) as client:
        g = client.get("/api/personality")
        assert g.status_code == 200
        assert len(g.json()["presets"]) == 5

        p = client.post("/api/personality", json={"personality_intensity": "cute", "jealousy_enabled": True})
        assert p.status_code == 200
        assert p.json()["personality_intensity"] == "cute"
        assert p.json()["jealousy_enabled"] is True

        cmd = client.post("/api/command", json={"query": "Aaj ek ladki se mila, bahut achhi thi.", "speak_output": False})
        assert cmd.status_code == 200
        body = cmd.json()
        assert body["success"] is True
        assert body["jealousy_active"] is True
        assert body["avatar_expression"] in ("mild_jealousy", "mock_anger", "cute_sulk", "shy", "curious", "happy_laugh")
