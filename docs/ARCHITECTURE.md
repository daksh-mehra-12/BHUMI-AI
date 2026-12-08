# BHUMI AI V4.1 System Architecture

## 1. High-Level Runtime Architecture

BHUMI AI runs a modular **FastAPI + static HTML/CSS/JavaScript** stack at `http://127.0.0.1:8000` backed by WAL SQLite (`data/bhumi.db`) and non-blocking async/thread-pool workers:

```
  [ Browser UI: Immersive (Ctrl+1) | Companion (/companion, Ctrl+2) | Control Center (Ctrl+3) ]
         | HTTP REST (/api/* + SSE /api/command/stream)   | WebSockets (/ws/telemetry, /ws/voice, /ws/avatar, /ws/whatsapp)
         v                                                v
  [ FastAPI Server: server.py ]  (Async routes + asyncio.to_thread offloading + optional token auth)
         |
         +--> [ Voice Pipeline: voice_pipeline.py + voice_models.py + voice.py ]
         |       SoundDevice 16kHz -> Vectorized High-Pass/Noise Gate -> EchoGuard Barge-In
         |       -> WebRTC + Silero v5 VAD -> Bounded Queue -> CTranslate2 Whisper/Vosk/Google ASR
         |       -> Bounded ThreadPoolExecutor Dispatch
         |
         +--> [ Lifecycle & State: lifecycle.py + avatar_state.py + perf_monitor.py ]
         |       Wake-word lock, 9 session stages, DND/Sleep/Quiet Hours guards, live latency metrics
         |
         +--> [ Core Intelligence & Domain Modules ]
         |       assistant.py      -> Command router, streaming entrypoint, confirmation resolution
         |       ai_providers.py   -> Keep-alive HTTP sessions + SSE/NDJSON streaming (Gemini / Ollama)
         |       ai_gemini.py      -> Companion prompt orchestration & fallback handling
         |       personality.py    -> Context-safe emotional expression & voice modulation
         |       productivity.py   -> Asia/Kolkata natural reminders, APScheduler + 5s DB sweep
         |       proactive_engine.py -> Separate anti-annoyance proactive check-in coordinator
         |       priority_tasks.py -> Daily task prioritization & progress check-ins
         |       whatsapp_service.py -> Chrome DevTools Protocol (CDP) WhatsApp Web integration
         |       vision_ocr.py     -> Explicit-demand screen capture + Windows WinRT OCR
         |
         +--> [ Persistence Layer: db_store.py ]
                 WAL SQLite tables: reminders, reminder_history, priority_tasks, memory_items,
                 command_stats, proactive_logs, followups, whatsapp_messages, user_settings
```

---

## 2. Core Design Choices

1. **Decoupled Audio & AI Execution**:
   - The 20 ms `sounddevice` capture loop runs solely on lightweight NumPy/SciPy operations and VAD without touching LLM inference or HTTP I/O.
   - `VoiceEngine._decode_loop` hands utterance events to a bounded `ThreadPoolExecutor(max_workers=2)` with turn-generation cancellation on barge-in.
   - `/api/command` runs off the asyncio event loop via `asyncio.to_thread`, while `/api/command/stream` streams incremental SSE status and text deltas.
2. **WDAC-Safe Windows Compatibility**:
   - Pure-NumPy Whisper Log-Mel spectrogram computation feeds `ctranslate2` without PyAV/FFmpeg native dependencies.
   - Pure-Python `websockets` CDP client talks to WhatsApp Web without Cython Greenlet bindings, and stdlib `sqlite3` handles WAL transactions without ORM overhead.
3. **Human-in-the-Loop & Non-Spammy Proactivity**:
   - Ambiguous reminder dates/times save a short-lived `reminder_clarify` confirmation record rather than guessing.
   - `proactive_engine.py` evaluates only verified database records (overdue reminders, unfinished priorities, approved follow-ups) behind DND, quiet hours, busy mode, cooldown, and daily maximum limits.
