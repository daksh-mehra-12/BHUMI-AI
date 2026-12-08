# BHUMI AI â€” Voice-First Anime AI Companion & Desktop Assistant

BHUMI AI is a Windows-native, FastAPI-powered personal AI companion built around an **Immersive Full-Screen Anime Companion** interface (`Ctrl+1`), an optional always-on-top **Desktop Pet Companion** (`Ctrl+2`), and an expandable **Control Center** (`Ctrl+3`).

It combines a low-latency local voice pipeline (single-word **`"Bhumi"`** wake word, WebRTC + Silero v5 ONNX neural VAD, CTranslate2 INT8 Whisper / Vosk / Google ASR, and EchoGuard barge-in interruption), durable `Asia/Kolkata` SQLite reminders with proactive follow-ups, a separate proactive companion check-in engine, hybrid Gemini Cloud + local Ollama LLMs, WhatsApp Web CDP integration, and explicit Windows WinRT Screen OCR.

---

## Key Features

- **Immersive Companion & 15-Expression Anime Rig (`frontend/avatar.js`, `frontend/index.html`)**:
  - Full-screen companion stage (`Immersive Mode`, `Ctrl+1`) with Day / Dusk / Night scene themes, 3 switchable outfits (`cardigan`, `hoodie`, `uniform`), idle eye micro-saccades, live FFT audio lip-sync, and 15 expressions (`happy`, `excited`, `curious`, `thinking`, `confused`, `surprised`, `shy`, `blushing`, `sad`, `concerned`, `angry`, `jealous`, `sleeping`, `listening`, `speaking`).
  - Floating always-on-top Windows overlay (`/companion`, `Ctrl+2`) and full dashboard (`Control Center`, `Ctrl+3`).
- **Low-Latency Voice Pipeline & Live Diagnostics (`voice_pipeline.py`, `voice_models.py`, `perf_monitor.py`)**:
  - Persistent 16 kHz `sounddevice` capture, vectorized DC high-pass + spectral noise reduction, WebRTC + Silero VAD, standalone `"Bhumi"` wake detection (rejecting confusable phrases), continuous conversation turns without repeating `"Bhumi"`, and real-time double-talk barge-in / self-echo guard.
  - Real measured telemetry (`startup_ms`, wake latency, ASR latency, AI first-token & full response latency, TTS first-audio latency, live mic VU meter) exposed in Control Center (`Telemetry` and `Voice & Diagnostics`).
- **Durable Natural-Language Reminders (`productivity.py`, `db_store.py`)**:
  - Understands English, Hindi, and Hinglish dates, times, weekdays, recurrence (`har din`, `weekly`), relative durations (`30 minute baad`), multiple reminders per request, and clarifies ambiguous times instead of silently guessing.
  - Backed by WAL SQLite + `Asia/Kolkata` APScheduler + 5-second overdue safety sweep, desktop Toast/WebSocket/voice alerts, snooze/delete voice commands, and completion follow-up tracking.
- **Dedicated Proactive Companion Engine (`proactive_engine.py`)**:
  - Evaluates actual pending priority tasks, upcoming deadlines, overdue reminders, and approved follow-ups to initiate contextual conversations while respecting DND, Quiet Hours, Busy Mode, daily caps, cooldowns, and active turns.
- **Structured Long-Term Memory & Security (`db_store.py`, `ai_providers.py`, `server.py`)**:
  - Separate persistent storage for user-approved memories (`preference`, `project`, `goal`, `fact`), frequent command stats, conversation history, research summaries, JSON export (`/api/memory/export`), and full reset (`/api/memory/reset`).
  - Optional `BHUMI_API_TOKEN` auth middleware, Fernet encrypted secrets, `<UNTRUSTED_DATA>` prompt isolation, AST safe calculator, path sandboxing, and redacted logs.

---

## Requirements & Architecture

- **OS**: Windows 10 / 11 (x64), Python 3.10â€“3.12
- **Installation Guide**: [WINDOWS_SETUP.md](WINDOWS_SETUP.md)
- **System Architecture**: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

---

## Quick Start (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python run.py
```

- Open `http://127.0.0.1:8000` (launches directly into **Immersive Mode**; press `Ctrl+1` / `Ctrl+2` / `Ctrl+3` to switch modes).
- Optional offline speech models (`silero_vad.onnx`, `vosk-model-small-en-in-0.4`, `whisper-tiny`) can be downloaded on demand from `Control Center -> Voice & Diagnostics` or `python -c "import voice_models; voice_models.download_silero_vad(); voice_models.download_whisper_model('tiny')"`.

---

## Verification & Troubleshooting

```powershell
python -m pytest -v
```

- **No Gemini API key configured**: Offline rule handlers, reminders, WhatsApp CDP, WinRT OCR, local Ollama, and local Whisper/Vosk continue working without cloud keys; configure `GEMINI_API_KEY` in `.env` for cloud LLM chat.
- **Microphone not detected**: Check Windows microphone privacy permissions and pick your device in `Control Center -> Voice & Diagnostics -> Active Microphone`.
- **Clean Git Hygiene**: `.env`, `data/`, `logs/`, and runtime databases are excluded via `.gitignore`. Never commit API keys.

