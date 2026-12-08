# BHUMI AI V4.1 — Windows 10/11 Setup Guide

Target hardware profile: **Windows 10/11 (x64)** — CPU-friendly (runs comfortably on Intel Core i5 / 16 GB RAM without a dedicated GPU).

---

## 1. Clean Isolated Python Virtual Environment Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

> If `pyaudio` fails to build on a machine without MSVC Build Tools, install packages individually or rely on `sounddevice` (used as BHUMI's primary 16 kHz capture stream).

---

## 2. Environment Configuration (`.env`)

1. Copy the template:
   ```powershell
   copy .env.example .env
   ```
2. Add your API keys inside `.env`:
   - `GEMINI_API_KEY=...` (Google AI Studio key for cloud chat/vision streaming)
   - `OPENWEATHER_API_KEY=...` (Optional — falls back to `wttr.in`)
   - `NEWS_API_KEY=...` (Optional — falls back to Google News RSS)
   - `BHUMI_API_TOKEN=...` (Optional — enables `X-Bhumi-Token` auth middleware on `/api/*`)

---

## 3. Starting BHUMI AI

- **Immersive Full-Screen Companion (Default)**:
  ```powershell
  python run.py
  ```
  *(Or double-click `start_bhumi.bat`)*
- **Server Only (No Auto Browser Launch)**:
  ```powershell
  python run.py --no-browser
  ```
- **Always-on-Top Floating Desktop Companion Window**:
  ```powershell
  python run.py --companion
  ```
  *(Or double-click `start_companion.bat`)*

Mode hotkeys in the Web UI: `Ctrl+1` Immersive Companion, `Ctrl+2` Desktop Pet, `Ctrl+3` Control Center.

---

## 4. Offline Speech Models (WDAC-Compatible)

BHUMI downloads offline speech models into `data/models/` (gitignored):
- `silero_vad.onnx` (Neural VAD, ~2 MB)
- `whisper-tiny` (CTranslate2 INT8 ASR & wake scorer, ~75 MB, zero PyAV/FFmpeg DLL dependency)
- `vosk-model-small-en-in-0.4` (Offline Indian-English ASR fallback, ~54 MB)

Download automatically in the UI under `Control Center -> Voice & Diagnostics -> Local Offline Models`, or via Python:

```powershell
python -c "import voice_models; print(voice_models.download_silero_vad()); print(voice_models.download_whisper_model('tiny')); print(voice_models.download_vosk_model())"
```

---

## 5. Offline Local LLM (Optional via Ollama)

1. Install Ollama for Windows: `winget install Ollama.Ollama`
2. Pull a compact model suited for 16 GB RAM:
   ```powershell
   ollama pull qwen2.5:3b
   ```
3. In `Control Center -> AI, Voice & OCR`, choose `Auto (Cloud + Local Fallback)` or `Offline Only (Ollama)`.

---

## 6. WhatsApp Web Integration (CDP)

1. Open `Control Center -> WhatsApp Hub`.
2. Click **Launch / Attach WhatsApp Browser** (or launch Chrome with `--remote-debugging-port=9222 https://web.whatsapp.com`).
3. Scan QR once and toggle WhatsApp integration on.

---

## 7. Automated Test Suite

```powershell
python -m pytest -v
```
