# BHUMI AI - Final Debugging and Hardening Report

## Verification Summary

- Python compilation: passed for all source files.
- JavaScript syntax: passed for `frontend/app.js`, `frontend/avatar.js`, `frontend/companion.js`.
- Python dependency check: `pip check` passed with no broken requirements.
- Prior phase pytest run: 90 tests passed, 45 warnings, 52.71 seconds. Voice/call suite: 93 tests passed, 43 warnings, 62.21 seconds. Full suite after Gemini error handling: 94 tests passed, 49 warnings, 41.40 seconds. Latest full-suite rerun: 93 passed, 1 failed due to the pre-existing timing-sensitive mock WhatsApp CDP test returning `loading` instead of `connected`.
- Live dashboard: HTTP 200; 315.7 ms local response.
- Live lifecycle API: HTTP 200.
- Live voice WebSocket: accepted and returned `voice_diagnostics`.
- Live Gemini: one real generation completed successfully with `gemini-flash-lite-latest`.
- Avatar/VRM upgrade: source-level 3D loader and gesture regressions passed.

## Errors Discovered

1. Windows console startup banner used characters unsupported by the active `cp1252` console encoding.
   - Root cause: Unicode decorative characters were sent directly to `stdout`.
   - Fix: Replaced startup banner decorations with ASCII text in `run.py`.

2. Sensitive automation, camera, notification, and desktop permissions could be enabled automatically at server startup.
   - Root cause: Startup code assigned `True` to permission settings without explicit user opt-in.
   - Fix: Removed automatic permission grants. Explicit permission enable endpoints remain user-controlled.

3. WebSockets did not validate allowed Origins or optional API-token authorization.
   - Root cause: WebSocket endpoints accepted connections before any origin/token policy.
   - Fix: Added shared Origin and optional `BHUMI_API_TOKEN` validation to voice, avatar, companion, WhatsApp, and telemetry WebSockets.

4. WhatsApp recipient resolution could fall back to an unrelated sole live chat or allow an unknown name to be sent literally.
   - Root cause: A sole candidate was accepted without requiring an exact or verified match.
   - Fix: Unknown recipients now require confirmation. Live chat titles are considered for exact identity matching. Session expiry is returned before send attempts.

5. Duplicate WhatsApp sends were not prevented inside `WhatsAppService`.
   - Root cause: No bounded send de-duplication existed.
   - Fix: Same-recipient/same-message sends are rejected for a 10-second window after a successful send.

6. Runtime database and browser profiles were rooted under the source checkout.
   - Root cause: Defaults used `os.getcwd()/data`.
   - Fix: Database defaults to `%LOCALAPPDATA%\BHUMI AI` on Windows, with environment overrides and legacy database copy support. Companion and WhatsApp profiles also default to `%LOCALAPPDATA%\BHUMI AI` and preserve legacy profile copy behavior.

7. Startup performed eager TTS phrase prewarming.
   - Root cause: Five TTS syntheses were scheduled during startup.
   - Fix: Removed eager startup prewarming; TTS audio is cached only when a phrase is actually requested.

8. Moving model storage to LocalAppData hid the existing local voice models from voice tests and diagnostics.
   - Root cause: `voice_models.models_root()` changed to LocalAppData before migrating or copying legacy `data/models`.
   - Fix: Added a one-time, non-destructive copy of legacy model directories/files into `%LOCALAPPDATA%\BHUMI AI\models`.

9. Downloaded model corruption was not detected consistently.
   - Root cause: Model status/download functions checked only size or file presence.
   - Fix: Added SHA-256 sidecar generation and verification for downloaded Silero, Vosk, and Whisper model files, plus ZIP CRC validation and incomplete-download checks.

10. The UI intermittently showed "AI service abhi respond nahi kar pa rahi" and Hindi TTS text could contain mojibake.
    - Root cause: Gemini requests could receive temporary `429`, `503`, `502`, `504`, read timeouts, or provider outages; the previous provider loop did not retry transient failures sufficiently. Separately, some response boundaries could expose UTF-8 text that had been decoded as Latin-1.
    - Fix: Added bounded Gemini retries for transient HTTP and connection failures, preserved model fallback, improved the temporary-failure message, and added UTF-8 mojibake repair at provider, personality, and assistant response boundaries.

