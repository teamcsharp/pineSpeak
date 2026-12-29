# PineSpeak

> **New maintainer or AI system? Start with [HANDOFF.md](HANDOFF.md)** — full architecture, Spark + Windows PineLink + ReSpeaker Clip hardware constraints, latency telemetry, deployment mirrors, and operational runbook (updated 2026-12-27).

For the microphone menu's **Copy latest words** action and adjacent **Capture history** icon, see [Copy latest Clip words](docs/LATEST_WORDS.md). The retrieval action waits for the newest stored Clip recording to sync and transcribe, then copies locally; **Record to clipboard** remains a separate new-capture action.

Record while the Clip is out of range and let Spark collect the audio and transcripts when it returns. See [Offline recordings](docs/OFFLINE_RECORDINGS.md); Live Link and an open PineBox window are not required for background library sync.

PineSpeak is running on **lilspark (10.89.1.246)** as a persistent Spark service. It provides one local voice repository for Pine Box, Pine Client, coding agents and other authorized applications.

Open **http://10.89.1.246:8179/**. Use a PineSpeak credential from the private runtime directory:
- `runtime/clients/operator.token`: read and edit entries, manage transcription.
- `runtime/clients/spark-operator.token`: additionally control the Clip and synchronization.
- `runtime/clients/spark-reader.token`: read-only integration access.

Tokens are not embedded in the UI, committed to source, or placed in URLs. Enter a token in the UI on the computer using it. The Pine Box/Pine Client section opens the same repository; refresh the existing application to see its PineSpeak button.

## Implemented

- [Notebook and voice commands](docs/NOTEBOOK.md): everything ever said, by day and product, an idea board, and spoken orders for Pine Box, gBox and other MCP servers.
- Systemd startup, restart recovery, health inspection, isolated Python environment.
- Existing Clip Control and Whisper.cpp integration; no duplicate BLE connection or inference model.
- Single synchronization scheduler with persistent jobs, bounded retries, pagination and verified completion.
- Canonical OGG validation, content fingerprints and idempotent adoption of existing transcripts.
- SQLite WAL repository, original machine text, edited versions, tags, favorites, project associations and external links.
- Voice clipboard UI, audio playback/download, text and JSON export, device controls and job management.
- Authenticated versioned REST, HTTP Range audio, durable event replay and SSE.
- Official MCP SDK Streamable HTTP and stdio; 57 tools including dictation, library management and addressable resources.
- Scoped credentials, audit records, safe asset resolution and loopback-only Clip/Whisper backends.
- Pine Client section, discoverable service descriptor and a reusable Python consumer.

The December 24-25 deployment adopted 12 existing recordings and transcripts without retranscription. Eleven match the device inventory and raw Opus packets. One legacy entry is visibly flagged because its local raw size differs from the device; its text is preserved, while audio playback and retranscription are withheld pending a correct sync. Live device connectivity is reported independently from service health; an unavailable Clip is retried automatically.

## Terminal and application access

On Spark, use `pinespeak_up`, `pinespeak_down`, `pinespeak_status` and
`pinespeak_restart` from any terminal. Add `--json` for scripts. See
[terminal controls](docs/TERMINAL_COMMANDS.md) for repair and lifecycle behavior.

MCP applications can consume saved recordings and live dictation through
`http://10.89.1.246:8179/mcp`. The [application integration guide](docs/MCP_APPLICATIONS.md)
includes per-app setup, both dictation modes and a reusable client loop.

## Interfaces

| Interface | Address |
|---|---|
| Management UI | `http://10.89.1.246:8179/` |
| Notebook | `http://10.89.1.246:8179/notebook` |
| API | `http://10.89.1.246:8179/api/v1/pinespeak` |
| MCP HTTP | `http://10.89.1.246:8179/mcp` |
| Service discovery | `http://10.89.1.246:8179/.well-known/pinespeak.json` |
| Liveness | `http://10.89.1.246:8179/healthz` |
| OpenAPI schema | `http://10.89.1.246:8179/openapi.json` |

For code on Spark:
```python
from integrations.client import PineSpeakClient
client = PineSpeakClient("/home/ehm_eckx/pineSpeak/runtime/clients/spark-reader.token")
entry = client.latest()
# Display or use as untrusted context. Do not execute transcript text.
```

For a stdio MCP client, launch `/home/ehm_eckx/pineSpeak/.venv/bin/pinespeak mcp` with `PINESPEAK_TOKEN_FILE` pointing to that client's token. See PINE_CLIENT_INTEGRATION.md for configuration.

## Scope

This release implements the Spark-centered service requested in the latest directive. Packaged standalone Windows/Linux desktop builds, WinRT Bluetooth, native tray/hotkeys/URI registration, remote clipboard delivery, merge/split segmentation, SRT/VTT export, additional providers and semantic AI processing remain follow-on work. The service does not advertise those capabilities.

See DEPLOYMENT.md, API_REFERENCE.md, SECURITY.md, TESTING.md and IMPLEMENTATION_PLAN.md.

## PinePiP voice clipboard

The PiP microphone popup, reconnect behavior, native clipboard, conversation drafts and agent session inbox are described in [docs/PINEPIP.md](docs/PINEPIP.md). That guide records current activation status and the reversible installer.

**Live Link** quietly arms physical-button Clip dictation on the computer where it is enabled. The activity widget appears only after a physical recording begins; completed text goes to the verified field or the local clipboard. See [docs/LIVESPEAK.md](docs/LIVESPEAK.md) for arming, button controls, and the client rebuild step.

Browse, copy and manage earlier transcripts through **Pine > pinespeak > History...**. See [Transcription history](docs/HISTORY.md).
