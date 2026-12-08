import asyncio
import datetime
from difflib import SequenceMatcher
import json
import os
import re
import secrets
import sys
import threading
import time
from typing import Optional, List, Any, Dict
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Response, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    import edge_tts
except ImportError:
    edge_tts = None

import ai_gemini
from ai_providers import model_manager
import assistant
from avatar_state import avatar_manager
import browser as browser_mod
import db_store
import file_manager as file_mod
from lifecycle import AssistantState, lifecycle
import logger as logger_mod
import multimedia as media_mod
import news as news_mod
from perf_monitor import perf_monitor
from personality import AvatarEmotionMapper, PersonalitySettings, personality_engine
import priority_tasks
import proactive_engine
import productivity as prod_mod
import system as system_mod
import utility as util_mod
import vision_ocr
import voice as voice_mod
import voice_models
from voice_pipeline import AudioDeviceManager, voice_engine
import weather as weather_mod
from whatsapp_service import whatsapp_service

app = FastAPI(
    title="BHUMI AI Operating System",
    description="Emotionally Intelligent 3D Agentic AI Companion & OS Assistant",
    version="3.0.0"
)

# Thread-safe broadcast state for WebSocket clients
_voice_ws_clients: List[tuple[WebSocket, asyncio.AbstractEventLoop, asyncio.Queue]] = []
_wa_ws_clients: List[tuple[WebSocket, asyncio.AbstractEventLoop, asyncio.Queue]] = []
_avatar_ws_clients: List[tuple[WebSocket, asyncio.AbstractEventLoop, asyncio.Queue]] = []
_companion_ws_clients: List[tuple[WebSocket, asyncio.AbstractEventLoop, asyncio.Queue]] = []
_companion_proc = None
_voice_turn_lock = threading.Lock()
_active_voice_turns: set[str] = set()


def _broadcast_ws(clients: list, payload: dict):
    for _, loop, q in list(clients):
        try:
            loop.call_soon_threadsafe(q.put_nowait, payload)
        except Exception:
            pass


def _claim_voice_turn(transcript: str) -> Optional[str]:
    """Prevent repeated ASR results from starting a second slow voice action."""
    normalized = re.sub(r"[^\w\u0900-\u097f]+", " ", transcript.lower()).strip()
    if not normalized:
        return None
    with _voice_turn_lock:
        for active in _active_voice_turns:
            if normalized == active or (
                min(len(normalized), len(active)) >= 8
                and SequenceMatcher(None, normalized, active).ratio() >= 0.92
            ):
                return None
        _active_voice_turns.add(normalized)
    return normalized


def _release_voice_turn(turn_key: str) -> None:
    with _voice_turn_lock:
        _active_voice_turns.discard(turn_key)

# Enable CORS for local development and browser access
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o.strip()
        for o in os.getenv(
            "BHUMI_ALLOWED_ORIGINS",
            "http://127.0.0.1:8000,http://localhost:8000",
        ).split(",")
        if o.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With", "X-Bhumi-Token"],
)


def _authorized_websocket(websocket: WebSocket) -> bool:
    """Allow loopback/browser clients, and enforce optional API token plus allowed Origins for WS."""
    origin = (websocket.headers.get("origin") or "").strip()
    if origin:
        allowed_origins = {
            o.strip()
            for o in os.getenv(
                "BHUMI_ALLOWED_ORIGINS",
                "http://127.0.0.1:8000,http://localhost:8000",
            ).split(",")
            if o.strip()
        }
        if origin not in allowed_origins:
            return False

    expected = os.getenv("BHUMI_API_TOKEN", "").strip()
    if not expected:
        return True
    provided = (
        websocket.headers.get("x-bhumi-token", "")
        or websocket.headers.get("authorization", "").removeprefix("Bearer ").strip()
        or websocket.query_params.get("token", "")
        or websocket.headers.get("sec-websocket-protocol", "")
    )
    return bool(provided and secrets.compare_digest(provided.strip(), expected))


@app.middleware("http")
async def verify_optional_local_token(request: Request, call_next):
    """Enforce X-Bhumi-Token / Bearer auth on /api/* when BHUMI_API_TOKEN is configured in .env."""
    expected = os.getenv("BHUMI_API_TOKEN", "").strip()
    if expected and request.url.path.startswith("/api/"):
        provided = (
            request.headers.get("X-Bhumi-Token", "")
            or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        )
        if not provided or not secrets.compare_digest(provided, expected):
            return Response(content='{"detail":"Unauthorized"}', status_code=401, media_type="application/json")
    return await call_next(request)

# Ensure directories exist
for dir_name in ["Photos", "QRCodes", "Recordings", "Screenshots", "logs", "frontend"]:
    os.makedirs(os.path.join(os.getcwd(), dir_name), exist_ok=True)

# Mount media directories as static endpoints so browser can view images and play audio
app.mount("/Photos", StaticFiles(directory="Photos"), name="photos")
app.mount("/QRCodes", StaticFiles(directory="QRCodes"), name="qrcodes")
app.mount("/Recordings", StaticFiles(directory="Recordings"), name="recordings")
app.mount("/Screenshots", StaticFiles(directory="Screenshots"), name="screenshots")


# Request Models
class CommandRequest(BaseModel):
    query: str
    speak_output: bool = False
    input_source: str = "text"
    camera_frame_b64: Optional[str] = None


class WebcamFrameRequest(BaseModel):
    image_base64: Optional[str] = None
    force: bool = False


class VolumeRequest(BaseModel):
    action: str  # "up", "down", "mute", "set"
    value: Optional[int] = None


class BrightnessRequest(BaseModel):
    value: int


class TodoRequest(BaseModel):
    task: str


class NoteRequest(BaseModel):
    content: str


class QRRequest(BaseModel):
    data: str


class PasswordRequest(BaseModel):
    length: int = 14


class CurrencyRequest(BaseModel):
    amount: float = 100.0
    from_currency: str = "USD"
    to_currency: str = "INR"


class CalculateRequest(BaseModel):
    expression: str


class ClipboardRequest(BaseModel):
    text: str


class ProactiveRequest(BaseModel):
    trigger: str = "idle"
    cpu: Optional[float] = None


class TTSRequest(BaseModel):
    text: str
    mood: Optional[str] = "warm"
    expression: Optional[str] = ""


class TTSClientPlaybackRequest(BaseModel):
    active: bool
    text: str = ""
    duration_sec: float = 0.0


class VoiceCalibrateRequest(BaseModel):
    duration_sec: float = 0.8


class VoiceWakeCalibrateRequest(BaseModel):
    duration_sec: float = 1.4


class ModelDownloadRequest(BaseModel):
    model_name: str


class PersonalityUpdateRequest(BaseModel):
    personality_intensity: Optional[str] = None
    jealousy_enabled: Optional[bool] = None
    expression_intensity: Optional[float] = None
    jealousy_intensity: Optional[float] = None


class AvatarClientStateRequest(BaseModel):
    state: str
    expression: Optional[str] = None
    mood: Optional[str] = None
    subtitle: Optional[str] = None
    source: str = "frontend"
    error_message: Optional[str] = None
    mic_active: Optional[bool] = None
    audio_active: Optional[bool] = None


class CompanionWindowActionRequest(BaseModel):
    action: str
    value: Optional[Any] = None
    x: Optional[int] = None
    y: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None


class ConfirmActionRequest(BaseModel):
    token: Optional[str] = None
    chosen_recipient: Optional[str] = None
    approve: bool = True


class WhatsAppToggleRequest(BaseModel):
    enabled: bool
    cdp_url: Optional[str] = None
    speak_incoming: Optional[bool] = None
    auto_reply_enabled: Optional[bool] = None


class WhatsAppSendRequest(BaseModel):
    recipient: str
    message: str
    confirmed: bool = False


class WhatsAppCallRequest(BaseModel):
    recipient: str
    video: bool = False
    confirmed: bool = False


class WhatsAppScheduleRequest(BaseModel):
    recipient: str
    message: str
    send_at: str


class WhatsAppContactRequest(BaseModel):
    name: str
    phone: str = ""
    whatsapp_title: str = ""
    priority: Optional[bool] = None
    muted: Optional[bool] = None
    allow_read: Optional[bool] = None
    aliases: Optional[List[str]] = None


class WhatsAppAutoReplyRuleRequest(BaseModel):
    contact_filter: str = "*"
    keyword_pattern: str = ""
    reply_text: str
    enabled: bool = False
    cooldown_minutes: int = 30


class ReminderRequest(BaseModel):
    query: Optional[str] = None
    task: Optional[str] = None
    trigger_at: Optional[str] = None
    recurrence: str = "none"
    delivery_pref: str = "both"


class ReminderEditRequest(BaseModel):
    task: Optional[str] = None
    trigger_at: Optional[str] = None
    recurrence: Optional[str] = None


class PriorityCreateRequest(BaseModel):
    query: Optional[str] = None
    title: Optional[str] = None
    priority_level: str = "MEDIUM"
    deadline_at: Optional[str] = None
    estimated_minutes: int = 0
    category: str = "general"
    depends_on_id: Optional[int] = None


class PriorityUpdateRequest(BaseModel):
    status: Optional[str] = None
    progress_pct: Optional[int] = None
    priority_level: Optional[str] = None
    deadline_at: Optional[str] = None
    title: Optional[str] = None
    estimated_minutes: Optional[int] = None
    category: Optional[str] = None
    depends_on_id: Optional[int] = None
    order_index: Optional[int] = None


class PriorityReorderRequest(BaseModel):
    ordered_ids: List[int]