## Fixes and Files Modified

- `run.py`: Windows-safe startup banner.
- `server.py`: WebSocket authorization/origin checks, startup permission hardening, startup TTS-prewarm removal.
- `db_store.py`: Windows LocalAppData database/data defaults and environment overrides.
- `desktop_companion.py`: LocalAppData companion browser profile and legacy profile migration.
- `whatsapp_service.py`: Recipient verification, duplicate-send protection, profile relocation, live recipient resolution.
- `tests/test_whatsapp_and_db.py`: Added recipient verification and duplicate-send regression coverage.
- `tests/test_v4_1_reliability.py`: Updated live WhatsApp mock fixtures to include verified chat identities.
- `.gitignore`: Added model/profile/runtime exclusions.
- `.env.example`: Added runtime data/profile overrides.
- `voice_models.py`: Added LocalAppData model storage, legacy model migration, download size checks, ZIP CRC checks, and SHA-256 sidecar verification.
- `ai_providers.py`: Added consistent `.env` loading before Gemini/Ollama provider initialization.
- `frontend/avatar.js`: Replaced the external VRM placeholder with a user-selected GLB/VRM loader, VRM expression hooks, and nod/shake/wave gestures.
- `frontend/index.html`, `frontend/styles.css`: Added the licensed external-avatar option and loader presentation.
- `tests/test_v4_voice_and_immersive.py`: Added a GLB/VRM and gesture wiring regression.
- `ai_providers.py`: Added bounded Gemini transient retries and Unicode TTS response repair.
- `ai_gemini.py`, `personality.py`, `assistant.py`: Improved temporary provider fallback and repaired UTF-8 mojibake at response boundaries.
- `.env`: The provided Gemini key is configured locally only; this file is ignored and contains no source-copy credential.
- `README.md`: Resolved the repository merge state and retained project documentation.

## Features Completed

- Thread-safe conversation lifecycle and goodbye/standby state handling remain preserved.
- Goodbye, wake, DND, and notification guards are in place.
- WhatsApp live chat resolution, incoming polling, unread summaries, reply, scheduling, and confirmation flows remain supported.
- Unknown and ambiguous WhatsApp recipients require confirmation.
- Scheduled WhatsApp entries remain persisted in SQLite and recovered by APScheduler.
- Local Ollama/Gemini fallback provider management remains present.
- SQLite memory/reminder/task storage remains WAL-backed.
- Local HTTP and WebSockets are bounded to localhost by default.
- Optional API-token enforcement and WebSocket Origin/token checks are implemented.
- Browser and database runtime data now prefer LocalAppData on Windows.
- Added a user-model GLB/VRM 3D avatar adapter. It loads only a file explicitly selected by the user, uses no bundled proprietary model, and provides local file loading plus Three.js/VRM lip-expression and head-pose hooks.
- Added nod, shake-head, and waving-goodbye gesture behavior to the built-in layered avatar rig.

## Features Still Pending

- Live real-hardware microphone wake/ASR validation was not available as an automated test.
- Live WhatsApp Web/desktop session validation was mocked or skipped when Chrome/WhatsApp hardware was unavailable.
- Real Gemini/Ollama/live web research calls require external credentials or local services.
- Real screen OCR and desktop automation were not executed outside mocked Windows tests.
- Real Edge/Chrome and Windows startup/tray behavior requires interactive Windows desktop validation.
- Real end-to-end TTS playback was not executed in the automated suite.

## Test Results

### Executed Successfully

