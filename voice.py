"""
BHUMI AI V4 — Voice Module Facade

Preserves all legacy BHUMI voice module functions while delegating real-time
audio capture, WebRTC+Silero neural VAD, echo cancellation / barge-in guard,
dedicated single-word 'Bhumi' wake engine, and hybrid offline/online ASR to
voice_pipeline.voice_engine.
"""

import importlib.util
import re
import threading
import time
from difflib import SequenceMatcher
from typing import Any, Callable, Optional

import db_store
from logger import log_error, log_info
from voice_pipeline import (
    WAKE_WORD_PATTERN,
    compute_rms_energy,
    extract_wake_command,
    voice_engine,
)
import voice_models

try:
    import pythoncom
except ImportError:
    pythoncom = None

try:
    import win32com.client
except ImportError:
    win32com = None

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import speech_recognition as sr
except ImportError:
    sr = None

try:
    import webrtcvad
except ImportError:
    webrtcvad = None

try:
    import onnxruntime as ort
except ImportError:
    ort = None

try:
    import ctranslate2
except ImportError:
    ctranslate2 = None

_tts_lock = threading.Lock()
_active_pyttsx_engine = None
_tts_stop_event = threading.Event()

# Exported regex constants kept compatible with single-word "Bhumi" wake policy
WAKE_REGEX = WAKE_WORD_PATTERN
STRICT_WAKE_REGEX = WAKE_WORD_PATTERN


def stop_speaking():
    """Immediately stop active local/web TTS playback and notify EchoGuard."""
    global _active_pyttsx_engine
    _tts_stop_event.set()
    voice_engine.echo.notify_tts_stop()
    eng = _active_pyttsx_engine
    if eng is not None:
        try:
            eng.stop()
        except Exception:
            pass
    _active_pyttsx_engine = None


def clear_audio_buffers():
    """Safely clear pending captured audio buffers and stop active TTS."""
    stop_speaking()
    try:
        with voice_engine._utterance_cv:
            voice_engine._utterance_q.clear()
    except Exception:
        pass


_DUP_LOCK = threading.Lock()
_LAST_TRANSCRIPT = ""
_LAST_TRANSCRIPT_TS = 0.0


def is_duplicate_utterance(text: str, window_sec: float = 2.2) -> bool:
    global _LAST_TRANSCRIPT, _LAST_TRANSCRIPT_TS
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not norm:
        return True
    now = time.monotonic()
    with _DUP_LOCK:
        if (
            (norm == _LAST_TRANSCRIPT or (
                min(len(norm), len(_LAST_TRANSCRIPT)) >= 8
                and SequenceMatcher(None, norm, _LAST_TRANSCRIPT).ratio() >= 0.94
            ))
            and (now - _LAST_TRANSCRIPT_TS) <= window_sec
        ):
            return True
        _LAST_TRANSCRIPT = norm
        _LAST_TRANSCRIPT_TS = now
        return False


def get_voice_capabilities() -> dict:
    models = voice_models.get_models_status()
    diag = voice_engine.get_diagnostics()
    return {
        "wake_word": str(db_store.get_setting("wake_word", "Bhumi")),
        "online_stt_google": sr is not None,
        "online_tts_edge": importlib.util.find_spec("edge_tts") is not None,
        "offline_tts_sapi5": pyttsx3 is not None or win32com is not None,
        "offline_stt_whisper_ct2": ctranslate2 is not None and bool(models["whisper_tiny"]["installed"]),
        "offline_stt_vosk": importlib.util.find_spec("vosk") is not None and bool(models["vosk_en_in"]["installed"]),
        "offline_stt_faster_whisper_installed": importlib.util.find_spec("faster_whisper") is not None,
        "offline_tts_piper_installed": importlib.util.find_spec("piper") is not None,
        "neural_vad_silero": ort is not None and bool(models["silero_vad"]["installed"]),
        "webrtc_vad": webrtcvad is not None,
        "local_rms_vad": True,
        "mic_connected": bool(diag.get("mic_connected", False)),
        "mic_name": diag.get("mic_name", ""),
        "speech_recognition_engine": str(db_store.get_setting("speech_recognition_engine", "auto")),
        "recognition_model": str(db_store.get_setting("recognition_model", "tiny")),
        "voice_speed": float(db_store.get_setting("voice_speed", 1.05)),
        "voice_volume": float(db_store.get_setting("voice_volume", 1.0)),
        "voice_pitch_hz": int(db_store.get_setting("voice_pitch_hz", 12)),
        "voice_name": str(db_store.get_setting("voice_name", "hi-IN-SwaraNeural")),
    }


