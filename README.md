<div align="center">

# BHUMI AI

### Your Intelligent Personal AI Companion

**Voice-First AI • Desktop Automation • Hybrid Intelligence**

![Python](https://img.shields.io/badge/Python-3.10--3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=for-the-badge&logo=javascript&logoColor=black)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D4?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-green?style=for-the-badge)

[Features](#key-features) •
[Architecture](#system-architecture) •
[Installation](#installation) •
[Roadmap](#roadmap)

</div>

---

## About BHUMI AI

BHUMI AI is an intelligent, voice-first personal assistant designed
to deliver an interactive and personalized desktop experience.

It combines an expressive anime companion, natural voice interaction,
hybrid cloud and local AI models, persistent memory, productivity
management, and Windows desktop automation.

Unlike conventional chatbots, BHUMI AI is designed to interact
with the user's desktop environment and support everyday tasks
through natural-language commands.

## Key Features

| Feature | Description |
|---|---|
| Anime AI Companion | Interactive avatar with 15 emotional expressions and audio-driven lip synchronization |
| Voice Interaction | Wake-word detection, continuous conversation and interruption handling |
| Hybrid Intelligence | Google Gemini cloud AI and optional local Ollama inference |
| Persistent Memory | SQLite-backed preferences, goals and conversation history |
| Smart Reminders | Natural-language reminders, recurring schedules and follow-ups |
| Desktop Automation | Windows system controls and productivity commands |
| Screen Intelligence | Explicit screen capture and OCR-based understanding |
| WhatsApp Integration | Optional WhatsApp Web browser integration |
| Proactive Assistance | Context-aware check-ins and task prioritization |
| Privacy Controls | Sleep mode, DND, quiet hours and optional API authentication |
| Live Diagnostics | Microphone monitoring and latency measurements |
| Desktop Companion | Optional floating always-on-top companion |

## System Architecture

```mermaid
flowchart TD
    A[User] --> B[Voice or Text Input]
    B --> C[Voice Pipeline]
    B --> D[Companion Interface]
    C --> E[FastAPI Backend]
    D <--> E
    E --> F[Command Router]
    F --> G[Hybrid AI Engine]
    G --> H[Google Gemini]
    G --> I[Local Ollama]
    F --> J[Desktop Automation]
    F --> K[WhatsApp Integration]
    F --> L[Screen OCR]
    F --> M[Productivity Engine]
    F <--> N[(SQLite Database)]
    M <--> N
    E --> O[Voice and Avatar Response]
    O --> D
```

BHUMI AI uses modular backend services, asynchronous request
handling, bounded background workers, streaming responses
and WebSocket-based real-time communication.

## Technology Stack

| Category | Technologies |
|---|---|
| Programming | Python, JavaScript |
| Frontend | HTML5, CSS3, JavaScript |
| Backend | FastAPI, Uvicorn, AsyncIO |
| Artificial Intelligence | Google Gemini, Ollama |
| Speech Recognition | Whisper, Vosk, Google ASR |
| Speech Synthesis | Edge TTS, pyttsx3 |
| Audio Processing | NumPy, SciPy, SoundDevice |
| Voice Detection | WebRTC VAD, Silero ONNX |
| Database | SQLite |
| Scheduling | APScheduler |
| Automation | PyAutoGUI, PyWin32 |
| Screen OCR | Windows WinRT OCR |
| Communication | REST APIs, SSE, WebSockets, CDP |
| Testing | pytest |
| Version Control | Git, GitHub |

## Interface Modes

| Shortcut | Interface |
|---|---|
| Ctrl + 1 | Immersive Anime Companion |
| Ctrl + 2 | Floating Desktop Companion |
| Ctrl + 3 | Control Center |

Say **"Bhumi"** to activate the voice assistant.

## Installation

### Prerequisites

- Windows 10 or Windows 11
- Python 3.10 - 3.12
- Git
- Microphone and speakers
- Internet connection for cloud AI and initial model downloads
- Ollama for optional local LLM inference

### Clone Repository

```bash
git clone https://github.com/daksh-mehra-12/BHUMI-AI.git
cd BHUMI-AI
```

### Create Virtual Environment

```powershell
python -m venv .venv
```

### Install Dependencies

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Configure Environment

```powershell
Copy-Item .env.example .env
notepad .env
```

Configure the required environment variables:

| Variable | Purpose |
|---|---|
| GEMINI_API_KEY | Gemini cloud AI |
| OLLAMA_HOST | Local AI inference |
| OPENWEATHER_API_KEY | Optional weather service |
| NEWS_API_KEY | Optional news service |
| BHUMI_API_TOKEN | Optional API authentication |

Never commit real API keys or private credentials.

### Run Application

```powershell
.\.venv\Scripts\python.exe run.py
```

Open:

**http://127.0.0.1:8000**

### Run Desktop Companion

```powershell
.\.venv\Scripts\python.exe run.py --companion
```

### Optional Local AI

Install Ollama and download a compact model:

```bash
ollama pull qwen2.5:3b
```

Offline functionality depends on the installed models and
selected services.

## Project Structure

```text
BHUMI-AI/
|
|-- frontend/
|   |-- index.html
|   |-- app.js
|   |-- avatar.js
|   |-- styles.css
|   |-- companion.html
|   |-- companion.js
|   `-- companion.css
|
|-- assets/
|-- docs/
|-- tests/
|
|-- run.py
|-- server.py
|-- assistant.py
|-- ai_gemini.py
|-- ai_providers.py
|-- avatar_state.py
|-- voice.py
|-- voice_pipeline.py
|-- voice_models.py
|-- personality.py
|-- lifecycle.py
|-- desktop_companion.py
|-- whatsapp_service.py
|-- vision_ocr.py
|-- proactive_engine.py
|-- priority_tasks.py
|-- productivity.py
|-- db_store.py
|-- perf_monitor.py
|-- requirements.txt
|-- .env.example
|-- .gitignore
|-- WINDOWS_SETUP.md
|-- LICENSE
`-- README.md
```

## Engineering Highlights

- Modular service-oriented backend
- Asynchronous and multithreaded processing
- Hybrid cloud and local AI inference
- Real-time WebSocket communication
- Streaming AI responses
- Persistent SQLite storage
- Natural-language command routing
- Audio-driven avatar expressions
- Voice interruption and echo handling
- Configurable proactive assistance
- Automated regression testing

## Privacy and Security

BHUMI AI is designed primarily for local desktop use.

- Environment-based credential management
- Optional API-token authentication
- Encrypted secret storage
- Configurable memory controls
- Explicit screen OCR
- Quiet hours and do-not-disturb controls
- Gitignored private runtime files

Cloud AI features may transmit selected inputs to the configured
provider. WhatsApp Web integration requires an authorized browser
session and is not an official WhatsApp API.

Do not expose the desktop-control backend directly to the
public internet.

## Testing

Run the automated test suite:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

The repository includes tests covering voice interaction,
conversation lifecycle, reminders, persistence, desktop
companion functionality, WhatsApp integration and API security.

Hardware-dependent functionality requires testing on the
target Windows machine.

## Documentation

- [Windows Installation Guide](WINDOWS_SETUP.md)
- [System Architecture](docs/ARCHITECTURE.md)

## Roadmap

- [x] Voice-first AI assistant
- [x] Interactive anime companion
- [x] Hybrid AI inference
- [x] Persistent memory
- [x] Smart reminders
- [x] Desktop automation
- [x] WhatsApp Web integration
- [x] Screen OCR
- [x] Proactive assistance
- [ ] Advanced 3D avatar and gestures
- [ ] Windows executable
- [ ] Windows installer
- [ ] Public interactive demo
- [ ] Expanded hardware testing

## Developer

<div align="center">

### Daksh Mehra

**AI & Data Science | Python Developer | AI/ML Enthusiast**

[![GitHub](https://img.shields.io/badge/GitHub-Daksh%20Mehra-181717?style=for-the-badge&logo=github)](https://github.com/daksh-mehra-12)

</div>

## License

This project is distributed under the [MIT License](LICENSE).

---

<div align="center">

**BHUMI AI - Beyond Conversations, Towards Intelligent Companionship.**

If you find this project useful, consider giving it a star.

</div>