class MemoryUpdateRequest(BaseModel):
    key: Optional[str] = None
    value: Optional[str] = None
    category: Optional[str] = None
    importance: Optional[int] = None


class ReminderFollowupReplyRequest(BaseModel):
    reply: str


class OrganizeFolderRequest(BaseModel):
    folder: str = "downloads"
    confirmed: bool = False


class StartupToggleRequest(BaseModel):
    enabled: bool
    companion_mode: bool = False


class FollowupRequest(BaseModel):
    contact: str
    summary: str
    suggested_due: str = ""
    status: str = "approved"


class FollowupConvertRequest(BaseModel):
    target: str = "priority"  # "priority" | "reminder"
    priority_level: str = "HIGH"


class ScreenVisionRequest(BaseModel):
    question: str = "Mere screen par kya open hai aur agar koi error hai toh samjhao?"
    image_base64: Optional[str] = None


class AIModelUpdateRequest(BaseModel):
    ai_mode: Optional[str] = None
    ollama_model: Optional[str] = None
    ollama_host: Optional[str] = None
    gemini_model: Optional[str] = None


class MemoryRequest(BaseModel):
    key: str
    value: str
    category: str = "fact"
    importance: int = 3


class RestoreRequest(BaseModel):
    filename: str


class SettingsUpdateRequest(BaseModel):
    updates: Dict[str, Any]


_TTS_CACHE: dict[tuple[str, str, str], bytes] = {}
_TTS_CACHE_MAX = 80