- Prior phase suite: 90 pytest tests passed. Voice/call suite: 93 tests passed. Full suite after Gemini error handling: 94 pytest tests passed, 49 warnings, 41.40 seconds. Latest full-suite rerun: 93 passed, 1 failed in `test_real_cdp_chrome_against_local_mock_whatsapp_dom` while the mock browser was still loading.
- Python compileall passed.
- Frontend JavaScript `node --check` passed.
- `python -m pip check` passed.
- HTTP dashboard returned 200.
- `/api/lifecycle/state` returned 200.
- The `/ws/voice` WebSocket accepted a local connection and returned `voice_diagnostics`.
- Gemini live provider check returned success through `gemini-flash-lite-latest`.
- Live post-restart Gemini command check returned `success=true` with `gemini:gemini-flash-lite-latest`.
- Live Hindi response check returned no UTF-8 mojibake marker.
- Latest complete passing suite elapsed: 41.40 seconds.
- Live dashboard response elapsed: 315.7 ms.

### Mocked or Not Executed

- Mocked WhatsApp CDP/DOM tests executed.
- Mocked desktop companion HTTP/WebSocket tests executed.
- Real live WhatsApp login and sending were not executed.
- Real microphone, speaker, GPU, webcam, OCR, and Windows shell interactions remain hardware-dependent.

## Performance

- Earlier baseline full pytest suite: 46.36 seconds.
- Final avatar-upgrade full pytest suite: 52.71 seconds.
- Live local dashboard: 315.7 ms HTTP response.
- Startup TTS network prewarming was removed, reducing startup work and external network requests.
- Heavy voice models remain lazy/demand-loaded by the existing voice model manager.
- No exact before/after RAM or CPU measurement is claimed because a dedicated sustained hardware profiling run was not available.

## Storage

- Runtime database defaults now use `%LOCALAPPDATA%\BHUMI AI`.
- Companion and WhatsApp browser profiles now prefer `%LOCALAPPDATA%\BHUMI AI`.
- Downloaded and legacy voice models now prefer `%LOCALAPPDATA%\BHUMI AI\models`, with non-destructive migration from `data/models`.
- Legacy source-directory database/profile paths are retained during migration rather than deleted.
- Measured repository runtime directories: `data/` 332.67 MB, `logs/` 0.75 MB, `frontend/` 0.39 MB, `tests/` 0.87 MB.
- No verified dead files or large runtime assets were deleted. Deletion was avoided until runtime references could be checked.

No exact storage savings are claimed because no destructive cleanup or byte-level before/after archive comparison was performed.

## Latest Voice, Avatar, and Calling Changes

- Automatic speech recognition now returns usable local Whisper text without waiting for Google STT; when fallback is needed, it requests one language based on the configured or detected language instead of trying Hindi and English serially.
- Voice capture now requires at least seven detected speech frames before enqueueing an utterance, so short VAD spikes and pre-roll alone cannot start recognition.
- Barge-in now requires stronger speech probability, louder audio relative to the echo floor, and a longer continuous onset.
- Repeated or near-identical ASR transcripts are suppressed while an equivalent voice request is still in flight; completed duplicate transcripts are also suppressed for 10 seconds. This prevents a repeated spoken request from launching a second overlapping action while the first answer is delayed.
- The avatar keeps its thinking gesture active through long requests and uses a waving-goodbye gesture for directed goodbye commands.
- WhatsApp Desktop calling now requires visible call-state evidence after interacting with the call controls. If the desktop UI does not confirm a call, the service returns a failure instead of claiming the call started.
- Unknown WhatsApp call recipients now require explicit confirmation before the call driver is invoked.
- The headless browser avatar test now waits for the initial SVG animation frame before asserting that breathing transforms continue to change; the motion assertion remains in place.
- Files changed in this pass: `voice_pipeline.py`, `voice.py`, `server.py`, `assistant.py`, `whatsapp_service.py`, `frontend/app.js`, `tests/test_v4_voice_and_immersive.py`, `tests/test_whatsapp_and_db.py`, `tests/test_desktop_companion.py`, and `FINAL_REPORT.md`.
- Focused Python regressions: 27 passed. Changed Python modules compiled successfully. `node --check` passed for `frontend/app.js` and `frontend/avatar.js`.
- The complete test suite passed: 93 tests, 43 warnings, 62.21 seconds. Tests are automated and predominantly mocked; no real microphone, speaker, WhatsApp login, or live call was verified.
- No before/after latency measurement on the target Windows laptop was available. Local Whisper and microphone behavior depend on installed models, microphone placement, room noise, and hardware; the stricter gates may reduce false triggers but cannot identify a speaker without suitable hardware or explicit speaker verification.

