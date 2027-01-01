# PineLink — Local Windows Service for PineSpeak & PineBox

**PineLink** (`pineLink`) is a standalone, low-level Windows background service (`http://127.0.0.1:8189`) that connects your local Windows PC directly to the Spark PineSpeak server and your Clip pendant — working both **outside PineBox** and **seamlessly with PineBox Desktop**.

## What It Does
- **Always-Warm Local Transcription Engine (24/7)**: Keeps Handy's local **Parakeet V3** ONNX model pre-warmed in RAM so transcription starts immediately with **0 ms** model reload lag across PineBox reloads (`F5`) or restarts. Automatically races Spark GPU Whisper at `0 ms`.
- **Pine-Tree System Tray Icon (by the Windows Clock)**: Native Windows tray app (`PineLinkTray.exe`) displaying live service status (emerald green = Parakeet V3 ready, amber = warming/fallback, gray/red = stopped). Left-click opens or focuses PineNote by default. Choose **Left-click opens > PineNote / Clipboard history** from the right-click menu to change it; your explicit choice is saved for this Windows user and survives updates. History remains available through **Clipboard history > Open clipboard history...**, alongside recent transcripts, quick Copy, Sync Now, Live Link control, and service Start/Restart/Stop/Logs/Reinstall management.
- **Works Outside PineBox**: Any Windows app, script, MCP client, or terminal can talk to `http://127.0.0.1:8189` or run the `pinelink` CLI (`pinelink status`, `pinelink transcribe <file>`, `pinelink history`, `pinelink sync`, `pinelink watch`).
- **Low-Level Windows Pendant Dictation**: When PineBox Desktop is closed, PineLink uses native Win32 APIs (`GetLastInputInfo`, `CF_UNICODETEXT` clipboard, compiled `SendInput` daemon) to keep Live Link armed on the active PC and paste pendant transcripts directly into any Windows text field.
- **Seamless PineBox Handoff**: When PineBox Desktop is open, PineBox delegates local ASR directly to PineLink (no duplicate Python/ONNX process) while owning the Clipboard History popup UI.

## Install on Any Windows PC
```powershell
powershell -ExecutionPolicy Bypass -File "\\10.89.1.246\ehm_eckx\pineSpeak\pinelink\windows\install-pinelink.ps1"
```
(Add `-SystemService` from an Administrator PowerShell to also install a Windows SCM service visible in `services.msc`.)

## Local HTTP & SSE API (`http://127.0.0.1:8189`)
- `GET /health` — Fast readiness & active model probe
- `GET /status` — Full local ASR, Spark, Clip, and Live Link status
- `GET /models` — Discovered local models and ONNX execution providers
- `GET /events` — Server-Sent Events (SSE) stream of live pendant & transcription events
- `POST /transcribe` — Transcribe local audio (`{"file_path":"..."}`, `{"audio_b64":"..."}`, or raw audio bytes)
- `GET /history?limit=30&offset=0&q=` — Query Spark PineSpeak transcript history
- `POST /history/{id}/copy` / `POST /history/{id}/insert` / `POST /history/{id}/tags` / `POST /history/{id}/delete`
- `POST /sync` — Trigger fast Page-1 Clip sync + local transcription
- `POST /live-link/enable` / `POST /live-link/disable` / `POST /live-link/claim`
- `POST /insert` (`{"text":"..."}`) / `POST /clipboard` (`{"text":"..."}`)