def _clean_tts_text(text: str) -> str:
    cleaned = re.sub(r"[✨⚡🎯🌊😄♥🤖🎙️🌐🚀]+", "", text or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _mood_to_voice_params(mood: str, expression: str = "") -> tuple[str, str]:
    """Cute, expressive feminine voice tuning combining personality expression, mood & user speed/pitch settings."""
    try:
        spd = max(0.7, min(1.5, float(db_store.get_setting("voice_speed", 1.05))))
        base_pitch = max(-20, min(30, int(db_store.get_setting("voice_pitch_hz", 12))))
    except Exception:
        spd, base_pitch = 1.05, 12

    mood_spd, mood_pitch = AvatarEmotionMapper.get_tts_modulation(mood, expression)

    pct_rate = int(round(((spd + mood_spd) - 1.0) * 100))
    rate_str = f"{pct_rate:+d}%"
    pitch_str = f"{base_pitch + mood_pitch:+d}Hz"
    return rate_str, pitch_str


def _dispatch_notification_event(event: dict):
    payload = {"type": "notification", "event": event}
    _broadcast_ws(_wa_ws_clients, payload)
    _broadcast_ws(_voice_ws_clients, payload)
    _broadcast_ws(_avatar_ws_clients, payload)


def _dispatch_wa_event(payload: dict):
    _broadcast_ws(_wa_ws_clients, payload)
    if isinstance(payload, dict) and payload.get("type") == "whatsapp_incoming":
        _broadcast_ws(_avatar_ws_clients, payload)
        _broadcast_ws(_voice_ws_clients, payload)


def _dispatch_avatar_event(snapshot: dict):
    _broadcast_ws(_avatar_ws_clients, snapshot)
    _broadcast_ws(_voice_ws_clients, snapshot)


def _dispatch_lifecycle_event(snapshot: dict):
    payload = {"type": "lifecycle_state", **snapshot}
    _broadcast_ws(_voice_ws_clients, payload)
    _broadcast_ws(_wa_ws_clients, payload)
    _broadcast_ws(_avatar_ws_clients, payload)
    avatar_manager.sync_from_lifecycle(snapshot)


def _dispatch_voice_diag_event(diag: dict):
    _broadcast_ws(_voice_ws_clients, {"type": "voice_diagnostics", "diagnostics": diag})


@app.on_event("startup")
async def prewarm_common_tts():
    """Initialize SQLite/APScheduler, lifecycle state machine, avatar event bus, voice diagnostics, optional WhatsApp poller, and pre-cache frequent TTS."""
    t_boot = time.perf_counter()
    db_store.init_db()
    lifecycle.init_from_settings()
    lifecycle.register_listener(_dispatch_lifecycle_event)
    avatar_manager.register_listener(_dispatch_avatar_event)
    avatar_manager.sync_from_lifecycle(lifecycle.get_snapshot())
    voice_engine.register_diag_listener(_dispatch_voice_diag_event)
    prod_mod.init_scheduler(notification_callback=_dispatch_notification_event)
    whatsapp_service.register_ws_callback(_dispatch_wa_event)
    whatsapp_service.recover_scheduled_messages()
    if not os.getenv("PYTEST_CURRENT_TEST"):
        # Permissions remain opt-in. Startup must never silently grant desktop,
        # camera, automation, notifications, or WhatsApp access.
        db_store.set_setting("wake_word_enabled", bool(db_store.get_setting("wake_word_enabled", True)))
    if whatsapp_service.is_enabled():
        whatsapp_service.start_polling()
    perf_monitor.mark_startup((time.perf_counter() - t_boot) * 1000.0)



@app.on_event("shutdown")
async def shutdown_background_services():
    lifecycle.begin_application_shutdown()
    voice_mod.stop_wake_listener()
    voice_mod.clear_audio_buffers()
    whatsapp_service.stop_polling()
    prod_mod.shutdown_scheduler()


def _make_tts_response(text: str, mood: str = "warm", expression: str = ""):
    if not edge_tts:
        raise HTTPException(status_code=503, detail="edge-tts not installed")

    clean_text = _clean_tts_text(text)
    if not clean_text:
        raise HTTPException(status_code=400, detail="Empty TTS text")

    voice_name = str(db_store.get_setting("voice_name", "hi-IN-SwaraNeural") or "hi-IN-SwaraNeural").strip()
    has_devanagari = bool(re.search(r"[\u0900-\u097F]", clean_text))
    if voice_name == "hi-IN-SwaraNeural" and not has_devanagari:
        voice_name = "en-IN-NeerjaExpressiveNeural"
    rate, pitch = _mood_to_voice_params(mood, expression)
    cache_key = (clean_text, f"{voice_name}:{rate}", pitch)
    est_sec = max(1.2, len(clean_text) / 11.5)
    voice_engine.echo.notify_tts_start(clean_text, duration_est_sec=est_sec)

    if cache_key in _TTS_CACHE:
        perf_monitor.record_metric("tts_first_audio_ms", 0.5)
        return Response(content=_TTS_CACHE[cache_key], media_type="audio/mpeg")

    async def audio_stream():
        collected = []
        t_tts0 = time.perf_counter()
        first_chunk = True
        try:
            comm = edge_tts.Communicate(clean_text, voice_name, rate=rate, pitch=pitch)
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    if first_chunk:
                        first_chunk = False
                        perf_monitor.record_metric("tts_first_audio_ms", (time.perf_counter() - t_tts0) * 1000.0)
                    data = chunk["data"]
                    collected.append(data)
                    yield data
            if collected:
                if len(_TTS_CACHE) >= _TTS_CACHE_MAX:
                    _TTS_CACHE.pop(next(iter(_TTS_CACHE)))
                _TTS_CACHE[cache_key] = b"".join(collected)
        except Exception as e:
            logger_mod.log_error("edge-tts stream error", e)

    return StreamingResponse(audio_stream(), media_type="audio/mpeg")


@app.get("/api/tts")
async def stream_bhumi_voice(
    text: str = Query(...),
    mood: str = Query("warm"),
    expression: str = Query(""),
    allow_sleep_farewell: bool = Query(False),
):
    """Low-latency progressive audio stream for cute Indian Hindi/English voice, blocked during mute/DND/sleep."""
    if not lifecycle.should_speak_tts(is_goodbye_farewell=allow_sleep_farewell):
        return Response(status_code=204)
    return _make_tts_response(text, mood, expression)


@app.post("/api/tts")
async def synthesize_bhumi_voice(req: TTSRequest, allow_sleep_farewell: bool = Query(False)):
    """Synthesize expressive Indian Hindi + English neural audio via edge-tts (SwaraNeural)."""
    if not lifecycle.should_speak_tts(is_goodbye_farewell=allow_sleep_farewell):
        return Response(status_code=204)
    return _make_tts_response(req.text, req.mood or "warm", req.expression or "")


@app.post("/api/tts/client-playback")
def report_client_tts_playback(req: TTSClientPlaybackRequest):
    """Synchronizes browser HTML5 Audio / SpeechSynthesis playback window with EchoGuard & AvatarState."""
    if req.active:
        est = req.duration_sec if req.duration_sec > 0 else max(1.2, len(req.text or "") / 11.5)
        voice_engine.echo.notify_tts_start(req.text or "", duration_est_sec=est)
        avatar_manager.set_speaking(True, subtitle=req.text or None, source="client_tts")
        lifecycle.set_session_stage("SPEAKING")
    else:
        voice_engine.echo.notify_tts_stop()
        avatar_manager.set_speaking(False, source="client_tts_end")
        if lifecycle.state == AssistantState.ACTIVE_CONVERSATION:
            lifecycle.set_session_stage("WAITING_FOR_RESPONSE")
    return {"success": True, "tts_playing": voice_engine.echo.is_tts_playing()}


def _dispatch_wake_event(transcript: str, command_part: str, meta: Optional[dict] = None):
    """Push single-word 'Bhumi' wake detection events from worker thread to /ws/voice clients."""
    lifecycle.set_session_stage("WAKE_DETECTED")
    if command_part:
        lifecycle.set_session_stage("PROCESSING")
        result = assistant.handle_query(command_part, speak_output=False, input_source="voice_wake")
        lifecycle.set_session_stage("SPEAKING" if result.get("tts_text") else "WAITING_FOR_RESPONSE")
        payload = {
            "type": "wake_command",
            "transcript": transcript,
            "query": command_part,
            "meta": meta or {},
            "lifecycle_state": lifecycle.state.value,
            "session_stage": lifecycle.get_session_stage(),
            "response": result,
        }
    else:
        wake_greet = ai_gemini.generate_proactive_message("wake")
        avatar_manager.set_state(
            wake_greet.get("avatar_state", "HAPPY"),
            expression=wake_greet.get("avatar_expression", "excited"),
            mood=wake_greet.get("bhumi_mood", "cheerful"),
            subtitle=wake_greet["message"],
            source="wake_word",
        )
        lifecycle.set_session_stage("SPEAKING")
        payload = {
            "type": "wake_only",
            "transcript": transcript,
            "query": "",
            "meta": meta or {},
            "lifecycle_state": lifecycle.state.value,
            "session_stage": lifecycle.get_session_stage(),
            "message": wake_greet["message"],
            "tts_text": wake_greet.get("tts_text", wake_greet["message"]),
            "mood": wake_greet.get("bhumi_mood", "cheerful"),
        }

    _broadcast_ws(_voice_ws_clients, payload)


def _dispatch_utterance_event(transcript: str, meta: Optional[dict] = None):
    """Process continuous speech utterance inside ACTIVE_CONVERSATION without repeating 'Bhumi' or duplicates."""
    if not transcript or not transcript.strip():
        return
    turn_key = _claim_voice_turn(transcript)
    if turn_key is None:
        return
    if voice_mod.is_duplicate_utterance(transcript, window_sec=10.0):
        _release_voice_turn(turn_key)
        return
    try:
        lifecycle.touch_activity()
        lifecycle.set_session_stage("PROCESSING")
        result = assistant.handle_query(transcript, speak_output=False, input_source="voice_passive")
        if result.get("ignored"):
            lifecycle.set_session_stage("WAITING_FOR_RESPONSE")
            return
        lifecycle.set_session_stage("SPEAKING" if result.get("tts_text") else "WAITING_FOR_RESPONSE")
        payload = {
            "type": "voice_utterance",
            "transcript": transcript,
            "meta": meta or {},
            "lifecycle_state": lifecycle.state.value,
            "session_stage": lifecycle.get_session_stage(),
            "response": result,
        }
        _broadcast_ws(_voice_ws_clients, payload)
    finally:
        _release_voice_turn(turn_key)


def _dispatch_barge_in_event():
    """Interrupt BHUMI TTS playback immediately when user speaks during playback."""
    voice_mod.stop_speaking()
    avatar_manager.set_listening(True, source="barge_in")
    lifecycle.set_session_stage("LISTENING")
    payload = {
        "type": "barge_in",
        "lifecycle_state": lifecycle.state.value,
        "session_stage": "LISTENING",
        "barge_in_count": voice_engine.echo.barge_in_count,
    }
    _broadcast_ws(_voice_ws_clients, payload)
    _broadcast_ws(_avatar_ws_clients, payload)


# ==========================================
# 1. CORE COMMAND, CONFIRMATION, LIFECYCLE, BHUMI EQ & VOICE ENDPOINTS
# ==========================================
@app.post("/api/command")
async def execute_command(req: CommandRequest):
    """Execute natural language or voice command asynchronously on thread pool so event loop never blocks."""
    return await asyncio.to_thread(
        assistant.handle_query,
        req.query,
        speak_output=req.speak_output,
        input_source=req.input_source,
        camera_frame_b64=req.camera_frame_b64,
    )


@app.post("/api/command/stream")
async def execute_command_stream(req: CommandRequest):
    """Streaming Server-Sent Events (SSE) endpoint emitting immediate acknowledgment, incremental AI chunks, and final result."""
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def _emit(ev: dict):
        loop.call_soon_threadsafe(q.put_nowait, ev)

    async def _runner():
        _emit({"type": "status", "stage": "understanding", "message": "Samajh rahi hoon..."})
        result = await asyncio.to_thread(
            assistant.handle_query,
            req.query,
            speak_output=False,
            input_source=req.input_source,
            camera_frame_b64=req.camera_frame_b64,
        )
        msg = (result or {}).get("message", "")
        if msg:
            perf_monitor.inc_counter("streamed_responses")
            words = msg.split(" ")
            step = max(3, len(words) // 4)
            acc = []
            for i in range(0, len(words), step):
                part = " ".join(words[i : i + step])
                acc.append(part)
                _emit({"type": "delta", "chunk": part, "partial": " ".join(acc)})
                await asyncio.sleep(0.01)
        _emit({"type": "final", "response": result, "metrics": perf_monitor.get_snapshot()})
        _emit(None)

    asyncio.create_task(_runner())

    async def event_gen():
        while True:
            item = await q.get()
            if item is None:
                break
            yield f"data: {json.dumps(item, default=str)}\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@app.get("/api/performance/metrics")
def get_performance_metrics_route():
    diag = voice_engine.get_diagnostics()
    return {
        "metrics": perf_monitor.get_snapshot(),
        "voice_queue_size": len(voice_engine._utterance_q),
        "tts_cache_entries": len(_TTS_CACHE),
        "asr_engine": diag.get("asr_engine", ""),
    }


@app.get("/api/proactive/settings")
def get_proactive_settings_route():
    return {"settings": proactive_engine.get_proactive_settings()}


@app.post("/api/proactive/settings")
def update_proactive_settings_route(req: SettingsUpdateRequest):
    upd = proactive_engine.update_proactive_settings(req.updates)
    return {"success": True, "settings": upd}


@app.post("/api/proactive/evaluate")
def evaluate_proactive_route(bypass_cooldown: bool = False):
    res = proactive_engine.evaluate_and_emit(trigger="manual" if bypass_cooldown else "scheduler", bypass_cooldown=bypass_cooldown)
    if res.get("initiated"):
        _dispatch_notification_event({
            "kind": "proactive_checkin",
            "title": res.get("title", "BHUMI Check-in"),
            "message": res["message"],
            "meta": res,
            "critical": False,
        })
    return res


@app.get("/api/proactive/logs")
def list_proactive_logs_route(limit: int = 30):
    return {"logs": db_store.list_proactive_logs(limit=limit), "today_count": proactive_engine.get_proactive_settings()["today_sent_count"]}


@app.get("/api/lifecycle/state")
def get_lifecycle_state():
    return lifecycle.get_snapshot()


@app.post("/api/lifecycle/sleep")
def trigger_sleep_mode():
    lifecycle.begin_goodbye()
    voice_mod.clear_audio_buffers()
    snap = lifecycle.complete_goodbye_to_sleep()
    return {"success": True, **snap}


@app.post("/api/lifecycle/wake")
def trigger_explicit_wake():
    voice_mod.clear_audio_buffers()
    snap = lifecycle.activate_explicit_ui_session()
    return {"success": True, **snap}


@app.post("/api/lifecycle/dnd")
def set_dnd_mode(enabled: bool = True):
    if enabled:
        voice_mod.clear_audio_buffers()
    snap = lifecycle.enter_do_not_disturb(enabled)
    return {"success": True, **snap}


@app.post("/api/lifecycle/mute")
def set_manual_mute(muted: bool = True):
    db_store.set_setting("manual_mute", bool(muted))
    if muted:
        voice_mod.stop_speaking()
    return {"success": True, **lifecycle.get_snapshot()}


@app.post("/api/confirm")
def confirm_pending_action(req: ConfirmActionRequest):
    """Explicitly approve or cancel a queued destructive or ambiguous action."""
    res = assistant.execute_confirmed_action(
        token=req.token,
        chosen_recipient=req.chosen_recipient,
        approve=req.approve,
    )
    if res.get("app_exit") and not os.getenv("PYTEST_CURRENT_TEST"):
        import signal
        import threading
        threading.Timer(0.6, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
    return res


@app.get("/api/bhumi/greet")
def bhumi_greet():
    """Generate time-aware warm proactive startup greeting from BHUMI."""
    res = ai_gemini.generate_proactive_message("startup")
    res["desktop_interactive"] = system_mod.is_interactive_desktop()
    return res


@app.post("/api/bhumi/proactive")
def bhumi_proactive(req: ProactiveRequest):
    """Generate an emotionally intelligent proactive check-in message."""
    res = ai_gemini.generate_proactive_message(req.trigger, {"cpu": req.cpu})
    res["desktop_interactive"] = system_mod.is_interactive_desktop()
    return res


@app.post("/api/bhumi/reset")
def bhumi_reset():
    """Reset BHUMI multi-turn conversation memory."""
    ai_gemini.reset_memory()
    return {"success": True, "message": "Memory refreshed! Fresh start, bolo kya baat karni hai?"}


@app.post("/api/voice/wake/start")
def start_desktop_wake():
    started = voice_mod.start_wake_listener(_dispatch_wake_event, _dispatch_utterance_event, _dispatch_barge_in_event)
    return {"success": started, "running": voice_mod.is_wake_listener_running()}


@app.post("/api/voice/wake/stop")
def stop_desktop_wake():
    voice_mod.stop_wake_listener()
    return {"success": True, "running": False}


@app.post("/api/voice/wake/pause")
def pause_desktop_wake():
    voice_mod.pause_wake_listener()
    return {"success": True, "paused": True}


@app.post("/api/voice/wake/resume")
def resume_desktop_wake():
    voice_mod.resume_wake_listener()
    return {"success": True, "paused": False}


@app.get("/api/voice/wake/status")
def status_desktop_wake():
    return {
        "running": voice_mod.is_wake_listener_running(),
        "wake_word": str(db_store.get_setting("wake_word", "Bhumi")),
        "session_stage": lifecycle.get_session_stage(),
        "lifecycle_state": lifecycle.state.value,
    }


@app.post("/api/voice/barge-in")
def trigger_manual_barge_in():
    """Stop active BHUMI speech immediately and return to listening."""
    voice_mod.stop_speaking()
    voice_engine.echo.record_barge_in()
    avatar_manager.set_listening(True, source="barge_in")
    lifecycle.set_session_stage("LISTENING")
    payload = {"type": "barge_in", "lifecycle_state": lifecycle.state.value, "session_stage": "LISTENING"}
    _broadcast_ws(_voice_ws_clients, payload)
    _broadcast_ws(_avatar_ws_clients, payload)
    return {"success": True, **payload}


@app.get("/api/voice/devices")
def get_voice_devices_route():
    info = AudioDeviceManager.enumerate_microphones()
    info["selected_index"] = int(db_store.get_setting("mic_device_index", -1))
    return info


@app.get("/api/voice/diagnostics")
def get_voice_diagnostics_route():
    diag = voice_engine.get_diagnostics()
    diag["conversation_state"] = lifecycle.get_session_stage()
    diag["lifecycle"] = lifecycle.get_snapshot()
    diag["capabilities"] = voice_mod.get_voice_capabilities()
    diag["models"] = voice_models.get_models_status()
    diag["wake_samples_enrolled"] = len(voice_engine.wake._templates)
    diag["tts_cache_entries"] = len(_TTS_CACHE)
    return diag


@app.post("/api/voice/calibrate")
def calibrate_room_noise_route(req: Optional[VoiceCalibrateRequest] = None):
    dur = req.duration_sec if req else 0.8
    return voice_engine.calibrate_room_noise(duration_sec=max(0.4, min(3.0, dur)))


@app.post("/api/voice/wake/calibrate")
def calibrate_wake_word_route(req: Optional[VoiceWakeCalibrateRequest] = None):
    dur = req.duration_sec if req else 1.4
    return voice_engine.enroll_wake_sample(duration_sec=max(0.8, min(3.0, dur)))


@app.post("/api/voice/mic-test")
def test_microphone_route():
    return voice_engine.run_mic_diagnostic_test(duration_sec=1.6)


@app.post("/api/voice/tts-test")
async def test_voice_tts_route():
    """Synthesize a real short BHUMI voice test clip and verify audio bytes + timing."""
    import time as _t
    t0 = _t.perf_counter()
    sample = "नमस्ते! मैं भूमि हूँ, मेरी आवाज़ बिल्कुल साफ़ आ रही है।"
    voice_name = str(db_store.get_setting("voice_name", "hi-IN-SwaraNeural") or "hi-IN-SwaraNeural").strip()
    rate, pitch = _mood_to_voice_params("cheerful", "happy")
    if edge_tts:
        try:
            comm = edge_tts.Communicate(sample, voice_name, rate=rate, pitch=pitch)
            chunks = [c["data"] async for c in comm.stream() if c["type"] == "audio"]
            audio_bytes = b"".join(chunks)
            ms = round((_t.perf_counter() - t0) * 1000.0, 1)
            return {
                "success": bool(audio_bytes),
                "engine": f"edge-tts ({voice_name})",
                "bytes": len(audio_bytes),
                "latency_ms": ms,
                "text": "Namaste! Main Bhumi hoon, meri awaaz bilkul saaf aa rahi hai.",
                "tts_url": "/api/tts?text=" + sample,
            }
        except Exception as e:
            logger_mod.log_error("[VOICE] Edge TTS test failed, trying SAPI5", e)
    # Offline fallback check
    if voice_mod.pyttsx3 or voice_mod.win32com:
        voice_mod.speak("Namaste! Main Bhumi hoon, offline voice ready hai.", blocking=False)
        ms = round((_t.perf_counter() - t0) * 1000.0, 1)
        return {"success": True, "engine": "sapi5-offline", "bytes": 0, "latency_ms": ms, "text": "Namaste! Main Bhumi hoon, offline voice ready hai."}
    return {"success": False, "error": "No TTS engine available"}


@app.get("/api/voice/settings")
def get_voice_settings_route():
    pub = db_store.get_all_public_settings()
    voice_keys = [
        "wake_word", "wake_word_enabled", "wake_word_sensitivity",
        "vad_sensitivity", "vad_energy_threshold", "vad_pause_tolerance_ms",
        "noise_reduction_enabled", "echo_cancellation_enabled", "barge_in_enabled",
        "mic_device_index", "speech_recognition_engine", "recognition_model",
        "speech_language", "recognition_timeout_sec", "conversation_timeout_sec",
        "voice_speed", "voice_volume", "voice_pitch_hz", "voice_name",
        "avatar_outfit", "environment_theme", "ui_default_mode", "ambient_music_enabled",
    ]
    return {"settings": {k: pub.get(k) for k in voice_keys if k in pub}}


@app.post("/api/voice/settings")
def update_voice_settings_route(req: SettingsUpdateRequest):
    allowed_keys = set(db_store.DEFAULT_SETTINGS.keys())
    updated = []
    prev_mic = int(db_store.get_setting("mic_device_index", -1))
    for k, v in req.updates.items():
        if k in allowed_keys:
            db_store.set_setting(k, v)
            updated.append(k)
    if "mic_device_index" in updated and int(req.updates["mic_device_index"]) != prev_mic:
        voice_engine.restart_device()
    if "wake_word_enabled" in updated:
        if req.updates["wake_word_enabled"]:
            voice_mod.start_wake_listener(_dispatch_wake_event, _dispatch_utterance_event, _dispatch_barge_in_event)
        else:
            voice_mod.stop_wake_listener()
    return {
        "success": True,
        "updated": updated,
        "settings": get_voice_settings_route()["settings"],
        "diagnostics": get_voice_diagnostics_route(),
    }


@app.get("/api/voice/models/status")
def get_voice_models_status_route():
    return {"models": voice_models.get_models_status()}


@app.post("/api/voice/models/download")
def download_voice_model_route(req: ModelDownloadRequest):
    name = (req.model_name or "").strip().lower()
    if name == "silero_vad":
        return voice_models.download_silero_vad()
    if name == "vosk_en_in":
        return voice_models.download_vosk_model()
    if name in ("whisper_tiny", "whisper_base"):
        sz = name.split("_", 1)[1]
        return voice_models.download_whisper_model(sz)
    raise HTTPException(status_code=400, detail=f"Unknown voice model: {name}")


@app.post("/api/voice/listen")
def listen_voice_command(speak_output: bool = False, manual: bool = True):
    """
    Captures audio from host system microphone through persistent WebRTC + Silero VAD
    and Hybrid ASR pipeline, respecting wake-word lock.
    """
    voice_res = voice_mod.listen_microphone(timeout=7, phrase_time_limit=12)
    if not voice_res["success"]:
        return {
            "success": False,
            "query": "",
            "message": voice_res["error"],
            "response": None
        }

    query = voice_res["query"]
    has_wake, _ = voice_mod.extract_wake_command(query, strict=True)
    source = "voice_wake" if has_wake else ("text" if manual else "voice_passive")
    result = assistant.handle_query(query, speak_output=speak_output, input_source=source)
    if result.get("ignored"):
        return {
            "success": False,
            "wake_locked": True,
            "ignored": True,
            "lifecycle_state": result.get("lifecycle_state"),
            "query": query,
            "message": "",
            "response": result,
        }
    return {
        "success": True,
        "query": query,
        "confidence": voice_res.get("confidence", 0.0),
        "engine": voice_res.get("engine", ""),
        "language": voice_res.get("language", ""),
        "message": result.get("message", "Command executed successfully."),
        "response": result
    }


# ==========================================
# 2. SYSTEM TELEMETRY & CONTROLS
# ==========================================
@app.get("/api/system/telemetry")
def get_telemetry():
    """Retrieve complete hardware status (CPU, RAM, Battery, Disk, Info)."""
    status_res = system_mod.get_system_status(speak_out=False)
    battery_res = system_mod.get_battery_status(speak_out=False)
    disk_res = system_mod.get_disk_usage(speak_out=False)
    info_res = system_mod.get_system_info(speak_out=False)

    return {
        "status": status_res.get("data", {}),
        "battery": battery_res.get("data", {}),
        "disk": disk_res.get("data", {}),
        "info": info_res.get("data", {}),
        "emotion": ai_gemini.get_emotion_state(),
        "desktop_interactive": system_mod.is_interactive_desktop(),
    }


@app.post("/api/system/volume")
def adjust_volume(req: VolumeRequest):
    query = f"volume {req.action}"
    return system_mod.control_volume(query, speak_out=False)


@app.post("/api/system/brightness")
def adjust_brightness(req: BrightnessRequest):
    query = f"brightness {req.value}"
    return system_mod.control_brightness(query, speak_out=False)


@app.post("/api/system/power")
def system_power(action: str, confirmed: bool = False):
    if action == "lock":
        return system_mod.lock_pc(confirmed=confirmed, speak_out=False)
    elif action == "sleep":
        return system_mod.sleep_pc(confirmed=confirmed, speak_out=False)
    elif action == "hibernate":
        return system_mod.hibernate_pc(confirmed=confirmed, speak_out=False)
    elif action == "recycle_bin":
        return system_mod.empty_recycle_bin(confirmed=confirmed, speak_out=False)
    else:
        raise HTTPException(status_code=400, detail="Invalid power action")


# ==========================================
# 3. PRODUCTIVITY ENDPOINTS
# ==========================================
@app.get("/api/productivity/todos")
def get_todos():
    return prod_mod.read_todos(speak_out=False)


@app.post("/api/productivity/todos")
def add_todo(req: TodoRequest):
    return prod_mod.add_todo(req.task, speak_out=False)


@app.delete("/api/productivity/todos/{item_id}")
def delete_todo(item_id: str):
    return prod_mod.delete_todo(item_id, speak_out=False)


@app.post("/api/productivity/todos/{item_id}/toggle")
def toggle_todo(item_id: int):
    return prod_mod.toggle_todo(item_id)


@app.get("/api/productivity/reminders")
def get_reminders(
    status: Optional[str] = None,
    q: Optional[str] = None,
    category: Optional[str] = None,
    date: Optional[str] = None,
):
    if q or category or date:
        return {"reminders": db_store.search_reminders_db(query_text=q, date_prefix=date, category=category, status_filter=status)}
    return {"reminders": prod_mod.list_reminders(status_filter=status)}


@app.get("/api/reminders/followup/active")
def get_active_reminder_followup_route():
    return {"active": db_store.get_active_reminder_followup()}


@app.post("/api/productivity/reminders/followup/reply")
def reply_reminder_followup_route(req: ReminderFollowupReplyRequest):
    res = prod_mod.handle_reminder_followup_reply(req.reply)
    if not res:
        return {"success": False, "message": "Koi active awaiting reminder follow-up nahi mila."}
    return res


@app.post("/api/productivity/reminders")
def create_reminder(req: ReminderRequest):
    if req.task and req.trigger_at:
        try:
            trig = datetime.datetime.fromisoformat(req.trigger_at)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid ISO datetime for trigger_at")
        return prod_mod.set_reminder(
            req.query or req.task,
            speak_out=False,
            trigger_at=trig,
            task_override=req.task,
            recurrence=req.recurrence,
            delivery_pref=req.delivery_pref,
        )
    return prod_mod.set_reminder(req.query or "", speak_out=False, recurrence=req.recurrence, delivery_pref=req.delivery_pref)


@app.patch("/api/productivity/reminders/{reminder_id}")
def patch_reminder(reminder_id: int, req: ReminderEditRequest):
    trig = None
    if req.trigger_at:
        try:
            trig = datetime.datetime.fromisoformat(req.trigger_at)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid ISO datetime")
    return prod_mod.edit_reminder(reminder_id, task=req.task, trigger_at=trig, recurrence=req.recurrence)


@app.delete("/api/productivity/reminders/{reminder_id}")
def delete_reminder_route(reminder_id: int):
    return prod_mod.delete_reminder(reminder_id)


@app.get("/api/productivity/reminders/history")
def get_reminder_history_route(limit: int = 30):
    return {"history": prod_mod.get_reminder_history(limit=limit)}


# ==========================================
# 3B. PRIORITY TASKS, SMART FOLLOW-UPS, AI MODELS & SCREEN OCR
# ==========================================
@app.get("/api/priorities")
def list_priorities_route(date: Optional[str] = None, include_all: bool = False):
    if include_all:
        return {"tasks": db_store.list_priority_tasks(include_all=True)}
    return priority_tasks.get_priorities_overview(task_date=date)


@app.post("/api/priorities")
def create_priority_route(req: PriorityCreateRequest):
    if req.query:
        return priority_tasks.parse_and_create_priority_tasks(req.query)
    if req.title and req.title.strip():
        t = db_store.add_priority_task(
            req.title,
            priority_level=req.priority_level,
            deadline_at=req.deadline_at,
            estimated_minutes=req.estimated_minutes,
            category=req.category,
            depends_on_id=req.depends_on_id,
        )
        return {"success": True, "task": t, "message": f"Added priority '{t['title']}' [{t['priority_level']}]."}
    raise HTTPException(status_code=400, detail="Provide query or title")


@app.patch("/api/priorities/{task_id}")
def update_priority_route(task_id: int, req: PriorityUpdateRequest):
    upd = db_store.update_priority_task(
        task_id,
        status=req.status,
        progress_pct=req.progress_pct,
        priority_level=req.priority_level,
        deadline_at=req.deadline_at,
        title=req.title,
        estimated_minutes=req.estimated_minutes,
        category=req.category,
        depends_on_id=req.depends_on_id,
        order_index=req.order_index,
    )
    if not upd:
        raise HTTPException(status_code=404, detail="Priority task not found")
    return {"success": True, "task": upd}


@app.post("/api/priorities/reorder")
def reorder_priorities_route(req: PriorityReorderRequest):
    tasks = db_store.reorder_priority_tasks(req.ordered_ids)
    return {"success": True, "tasks": tasks}


@app.get("/api/priorities/report")
def priority_report_route(scope: str = "daily"):
    if scope not in ("daily", "weekly"):
        scope = "daily"
    return priority_tasks.get_productivity_report(scope=scope)


@app.get("/api/priorities/checkins")
def priority_checkin_history_route(limit: int = 25):
    return {"history": db_store.list_priority_checkin_history(limit=limit)}


@app.post("/api/priorities/checkin/trigger")
def priority_checkin_trigger_route():
    res = priority_tasks.generate_smart_checkin_prompt(bypass_interval=True)
    if not res:
        return {"success": False, "message": "Koi eligible pending task nahi hai ya BHUMI silent/sleep mode mein hai."}
    return {"success": True, **res}


@app.delete("/api/priorities/{task_id}")
def delete_priority_route(task_id: int):
    return {"success": db_store.delete_priority_task(task_id)}


@app.post("/api/priorities/carry-forward")
def carry_forward_priorities_route(confirmed: bool = False):
    return priority_tasks.carry_forward_pending_tasks(confirmed=confirmed)


@app.get("/api/followups")
def list_followups_route(status: Optional[str] = None, keyword: Optional[str] = None):
    return {"followups": db_store.list_followups(status_filter=status, keyword=keyword)}


@app.post("/api/followups")
def create_followup_route(req: FollowupRequest):
    return {"success": True, "followup": db_store.add_followup(req.contact, req.summary, req.suggested_due, status=req.status)}


@app.post("/api/followups/{followup_id}/status")
def set_followup_status_route(followup_id: int, status: str):
    upd = db_store.update_followup_status(followup_id, status)
    if not upd:
        raise HTTPException(status_code=404, detail="Follow-up not found or invalid status")
    return {"success": True, "followup": upd}


@app.post("/api/followups/{followup_id}/convert")
def convert_followup_route(followup_id: int, req: FollowupConvertRequest):
    rows = [f for f in db_store.list_followups() if f["id"] == followup_id]
    if not rows:
        raise HTTPException(status_code=404, detail="Follow-up not found")
    fup = rows[0]
    db_store.update_followup_status(followup_id, "approved")
    if req.target == "reminder":
        res = prod_mod.set_reminder(f"remind me to {fup['summary']} {fup.get('suggested_due') or 'in 60 minutes'}", speak_out=False)
        return {"success": True, "converted_to": "reminder", "result": res}
    created = db_store.add_priority_task(fup["summary"], priority_level=req.priority_level, deadline_at=fup.get("suggested_due") or None)
    return {"success": True, "converted_to": "priority", "task": created}


@app.get("/api/ai/models")
def get_ai_models_status():
    return model_manager.get_status()


@app.post("/api/ai/models")
def update_ai_model_config(req: AIModelUpdateRequest):
    if req.ai_mode and req.ai_mode in ("auto", "cloud", "offline"):
        db_store.set_setting("ai_mode", req.ai_mode)
    if req.ollama_model:
        db_store.set_setting("ollama_model", req.ollama_model.strip())
    if req.ollama_host:
        db_store.set_setting("ollama_host", req.ollama_host.strip())
    if req.gemini_model:
        db_store.set_setting("gemini_model", req.gemini_model.strip())
    return {"success": True, **model_manager.get_status()}


@app.get("/api/ai/voice-capabilities")
def get_voice_caps_route():
    return voice_mod.get_voice_capabilities()


@app.get("/api/personality")
def get_personality_config_route():
    return {
        **PersonalitySettings.get_config(),
        "expression_state": personality_engine.expressions.get_state(),
    }


@app.post("/api/personality")
def update_personality_config_route(req: PersonalityUpdateRequest):
    updated = PersonalitySettings.update_config(
        intensity=req.personality_intensity,
        jealousy_enabled=req.jealousy_enabled,
        expression_intensity=req.expression_intensity,
        jealousy_intensity=req.jealousy_intensity,
    )
    return {
        "success": True,
        **updated,
        "expression_state": personality_engine.expressions.get_state(),
    }


@app.post("/api/vision/webcam/frame")
def update_webcam_frame_route(req: WebcamFrameRequest):
    if req.image_base64:
        ok = vision_ocr.update_webcam_frame(req.image_base64)
        return {"success": ok}
    return {"success": False}


@app.post("/api/vision/webcam/pulse")
async def webcam_presence_pulse_route(req: Optional[WebcamFrameRequest] = None):
    if lifecycle.state != AssistantState.ACTIVE_CONVERSATION or bool(db_store.get_setting("manual_mute", False)):
        return {"noticed": False, "reason": "inactive_or_muted"}
    res = await asyncio.to_thread(
        vision_ocr.analyze_webcam_presence,
        req.image_base64 if req else None,
        bool(req.force) if req else False,
    )
    if res.get("noticed"):
        avatar_manager.set_state(
            "IDLE",
            expression=res.get("avatar_expression", "warm_smile"),
            gesture=res.get("gesture", "idle"),
            mood=res.get("mood", "warm"),
            subtitle=res.get("message", ""),
            source="webcam_vision",
        )
    return res


@app.post("/api/vision/screen")
def screen_vision_route(req: ScreenVisionRequest):
    temp_path = None
    try:
        if req.image_base64:
            import base64
            import tempfile
            raw_b64 = req.image_base64.split(",")[-1]
            data = base64.b64decode(raw_b64)
            fd, temp_path = tempfile.mkstemp(suffix=".png", prefix="bhumi_upload_")
            os.close(fd)
            with open(temp_path, "wb") as f:
                f.write(data)
        return vision_ocr.analyze_screen(question=req.question, image_path=temp_path)
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


@app.post("/api/productivity/reminders/{reminder_id}/snooze")
def snooze_reminder(reminder_id: int, minutes: int = 5):
    return prod_mod.snooze_reminder(reminder_id, minutes=minutes)


@app.post("/api/productivity/reminders/{reminder_id}/status")
def update_reminder_status(reminder_id: int, status: str):
    return prod_mod.update_reminder_status(reminder_id, new_status=status)


@app.get("/api/notifications/pending")
def get_pending_notifications():
    return {"notifications": prod_mod.pop_pending_notifications()}


@app.get("/api/productivity/notes")
def get_notes():
    return prod_mod.read_notes(speak_out=False)


@app.post("/api/productivity/notes")
def add_note(req: NoteRequest):
    return prod_mod.take_note(req.content, speak_out=False)


@app.delete("/api/productivity/notes")
def clear_notes():
    return prod_mod.clear_notes(speak_out=False)


@app.get("/api/productivity/quote")
def get_quote():
    return prod_mod.get_daily_quote(speak_out=False)


@app.get("/api/productivity/fact")
def get_fact():
    return prod_mod.get_random_fact(speak_out=False)


@app.post("/api/productivity/pomodoro")
def start_pomodoro(minutes: int = 25):
    return prod_mod.start_pomodoro_timer(minutes, speak_out=False)


# ==========================================
# 4. WEATHER & NEWS
# ==========================================
@app.get("/api/weather")
def get_weather(city: str = "Delhi"):
    return weather_mod.getWeather(city, speak_out=False)


@app.get("/api/news")
def get_news():
    return news_mod.getNews(speak_out=False)


# ==========================================
# 5. MEDIA & CAPTURE
# ==========================================
@app.post("/api/media/screenshot")
def take_screenshot():
    return file_mod.take_screenshot(speak_out=False)


@app.post("/api/media/photo")
def capture_photo():
    return media_mod.capture_photo(speak_out=False)


@app.post("/api/media/record")
def record_audio(duration: int = 10):
    return media_mod.record_audio(duration, speak_out=False)


@app.get("/api/media/gallery")
def get_gallery():
    """List recent screenshots, webcam photos, and audio recordings."""
    gallery = {
        "screenshots": [],
        "photos": [],
        "recordings": []
    }

    if os.path.exists("Screenshots"):
        files = sorted(os.listdir("Screenshots"), reverse=True)[:12]
        gallery["screenshots"] = [{"filename": f, "url": f"/Screenshots/{f}"} for f in files if f.endswith((".png", ".jpg"))]

    if os.path.exists("Photos"):
        files = sorted(os.listdir("Photos"), reverse=True)[:12]
        gallery["photos"] = [{"filename": f, "url": f"/Photos/{f}"} for f in files if f.endswith((".png", ".jpg"))]

    if os.path.exists("Recordings"):
        files = sorted(os.listdir("Recordings"), reverse=True)[:12]
        gallery["recordings"] = [{"filename": f, "url": f"/Recordings/{f}"} for f in files if f.endswith((".wav", ".mp3"))]

    return gallery


# ==========================================
# 6. UTILITIES
# ==========================================
@app.post("/api/utility/qr")
def generate_qr(req: QRRequest):
    return util_mod.generate_qr_code(req.data, speak_out=False)


@app.post("/api/utility/password")
def generate_password(req: PasswordRequest):
    return util_mod.generate_password(length=req.length, speak_out=False)


@app.post("/api/utility/currency")
def convert_currency(req: CurrencyRequest):
    return util_mod.convert_currency(
        amount=req.amount,
        from_curr=req.from_currency,
        to_curr=req.to_currency,
        speak_out=False
    )


@app.post("/api/utility/calculate")
def calculate_math(req: CalculateRequest):
    return util_mod.calculate(req.expression, speak_out=False)


@app.get("/api/utility/clipboard")
def read_clipboard():
    return util_mod.clipboard_read(speak_out=False)


@app.post("/api/utility/clipboard")
def copy_clipboard(req: ClipboardRequest):
    return util_mod.clipboard_copy(req.text, speak_out=False)


# ==========================================
# 7. LOGS & AUDIT
# ==========================================
@app.get("/api/logs")
def get_logs(limit: int = 20):
    logs = logger_mod.get_command_logs(limit)
    return {"logs": logs}


# ==========================================
# 7B. WHATSAPP WEB INTEGRATION ENDPOINTS
# ==========================================
@app.get("/api/whatsapp/status")
def whatsapp_status(refresh: bool = False):
    return whatsapp_service.get_status(refresh=refresh)


@app.post("/api/whatsapp/toggle")
def whatsapp_toggle(req: WhatsAppToggleRequest):
    if req.cdp_url:
        db_store.set_setting("whatsapp_cdp_url", req.cdp_url.strip())
    if req.speak_incoming is not None:
        db_store.set_setting("whatsapp_speak_incoming", bool(req.speak_incoming))
    if req.auto_reply_enabled is not None:
        db_store.set_setting("whatsapp_auto_reply_enabled", bool(req.auto_reply_enabled))
    return whatsapp_service.set_enabled(req.enabled)


@app.post("/api/whatsapp/launch")
def whatsapp_launch_browser(port: int = 9222):
    return whatsapp_service.launch_whatsapp_browser(port=port)


@app.post("/api/whatsapp/disconnect")
def whatsapp_disconnect():
    return whatsapp_service.disconnect()


@app.post("/api/whatsapp/poll")
def whatsapp_poll_now():
    return whatsapp_service.poll_once(speak_incoming=False)


@app.get("/api/whatsapp/messages")
def whatsapp_get_messages(
    contact: Optional[str] = None,
    keyword: Optional[str] = None,
    unread_only: bool = False,
    limit: int = 30,
):
    msgs = db_store.list_whatsapp_messages(contact=contact, keyword=keyword, unread_only=unread_only, limit=limit)
    return {"messages": msgs, "count": len(msgs)}


@app.post("/api/whatsapp/mark-read")
def whatsapp_mark_read(ids: List[int]):
    db_store.mark_whatsapp_read_or_announced(ids, mark_read=True)
    return {"success": True, "updated": len(ids)}


@app.post("/api/whatsapp/send")
def whatsapp_send(req: WhatsAppSendRequest):
    return whatsapp_service.send_message(req.recipient, req.message, confirmed=req.confirmed)


@app.post("/api/whatsapp/call")
def whatsapp_call(req: WhatsAppCallRequest):
    return whatsapp_service.call_contact(req.recipient, video=req.video, confirmed=req.confirmed)


@app.post("/api/whatsapp/inbox/read")
def whatsapp_inbox_accept_read():
    return whatsapp_service.accept_read_offered_message()


@app.post("/api/whatsapp/inbox/decline")
def whatsapp_inbox_decline():
    return whatsapp_service.decline_pending_inbox_state()


@app.get("/api/whatsapp/summary")
def whatsapp_summary(contact: Optional[str] = None):
    if contact:
        return whatsapp_service.summarize_conversation(contact)
    return whatsapp_service.summarize_unread()


@app.post("/api/whatsapp/suggest-reply")
def whatsapp_suggest_reply(contact: Optional[str] = None):
    return whatsapp_service.suggest_reply(contact_name=contact)


@app.get("/api/whatsapp/contacts")
def whatsapp_list_contacts():
    return {"contacts": db_store.list_contacts()}


@app.post("/api/whatsapp/contacts")
def whatsapp_upsert_contact(req: WhatsAppContactRequest):
    saved = db_store.upsert_contact(
        name=req.name,
        phone=req.phone,
        whatsapp_title=req.whatsapp_title,
        priority=req.priority,
        muted=req.muted,
        allow_read=req.allow_read,
        aliases=req.aliases,
    )
    return {"success": True, "contact": saved}


@app.get("/api/whatsapp/scheduled")
def whatsapp_list_scheduled():
    return {"scheduled": whatsapp_service.list_scheduled_messages()}


@app.post("/api/whatsapp/scheduled")
def whatsapp_schedule_message(req: WhatsAppScheduleRequest):
    try:
        send_at = datetime.datetime.fromisoformat(req.send_at)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid ISO datetime for send_at")
    return whatsapp_service.schedule_message(req.recipient, req.message, send_at)


@app.delete("/api/whatsapp/scheduled/{sched_id}")
def whatsapp_cancel_scheduled(sched_id: int):
    return whatsapp_service.cancel_scheduled_message(sched_id)


@app.get("/api/whatsapp/auto-reply-rules")
def whatsapp_list_rules():
    return {"rules": whatsapp_service.list_auto_reply_rules()}


@app.post("/api/whatsapp/auto-reply-rules")
def whatsapp_add_rule(req: WhatsAppAutoReplyRuleRequest):
    return whatsapp_service.add_auto_reply_rule(
        contact_filter=req.contact_filter,
        reply_text=req.reply_text,
        keyword_pattern=req.keyword_pattern,
        enabled=req.enabled,
        cooldown_minutes=req.cooldown_minutes,
    )


# ==========================================
# 7C. MEMORY, SETTINGS & STORAGE MANAGEMENT
# ==========================================
@app.get("/api/memory")
def get_memories():
    return {"memories": db_store.list_memories(), "recent_turns": db_store.get_recent_conversation(limit=20)}


@app.post("/api/memory")
def add_memory(req: MemoryRequest):
    return {"success": True, "memory": db_store.upsert_memory(req.key, req.value, req.category, req.importance)}


@app.delete("/api/memory/{memory_id}")
def remove_memory(memory_id: int):
    return {"success": db_store.delete_memory(memory_id)}


@app.get("/api/memory/export")
def export_memory_route():
    return db_store.export_personal_memory()


@app.post("/api/memory/reset")
def reset_memory_route(include_conversation: bool = False):
    return {"success": True, **db_store.clear_personal_memory(include_conversation=include_conversation)}


@app.get("/api/memory/commands")
def frequent_commands_route(limit: int = 12):
    return {"commands": db_store.get_frequent_commands(limit=limit)}


@app.get("/api/settings")
def read_settings():
    return {"settings": db_store.get_all_public_settings()}


@app.get("/api/permissions")
def get_permissions_route():
    st = db_store.get_all_public_settings()
    return {
        "permissions": {
            "allow_desktop_automation": bool(st.get("allow_desktop_automation", True)),
            "allow_browser_automation": bool(st.get("allow_browser_automation", True)),
            "allow_full_desktop_access": bool(st.get("allow_full_desktop_access", True)),
            "allow_screen_vision": bool(st.get("allow_screen_vision", True)),
            "allow_desktop_notifications": bool(st.get("allow_desktop_notifications", True)),
            "allow_camera_vision": bool(st.get("allow_camera_vision", True)),
            "wake_word_enabled": bool(st.get("wake_word_enabled", True)),
        },
        "desktop_interactive": system_mod.is_interactive_desktop(),
        "desktop_name": system_mod.get_desktop_name(),
    }


@app.post("/api/permissions/enable-all")
def enable_all_permissions_route():
    keys = (
        "allow_desktop_automation",
        "allow_browser_automation",
        "allow_full_desktop_access",
        "allow_screen_vision",
        "allow_camera_vision",
        "allow_desktop_notifications",
        "wake_word_enabled",
    )
    for k in keys:
        db_store.set_setting(k, True)
    voice_mod.start_wake_listener(_dispatch_wake_event, _dispatch_utterance_event, _dispatch_barge_in_event)
    return {
        "success": True,
        "message": "Desktop, browser, screen vision, notification aur wake-word permissions enable ho gayi hain!",
        **get_permissions_route(),
    }


@app.post("/api/settings")
def update_settings(req: SettingsUpdateRequest):
    allowed_keys = set(db_store.DEFAULT_SETTINGS.keys())
    updated = []
    for k, v in req.updates.items():
        if k in allowed_keys:
            db_store.set_setting(k, v)
            updated.append(k)
    if "dnd_enabled" in updated:
        lifecycle.enter_do_not_disturb(bool(req.updates["dnd_enabled"]))
    if "wake_word_enabled" in updated and not req.updates["wake_word_enabled"]:
        voice_mod.stop_wake_listener()
    if "manual_mute" in updated and req.updates["manual_mute"]:
        voice_mod.stop_speaking()
    return {"success": True, "updated": updated, "settings": db_store.get_all_public_settings(), "lifecycle": lifecycle.get_snapshot()}


@app.get("/api/storage/stats")
def storage_stats():
    return db_store.get_storage_stats()


@app.get("/api/storage/backups")
def storage_list_backups():
    return {"backups": db_store.list_backups()}


@app.post("/api/storage/backup")
def storage_backup():
    return db_store.backup_database(label="manual")


@app.post("/api/storage/restore")
def storage_restore(req: RestoreRequest):
    return db_store.restore_database(req.filename)


@app.post("/api/storage/cleanup")
def storage_cleanup():
    return db_store.cleanup_storage()


@app.get("/api/memory/search")
def search_memory_route(q: str = "", limit: int = 12):
    return {"hits": db_store.search_memories_semantic(q, limit=limit)}


@app.patch("/api/memory/{memory_id}")
def update_memory_route(memory_id: int, req: MemoryUpdateRequest):
    upd = db_store.update_memory_by_id(
        memory_id,
        key=req.key,
        value=req.value,
        category=req.category,
        importance=req.importance,
    )
    if not upd:
        raise HTTPException(status_code=404, detail="Memory item not found")
    return {"success": True, "memory": upd}


@app.get("/api/research/notes")
def list_research_notes_route(q: Optional[str] = None, limit: int = 20):
    return {"notes": db_store.list_research_notes(limit=limit, keyword=q)}


@app.post("/api/files/organize")
def organize_files_route(req: OrganizeFolderRequest):
    return file_mod.organize_folder(req.folder, confirmed=req.confirmed, speak_out=False)


@app.get("/api/services/status")
def get_background_services_status():
    sched = prod_mod.get_scheduler()
    return {
        "scheduler_running": bool(sched and sched.running),
        "scheduler_jobs": len(sched.get_jobs()) if sched else 0,
        "whatsapp_poller_enabled": bool(whatsapp_service.is_enabled()),
        "whatsapp_poller_alive": bool(whatsapp_service._poll_thread and whatsapp_service._poll_thread.is_alive()),
        "wake_listener_running": bool(voice_mod.is_wake_listener_running()),
        "lifecycle_state": lifecycle.state.value,
        "startup": system_mod.get_windows_startup_status(),
    }


@app.post("/api/services/{service}/{action}")
def control_background_service(service: str, action: str):
    svc = service.lower().strip()
    act = action.lower().strip()
    if svc == "scheduler":
        if act == "stop":
            prod_mod.shutdown_scheduler()
        elif act == "start":
            prod_mod.init_scheduler(notification_callback=_dispatch_notification_event)
        elif act == "restart":
            prod_mod.shutdown_scheduler()
            prod_mod.init_scheduler(notification_callback=_dispatch_notification_event)
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
        return {"success": True, **get_background_services_status()}
    if svc == "whatsapp":
        if act == "stop":
            whatsapp_service.stop_polling()
        elif act == "start":
            db_store.set_setting("whatsapp_enabled", True)
            whatsapp_service.start_polling()
        elif act == "restart":
            whatsapp_service.stop_polling()
            whatsapp_service.start_polling()
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
        return {"success": True, **get_background_services_status()}
    if svc == "wake":
        if act == "stop":
            voice_mod.stop_wake_listener()
        elif act == "start":
            voice_mod.start_wake_listener(_dispatch_wake_event, _dispatch_utterance_event, _dispatch_barge_in_event)
        elif act == "restart":
            voice_mod.stop_wake_listener()
            voice_mod.start_wake_listener(_dispatch_wake_event, _dispatch_utterance_event, _dispatch_barge_in_event)
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
        return {"success": True, **get_background_services_status()}
    raise HTTPException(status_code=404, detail="Unknown background service")


@app.get("/api/system/startup")
def get_startup_route():
    return system_mod.get_windows_startup_status()


@app.post("/api/system/startup")
def set_startup_route(req: StartupToggleRequest):
    return system_mod.set_windows_autostart(req.enabled, companion_mode=req.companion_mode)


@app.get("/api/avatar/state")
def get_avatar_state_route():
    return avatar_manager.get_snapshot()


@app.post("/api/avatar/client-state")
def post_avatar_client_state(req: AvatarClientStateRequest):
    snap = avatar_manager.set_state(
        req.state,
        expression=req.expression,
        mood=req.mood,
        subtitle=req.subtitle,
        source=req.source or "frontend",
        error_message=req.error_message,
        mic_active=req.mic_active,
        audio_active=req.audio_active,
    )
    return {"success": True, **snap}


def _get_companion_window_settings() -> Dict[str, Any]:
    return {
        "always_on_top": bool(db_store.get_setting("companion_always_on_top", True)),
        "transparent_bg": bool(db_store.get_setting("companion_transparent_bg", True)),
        "transparency": float(db_store.get_setting("companion_transparency", 0.96)),
        "click_through": bool(db_store.get_setting("companion_click_through", False)),
        "compact_mode": bool(db_store.get_setting("companion_compact_mode", False)),
        "size": float(db_store.get_setting("companion_size", 1.0)),
        "animation_quality": str(db_store.get_setting("animation_quality", "balanced") or "balanced"),
        "subtitles": bool(db_store.get_setting("companion_subtitles", True)),
        "x": int(db_store.get_setting("companion_x", -1)),
        "y": int(db_store.get_setting("companion_y", -1)),
        "width": int(db_store.get_setting("companion_width", 380)),
        "height": int(db_store.get_setting("companion_height", 540)),
    }


@app.get("/api/companion/status")
def get_companion_status_route():
    global _companion_proc
    shell_connected = len(_companion_ws_clients) > 0
    proc_alive = bool(_companion_proc is not None and _companion_proc.poll() is None)
    cpu_pct = 0.0
    ram_mb = 0.0
    try:
        import psutil
        proc = psutil.Process(os.getpid())
        cpu_pct = round(proc.cpu_percent(interval=None), 2)
        ram_mb = round(proc.memory_info().rss / (1024 * 1024), 1)
    except Exception:
        pass
    return {
        "shell_connected": shell_connected,
        "process_alive": proc_alive,
        "desktop_interactive": system_mod.is_interactive_desktop(),
        "avatar": avatar_manager.get_snapshot(),
        "window": _get_companion_window_settings(),
        "process_metrics": {"cpu_percent": cpu_pct, "server_rss_mb": ram_mb},
    }


@app.post("/api/companion/launch")
def launch_companion_route(port: int = 8000):
    global _companion_proc
    if len(_companion_ws_clients) > 0:
        _broadcast_ws(_companion_ws_clients, {"type": "companion_command", "action": "show"})
        return {"success": True, "already_running": True, "message": "BHUMI Desktop Companion is already running and focused."}

    if not system_mod.is_interactive_desktop():
        return {
            "success": False,
            "desktop_isolated": True,
            "message": "Background isolated session detected — run start_companion.bat or `python run.py --companion` on your desktop session.",
            "url": f"http://127.0.0.1:{port}/companion",
        }

    import subprocess
    script = os.path.abspath(os.path.join(os.getcwd(), "desktop_companion.py"))
    if not os.path.exists(script):
        raise HTTPException(status_code=404, detail="desktop_companion.py not found")
    _companion_proc = subprocess.Popen(
        [sys.executable, script, "--port", str(port), "--no-server"],
        cwd=os.getcwd(),
    )
    return {"success": True, "pid": _companion_proc.pid, "message": "Launched BHUMI Desktop Companion window!"}


@app.post("/api/companion/window")
def control_companion_window_route(req: CompanionWindowActionRequest):
    act = (req.action or "").strip().lower()
    allowed = {
        "show", "hide", "minimize", "exit", "compact", "full",
        "always_on_top", "click_through", "transparent_bg", "opacity",
        "size", "animation_quality", "reset_position", "start_drag", "start_resize", "bounds",
    }
    if act not in allowed:
        raise HTTPException(status_code=400, detail=f"Unsupported companion window action: {act}")

    if act == "compact":
        db_store.set_setting("companion_compact_mode", True)
    elif act == "full":
        db_store.set_setting("companion_compact_mode", False)
    elif act == "always_on_top" and req.value is not None:
        db_store.set_setting("companion_always_on_top", bool(req.value))
    elif act == "click_through" and req.value is not None:
        db_store.set_setting("companion_click_through", bool(req.value))
    elif act == "transparent_bg" and req.value is not None:
        db_store.set_setting("companion_transparent_bg", bool(req.value))
    elif act == "opacity" and req.value is not None:
        db_store.set_setting("companion_transparency", max(0.35, min(1.0, float(req.value))))
    elif act == "size" and req.value is not None:
        db_store.set_setting("companion_size", max(0.65, min(1.5, float(req.value))))
    elif act == "animation_quality" and req.value in ("low", "balanced", "high"):
        db_store.set_setting("animation_quality", str(req.value))
    elif act == "reset_position":
        db_store.set_setting("companion_x", -1)
        db_store.set_setting("companion_y", -1)
        db_store.set_setting("companion_width", 380)
        db_store.set_setting("companion_height", 540)
    elif act == "bounds":
        if req.x is not None:
            db_store.set_setting("companion_x", int(req.x))
        if req.y is not None:
            db_store.set_setting("companion_y", int(req.y))
        if req.width is not None:
            db_store.set_setting("companion_width", max(220, min(900, int(req.width))))
        if req.height is not None:
            db_store.set_setting("companion_height", max(280, min(1000, int(req.height))))

    payload = {
        "type": "companion_command",
        "action": act,
        "value": req.value,
        "x": req.x,
        "y": req.y,
        "width": req.width,
        "height": req.height,
        "window": _get_companion_window_settings(),
    }
    _broadcast_ws(_companion_ws_clients, payload)
    _broadcast_ws(_avatar_ws_clients, payload)
    return {"success": True, **payload, "shell_connected": len(_companion_ws_clients) > 0}


@app.get("/companion")
def serve_companion_page():
    path = os.path.join(os.getcwd(), "frontend", "companion.html")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Companion interface missing")
    return FileResponse(path)


# ==========================================
# 8. WEBSOCKET REALTIME TELEMETRY, AVATAR & WHATSAPP
# ==========================================
async def _serve_ws_queue(websocket: WebSocket, clients: list):
    await websocket.accept()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    entry = (websocket, loop, queue)
    clients.append(entry)
    try:
        while True:
            payload = await queue.get()
            await websocket.send_json(payload)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        if entry in clients:
            clients.remove(entry)


@app.websocket("/ws/voice")
async def websocket_voice_wake(websocket: WebSocket):
    """Real-time WebSocket stream delivering wake ('Bhumi'), continuous ASR utterances, barge-in, and diagnostics."""
    if not _authorized_websocket(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    entry = (websocket, loop, queue)
    _voice_ws_clients.append(entry)
    try:
        await websocket.send_json({"type": "voice_diagnostics", "diagnostics": get_voice_diagnostics_route()})
        while True:
            payload = await queue.get()
            await websocket.send_json(payload)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        if entry in _voice_ws_clients:
            _voice_ws_clients.remove(entry)


@app.websocket("/ws/avatar")
async def websocket_avatar_stream(websocket: WebSocket):
    """Bidirectional WebSocket pushing structured AVATAR_* events and syncing audio/mic client states."""
    if not _authorized_websocket(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    entry = (websocket, loop, queue)
    _avatar_ws_clients.append(entry)
    await websocket.send_json(avatar_manager.get_snapshot())

    async def _sender():
        try:
            while True:
                payload = await queue.get()
                await websocket.send_json(payload)
        except Exception:
            pass

    async def _receiver():
        try:
            while True:
                msg = await websocket.receive_json()
                if isinstance(msg, dict) and msg.get("type") == "client_state":
                    avatar_manager.set_state(
                        msg.get("state", "IDLE"),
                        expression=msg.get("expression"),
                        mood=msg.get("mood"),
                        subtitle=msg.get("subtitle"),
                        source=msg.get("source", "companion_ui"),
                        error_message=msg.get("error_message"),
                        mic_active=msg.get("mic_active"),
                        audio_active=msg.get("audio_active"),
                    )
        except Exception:
            pass

    sender_task = asyncio.create_task(_sender())
    receiver_task = asyncio.create_task(_receiver())
    try:
        done, pending = await asyncio.wait(
            [sender_task, receiver_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        for t in (sender_task, receiver_task):
            if not t.done():
                t.cancel()
        if entry in _avatar_ws_clients:
            _avatar_ws_clients.remove(entry)


@app.websocket("/ws/companion")
async def websocket_companion_shell(websocket: WebSocket):
    """Realtime control link between FastAPI backend and native Windows desktop shell."""
    if not _authorized_websocket(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    entry = (websocket, loop, queue)
    _companion_ws_clients.append(entry)
    await websocket.send_json({"type": "companion_init", "window": _get_companion_window_settings(), "avatar": avatar_manager.get_snapshot()})

    async def _sender():
        try:
            while True:
                payload = await queue.get()
                await websocket.send_json(payload)
        except Exception:
            pass

    async def _receiver():
        try:
            while True:
                msg = await websocket.receive_json()
                if isinstance(msg, dict) and msg.get("type") == "bounds":
                    for k, sk in (("x", "companion_x"), ("y", "companion_y"), ("width", "companion_width"), ("height", "companion_height")):
                        if msg.get(k) is not None:
                            db_store.set_setting(sk, int(msg[k]))
        except Exception:
            pass

    sender_task = asyncio.create_task(_sender())
    receiver_task = asyncio.create_task(_receiver())
    try:
        done, pending = await asyncio.wait(
            [sender_task, receiver_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            try:
                task.result()
            except Exception:
                pass
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        for t in (sender_task, receiver_task):
            if not t.done():
                t.cancel()
            else:
                try:
                    t.result()
                except Exception:
                    pass
        if entry in _companion_ws_clients:
            _companion_ws_clients.remove(entry)


@app.websocket("/ws/whatsapp")
async def websocket_whatsapp_events(websocket: WebSocket):
    """Real-time WebSocket stream delivering WhatsApp incoming messages and reminder alerts."""
    if not _authorized_websocket(websocket):
        await websocket.close(code=4401)
        return
    await _serve_ws_queue(websocket, _wa_ws_clients)


@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket):
    if not _authorized_websocket(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    try:
        while True:
            status_res = await asyncio.to_thread(system_mod.get_system_status, speak_out=False)
            battery_res = await asyncio.to_thread(system_mod.get_battery_status, speak_out=False)
            status_data = status_res.get("data", {})
            battery_data = battery_res.get("data", {})
            await websocket.send_json({
                "type": "telemetry",
                "cpu_usage": status_data.get("cpu_usage", 0),
                "ram_percent": status_data.get("ram_percent", 0),
                "ram_used_gb": status_data.get("ram_used_gb", 0),
                "battery": battery_data.get("percent", 100),
                "battery_plugged": battery_data.get("plugged", True),
                "perf": perf_monitor.get_snapshot(),
            })
            await asyncio.sleep(2)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass


# ==========================================
# 9. FRONTEND STATIC APP MOUNT
# ==========================================
# Mount frontend folder at root /
app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn
    print("\n" + "=" * 60)
    print("BHUMI AI Operating System Server Starting")
    print("Dashboard URL: http://127.0.0.1:8000")
    print("API Documentation: http://127.0.0.1:8000/docs")
    print("=" * 60 + "\n")
    uvicorn.run(app, host="127.0.0.1", port=8000)