## Gemini "AI Service Temporary Delay" Diagnosis and Fix

- Local logs showed repeated Gemini `HTTP 401` responses. This is an authentication rejection, not a transient service delay; the configured key/project access needs verification.
- The previous non-streaming provider retried multiple models (including the primary model again), while Auto mode discarded the Gemini error if no Ollama fallback was available. The streamed path silently discarded non-200 Gemini responses. Both paths could therefore show an inaccurate generic temporary-delay message.
- Gemini authentication (`401`), permission (`403`), rate-limit (`429`), and actual network/provider failures now produce distinct actionable responses. `401` stops immediately without trying other model names. Other model attempts are deduplicated and bounded to a maximum 20-second provider budget.
- Auto-mode fallback now preserves the Gemini error if Ollama is unavailable or also fails. Streaming propagates provider errors to the same user-facing error classification.
- Regression test confirms a mocked `401` stops after one request, does not expose a key, and shows the actionable error for streamed and non-streamed requests. Full suite: 94 passed, 49 warnings, 41.40 seconds. Python compilation and frontend syntax check passed.
- Latest rerun after final message wording: 93 tests passed and one unrelated timing-sensitive mock WhatsApp CDP test failed because Chrome returned `loading`; it is not a Gemini test. The complete passing suite immediately before that rerun was 94 passed.
- User action still required: revoke the API key shared in chat, replace `GEMINI_API_KEY` in the local, gitignored `.env` with a new valid Google AI Studio Gemini key, confirm its project/API access and restrictions, then restart BHUMI. The key value was not displayed or changed by this fix.
- Files changed in this pass: `ai_providers.py`, `ai_gemini.py`, `tests/test_master_features.py`, and `FINAL_REPORT.md`.

### Follow-up: 429 After Key Update

- New local log entries at 23:57 show HTTP 429 responses. The configured key is present in `.env`, but the active Python BHUMI process started at 23:51 and `.env` was modified at 23:55:46. The running process therefore predates the new key and must be fully restarted before it can load that key.
- The provider previously tried additional model names after HTTP 429, generating avoidable requests during rate limiting. It now stops after the first 429, honors a numeric `Retry-After` header when present in its diagnostic, and explains that a replacement key within the same Google project may share the same quota.
- Regression tests for 429 fast-fail and 401 handling passed (2 tests); Python compilation passed. The app process was not stopped or restarted automatically.
- User action: fully stop the existing BHUMI server and start it again. If HTTP 429 remains after restart, check the Google AI Studio project's model-specific request/token quota or reset window; a new key does not itself increase exhausted project quota.

## Security Improvements

- Sensitive startup permissions are no longer granted automatically.
- API access remains localhost-bound by default.
- Optional API-token middleware remains supported.
- WebSocket Origin and optional token checks were added.
- Unknown WhatsApp recipients require confirmation.
- Duplicate sends are bounded.
- API and browser secrets remain excluded by `.gitignore`.
- Secret values are Fernet-encrypted in SQLite when configured to use encrypted settings.
- Command/conversation logs continue to use secret redaction.
- External message/web content remains isolated through the existing prompt/data markers; live prompt-injection security depends on provider behavior.

## Remaining Security and Privacy Limitations

- Browser profiles, databases, cookies, and credentials must never be committed.
- A generated local encryption key is stored beside the database; protect the Windows user account and data directory.
- If `BHUMI_API_TOKEN` is empty, API/WebSocket access relies on localhost binding and Origin policy.
- CDP and WhatsApp browser automation inherit the authenticated browser session; session loss requires re-login.
- Live web research and cloud-provider safety depend on provider availability and external network access.

## Windows Installation and Startup

```powershell
cd "D:\Pragramming\Projects\Nova AI"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python run.py --web
```

Open `http://127.0.0.1:8000`.

Desktop companion:

```powershell
python run.py --companion
```

CLI/text assistant mode:

```powershell
python run.py --cli
```