def _speak_sync(audio: str):
    """Internal synchronous SAPI5 fallback playback with EchoGuard tracking."""
    global _active_pyttsx_engine
    if not audio:
        return
    _tts_stop_event.clear()
    print(f"\nBHUMI: {audio}")

    est_sec = max(1.0, len(audio) / 11.5)
    voice_engine.echo.notify_tts_start(audio, duration_est_sec=est_sec)

    with _tts_lock:
        try:
            if _tts_stop_event.is_set():
                return
            if pythoncom:
                try:
                    pythoncom.CoInitialize()
                except Exception:
                    pass

            spoken = False
            if pyttsx3:
                try:
                    try:
                        engine = pyttsx3.init("sapi5")
                    except Exception:
                        engine = pyttsx3.init()
                    _active_pyttsx_engine = engine
                    voices = engine.getProperty("voices")
                    if voices:
                        chosen = voices[0].id
                        for v in voices:
                            vname = (getattr(v, "name", "") or "").lower()
                            if any(k in vname for k in ["heera", "neerja", "zira", "female", "kalpana"]):
                                chosen = v.id
                                break
                        engine.setProperty("voice", chosen)
                    speed = max(0.7, min(1.5, float(db_store.get_setting("voice_speed", 1.05))))
                    vol = max(0.0, min(1.0, float(db_store.get_setting("voice_volume", 1.0))))
                    engine.setProperty("rate", int(165 * speed))
                    engine.setProperty("volume", vol)
                    engine.say(audio)
                    engine.runAndWait()
                    try:
                        engine.stop()
                    except Exception:
                        pass
                    _active_pyttsx_engine = None
                    del engine
                    spoken = True
                except Exception as e:
                    _active_pyttsx_engine = None
                    log_error("pyttsx3 speech playback error", e)

            if not spoken and win32com and not _tts_stop_event.is_set():
                try:
                    speaker = win32com.client.Dispatch("SAPI.SpVoice")
                    speaker.Speak(audio)
                except Exception as ex:
                    log_error("SAPI.SpVoice fallback error", ex)
        finally:
            voice_engine.echo.notify_tts_stop()


def speak(audio, blocking=True):
    """Output speech using local SAPI5 TTS engine (CLI mode)."""
    if not audio:
        return
    if not blocking:
        threading.Thread(target=_speak_sync, args=(audio,), daemon=True).start()
    else:
        _speak_sync(audio)


def listen_microphone(timeout=7, phrase_time_limit=12):
    """
    On-demand microphone capture routed through persistent WebRTC + Silero VAD
    and Hybrid ASR pipeline.
    Returns: { "success": bool, "query": str, "error": str }
    """
    eff_timeout = float(db_store.get_setting("recognition_timeout_sec", timeout) or timeout)
    return voice_engine.capture_single_utterance(timeout_sec=eff_timeout)


def pause_wake_listener():
    voice_engine.pause()


def resume_wake_listener():
    voice_engine.resume()


def is_wake_listener_running() -> bool:
    return bool(voice_engine.running)


def stop_wake_listener():
    voice_engine.stop()


def start_wake_listener(
    on_wake_callback: Callable[..., Any],
    on_utterance_callback: Optional[Callable[[str, dict], Any]] = None,
    on_barge_in_callback: Optional[Callable[[], Any]] = None,
) -> bool:
    """
    Start continuous V4 single-word 'Bhumi' wake-word + active-conversation ASR listener.
    Supports both 2-arg (transcript, command) and 3-arg (transcript, command, meta) wake callbacks.
    """
    def _wake_adapter(transcript: str, command: str, meta: dict):
        try:
            on_wake_callback(transcript, command, meta)
        except TypeError:
            on_wake_callback(transcript, command)

    def _utt_adapter(transcript: str, meta: dict):
        if on_utterance_callback is not None:
            on_utterance_callback(transcript, meta)

    return voice_engine.start(_wake_adapter, _utt_adapter, on_barge_in_callback)


def takeCommand():
    """CLI voice capture with graceful text fallback."""
    res = listen_microphone(timeout=7, phrase_time_limit=12)
    if res.get("success"):
        return res["query"].lower()

    if res.get("error") and "no voice" not in res["error"].lower():
        print(f"\n[Notice] {res['error']}")

    try:
        print("Microphone notice. Switching to text input mode...")
        query = input("You (Type command or press Enter to retry): ").strip()
        return query.lower()
    except (KeyboardInterrupt, EOFError):
        return "exit"
