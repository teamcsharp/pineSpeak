# PineSpeak & PineLink — Full Project Handoff

> **Snapshot date:** 2026-12-27  
> **Repository:** `https://github.com/teamcsharp/pineSpeak` (`main`)  
> **Previous handoff:** [docs/ENGINEERING_HANDOFF_2026-12-26.md](docs/ENGINEERING_HANDOFF_2026-12-26.md) (historical context & separate GBox video notes)

This document is the complete operational and architectural guide to the **PineSpeak / PineLink / PinePendant (ReSpeaker Clip) / Pine Box Desktop** dictation stack so the next engineer or AI system can hit the ground running without repeating hardware, networking, or Windows deployment discoveries.

---

## 1. What This Project Is

The user wears a **ReSpeaker Clip pendant** (`Clip B1FB`) day-to-day across multiple rooms and Windows PCs, using it as a rapid hands-free dictation device and voice "macro pad":

1. **Press & hold the Clip button (or pause to auto-stop)** → Speak → Audio syncs to **Spark** (`lilspark`, `10.89.1.246`) → Transcribed via Spark's GPU (`whisper.cpp` CUDA `large-v3-turbo`) or raced against local Windows **Handy Parakeet V3** ONNX (`PineLink`) → Automatically formatted as clean dialogue and inserted into the active Windows text field (or clipboard fallback) on whichever PC the user walked up to.
2. **Double-tap the Clip button while idle** → Instantly toggles Pine Box Desktop's **`Clipboard history`** popup attached directly above the **`PINESPEAK / LIVE LINK`** activity pill on the active Windows PC (with search, auto-tagging bubbles, click-to-insert, copy, audio playback, reveal-in-Explorer, and delete).
3. **Walk out of range & return home** → Offline recordings stored on Clip SD/flash are automatically detected, synced (over BLE, so the button keeps working), transcribed, and surfaced in History & Library.
4. **3D Latency Profiler** → Live Three.js HTC-styled flowchart & stage-by-stage timing tables at `http://127.0.0.1:8189/profiler` tracking every millisecond from Clip button release → sync → OGG import → ASR → event delivery → Win32 focus probe → Ctrl+V paste.
5. **Desk Nabu Voice PE Double-Press Dictation Mode (`home_assistant_voice_09f8a8`):**
   - **Triple-press** it (or press the pendant once, firmware 1.0.5) → opens the Notebook on the active PC.
   - **Double-press** the Nabu center button → toggles **Assistant Mode ↔ PineLink Dictation Mode** (announces mode, lights LED ring PineLink emerald green, exposes `switch.nabu_dictation_mode` in Home Assistant).
   - **Single-press → speak → pause (doubled dead-air tolerance: `~2.5 s`, `60 s` max)** OR **press the button a 2nd time** to skip silence wait (`0 ms`) and flush straight into Whisper → PineSpeak → **35 ms** PineLink pickup → active Windows PC text-box injection + Dictation History (`Nabu dictation`) + 3D Profiler!
6. **Double-Click Word Spelling Learning (Personal Vocabulary):**
   - Nabu speech is transcribed by `stt.pinespeak_gpu` (`integrations/ha_spark_agent_conversation/stt.py`) → `POST /api/v1/pinespeak/dictations/transcribe` → Spark GPU `large-v3-turbo`, starting early at each 0.4 s pause. The old CPU `stt.faster_whisper` (`base-int8`, 11–14 s per dictation on a busy Spark) is only the fallback. The entity switches pipelines that used it on load; to undo, pick faster-whisper in each Home Assistant voice assistant and remove `Platform.STT` from `__init__.py`.
   - Double-click any word inside **Clipboard history** (e.g. `Naboo`), type the right spelling (`Nabu`), press **Enter** → updates existing history entries immediately, preserves revisions & re-applies auto-tags, feeds learned terms into Spark Whisper's `prompt`, and applies case-aware whole-word replacement across all future dictations (Nabu, Clip, Live Link, Quick Clipboard, local Parakeet V3).
7. **Cross-app & Agent Access** → Versioned REST API + Streamable HTTP & stdio **MCP Server** (`49+` tools) + owner-bound agent draft inboxes + standalone `pinelink` Windows CLI/HTTP/SSE service.

---

## 2. System Architecture & Data Flow

```mermaid
flowchart TB
    subgraph Hardware["Wearable Hardware"]
        Clip["ReSpeaker Clip B1FB (nRF5340, fw v1.0.5)<br/>BLE MAC F9:6B:1C:0B:81:12<br/>5 GHz Wi-Fi: TacoNet (saved in flash, OFF in IDLE)"]
    end

    subgraph Spark["Spark Server — lilspark (ARM64 Linux, 10.89.1.246)"]
        RC["respeaker.service (:5000)<br/>Sole BLE owner (LE 1M, MTU 510)<br/>+ UDP 0.0.0.0:8089 5 GHz Wi-Fi Bridge<br/>+ pinespeak_button_events.py + pinespeak_rtc.py"]
        WH["whisper.service (127.0.0.1:8178)<br/>whisper.cpp CUDA<br/>ggml-large-v3-turbo.bin"]
        PS["pinespeak.service (0.0.0.0:8179)<br/>FastAPI + Worker + ButtonLink + LiveLink<br/>+ MCP Server (/mcp) + SQLite WAL (v7)"]
        SA["spark-agent / PineBox Server (:8096)<br/>Docker container mounting /home/ehm_eckx/pinevoice-stack/spark-agent<br/>pinebox_pinespeak.py bridge"]
    end

    subgraph Windows["Each Windows PC (e.g. Desktop / Living Room PC)"]
        PL["PineLink Service (127.0.0.1:8189)<br/>Scheduled Task: PineLink (pythonw.exe)<br/>Always-warm Handy Parakeet V3 ONNX<br/>+ 3D Profiler UI (/profiler)<br/>+ 1-Click PC-to-Clip 5G Wi-Fi Auto-Link<br/>+ Win32 fallback dictation when PineBox closed"]
        TRAY["PineLinkTray.exe (Session 1)<br/>Native C# WinForms pine-tree icon by clock<br/>Manual-only menu/history (NEVER hijacks double-tap)"]
        PB["Pine Box Desktop (Electron, Session 1)<br/>Scheduled Task: PineBoxDesktopLaunch<br/>Owns PINESPEAK / LIVE LINK pill +<br/>attached Clipboard history popup + Sidebar/Manager<br/>+ Compiled C# live-input daemon (UIA + Ctrl+V)"]
    end

    Clip <-->|"BLE LE 1M (commands, audio, button events)"| RC
    Clip -.->|"5 GHz LAN UDP :8089 (manual only)"| RC
    RC <-->|"HTTP loopback :5000"| PS
    PS <-->|"HTTP loopback :8178"| WH
    PS <-->|"Direct fast-path :8179 (Bearer token)"| PL
    PS <-->|"Direct fast-path :8179 (or via :8096 bridge)"| PB
    PS <-->|"Authenticated bridge"| SA
    PL <-->|"Local HTTP + SSE /events"| TRAY
    PL <-->|"Local HTTP :8189 (delegated ASR & events)"| PB
```

### Hosts, Services, Ports & Paths

| Component | Host | Address / Port | Runtime Location / Launcher |
|---|---|---|---|
| **ReSpeaker Clip Control** | Spark (`10.89.1.246`) | `http://127.0.0.1:5000` + UDP `0.0.0.0:8089` | `respeaker.service` → `/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests/tools/clip-web.py` |
| **Whisper.cpp CUDA ASR** | Spark (`10.89.1.246`) | `http://127.0.0.1:8178` | `whisper.service` → `/home/ehm_eckx/services/whisper.cpp/build/bin/whisper-server` (`ggml-large-v3-turbo.bin`) |
| **PineSpeak Core Service** | Spark (`10.89.1.246`) | `http://10.89.1.246:8179` (UI, REST, `/mcp`, `/healthz`) | `pinespeak.service` → `/home/ehm_eckx/pineSpeak/.venv/bin/pinespeak serve --host 0.0.0.0 --port 8179` |
| **PineSpeak SQLite DB** | Spark (`10.89.1.246`) | Local filesystem only (**never open via SMB**) | `/home/ehm_eckx/pineSpeak/data/pinespeak.sqlite3` (WAL, schema `user_version = 7`) |
| **PineBox / Spark-Agent** | Spark (`10.89.1.246`) | `http://10.89.1.246:8096` | Docker container `spark-agent`, mounts `/home/ehm_eckx/pinevoice-stack/spark-agent` |
| **PineLink Windows Service** | Windows PC | `http://127.0.0.1:8189` (`/health`, `/status`, `/profiler`, `/events`) | Scheduled Task `PineLink` → `%LOCALAPPDATA%\PineLink\pinelink_service.py` |
| **PineLink Tray Icon** | Windows PC (Session 1) | Connects to `http://127.0.0.1:8189/events` | Spawned by `PineLink` → `%LOCALAPPDATA%\PineLink\PineLinkTray.exe` |
| **Pine Box Desktop** | Windows PC (Session 1) | Electron desktop app | Scheduled Task `PineBoxDesktopLaunch` → `%LOCALAPPDATA%\PineBoxDesktop\runner\node_modules\electron\dist\electron.exe .` |

---

## 3. Repository Layout & File Map

Everything needed to run or reproduce the Spark + Windows + ReSpeaker Clip stack lives in this repo (`https://github.com/teamcsharp/pineSpeak`):

### Core Spark Service (`pinespeak/`)
| File | Responsibility |
|---|---|
| `pinespeak/api.py` | FastAPI app (`BASE = /api/v1/pinespeak`), scoped auth, recordings, history, tags, button-link, live-link, `/gestures`, `/wifi/*`, `/local-asr/*`, `/profiler/*`, destinations/inboxes, mounted MCP HTTP app |
| `pinespeak/worker.py` | Single background scheduler: Clip presence monitor, paginated discovery, sync jobs (BLE), OGG validation/import, Whisper CUDA / Local ASR parallel race orchestration |
| `pinespeak/button_link.py` | Physical button lease manager, gesture stream (`/gestures`), passive `history-wake/poll`, multi-PC active-PC `claim`, auto-rearm, silence pause-to-stop |
| `pinespeak/nabu_dictation.py` | `ExternalDictationRouter`: persists Nabu dictation mode (`assistant`/`dictation`), ingests formatted + vocab-corrected Nabu dictations into history & 3D Profiler, and routes atomically to the active Windows PC |
| `pinespeak/live_link.py` | Real-time RTC (`AT+RTC`) streaming capture lease manager (mutually exclusive with physical recording) |
| `pinespeak/store.py` | SQLite WAL store (`user_version = 7`): `recordings`, `sessions`, `jobs`, `revisions`, `events`, `audit`, `destinations`, `deliveries`, `library_metadata`, `dictation_traces`, saved tag rules + auto-tagging |
| `pinespeak/adapters.py` | HTTP clients for `respeaker.service` (`:5000`) and `whisper.service` (`:8178`) |
| `pinespeak/media.py` | Raw Opus → canonical OGG validation, duration/digest fingerprinting, transcript adoption |
| `pinespeak/away.py` | Tracks confirmed disconnect/reconnect epochs and labels `While away` recordings |
| `pinespeak/extraction.py` | "Copy latest words" wait-for-newest-recording sync+transcribe pipeline |
| `pinespeak/auth.py` | Scoped Bearer token middleware (`read`, `write`, `device`) reading `runtime/clients.json` |
| `pinespeak/mcp_server.py` | Official MCP SDK server (Streamable HTTP `/mcp` + stdio `pinespeak mcp`, 49+ tools) |
| `pinespeak/service_control.py` | `pinespeak_up`, `pinespeak_down`, `pinespeak_status`, `pinespeak_restart` CLI logic |
| `pinespeak/static/index.html` | Browser management UI at `http://10.89.1.246:8179/` |

### Windows Standalone Service (`pinelink/`)
| File | Responsibility |
|---|---|
| `pinelink/pinelink_service.py` | Local Windows HTTP/SSE daemon (`127.0.0.1:8189`): always-warm Handy Parakeet V3 ONNX worker, direct Spark `:8179` fast-path, `GetLastInputInfo` walk-up PC detection, fallback Win32 dictation when PineBox is closed, `GET /wifi/pc-network` & `POST /wifi/auto-join` (in-memory Windows Wi-Fi key read via `netsh wlan`), `/profiler` API |
| `pinelink/profiler.html` | Interactive **3D Three.js HTC-style Latency Profiler** UI (`http://127.0.0.1:8189/profiler`) with live flow graph, bottleneck highlighting, Wi-Fi 5G 1-click setup panel, and per-dictation telemetry tables |
| `pinelink/windows/PineLinkTray.cs` | Native C# 5.0 (.NET Framework 4.x `csc.exe`) pine-tree tray icon & manual History/Wi-Fi/Profiler menu (`PineLinkTray.exe`). Connects to `/events` (NOT `?client=tray-overlay`), keeping `native_history_overlay: false` |
| `pinelink/windows/install-pinelink.ps1` | Idempotent Windows installer: copies files to `%LOCALAPPDATA%\PineLink`, compiles `PineLinkTray.exe`, configures `config.json` (`utf-8-sig`), registers `PineLink` Scheduled Task (plus optional `-SystemService` SCM host) |
| `pinelink/local_ble.py` | Experimental local Windows BLE bridge helpers (note: Clip hardware supports only 1 BLE bond at a time; Spark owns the active bond) |
| `pinelink/pinelink_cli.py` & `pinelink.cmd` | Command-line client (`pinelink status`, `history`, `sync`, `transcribe`, `watch`) |

### Desktop, Bridge & ReSpeaker Clip Integrations (`integrations/`)
| File | Responsibility |
|---|---|
| `integrations/pinespeak-live-link.cjs` | Pine Box Desktop (Electron main process) Live Link controller, compiled `pinespeak-live-input.cs` persistent Win32 daemon (`--daemon` stdin/stdout JSON), `formatDialogue()` clean prose formatter, direct Spark/PineLink fast-path, `onHistory` toggling the attached `Clipboard history` widget |
| `integrations/pinespeak-activity.html` & `pinespeak-activity-preload.cjs` | The frameless Electron **`PINESPEAK / LIVE LINK`** activity pill and the attached **`Clipboard history`** popup (search bar, `+ Tag` bubbles, right-click tag menu, compact card layout, click-to-insert, copy, play audio, open in Explorer, delete, sync/reload, reliable X dismissal) |
| `integrations/pinespeak-live-input.cs` | C# 5.0 Win32 helper compiled on-demand by Electron into `%APPDATA%\...\pinespeak-native\live-input-<hash>.exe`: UIAutomation focus probe, `CF_UNICODETEXT` clipboard write + verification, single fast `Ctrl+V` `SendInput` |
| `integrations/pinespeak-local-asr.cjs` & `integrations/pinespeak-local-asr.py` | Local Handy Parakeet V3 ONNX subprocess runner (low process priority, synthetic 220/660 Hz speech benchmark so CPU never falsely beats Spark GPU) |
| `integrations/pinespeak-pip.js`, `pinespeak-manager*`, `pinespeak-library.cjs`, `pinespeak-menu.cjs` | Pine Box Desktop sidebar (full-height left side), detached Manager window, PiP mic menu with 1-click PineLink install button, hover-to-activate/sync |
| `integrations/pinebox_pinespeak.py` | Server-side PineBox (`spark-agent`) authenticated FastAPI bridge |
| `integrations/pinespeak_button_events.py` | Live mirror of Spark's `/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests/tools/pinespeak_button_events.py` (`0.55 s` hardware double-tap debounce, strict `IDLE` button event journal) |
| `integrations/pinespeak_wifi_bridge.py` | Live mirror of Spark's `/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests/tools/pinespeak_wifi_bridge.py` (`0.0.0.0:8089` UDP `0x40` listener, CRC32-verified UDP session downloader, `/api/wifi/*`) |
| `integrations/clip_rtc_owner.py` | Live mirror of `pinespeak_rtc.py` (exclusive RTC audio stream owner in `clip-web.py`) |
| `integrations/respeaker_clip_sdk.patch` & `respeaker_clip_firmware.patch` | Exact `git diff` patches against upstream `Seeed-Studio/reSpeaker_Clip` capturing BLE Fast-Sync (`transfer.py`), serialized commands (`client.py`), `/api/wifi/*` + button events (`clip-web.py`), and custom idle double- and triple-tap firmware (`ble.c`, `button.c`, `clip_event.c`) |
| `integrations/ha_spark_agent_conversation/` | Home Assistant `spark_agent_conversation` custom component (`__init__.py`, `conversation.py`, `nabu_dictation.py`, `switch.py`) adding Nabu double-press dictation toggle, triple-press Notebook, emerald LED ring, doubled dead-air VAD, and 2nd-press immediate transcribe hook (deployed to `/home/ehm_eckx/pinevoice-stack/home-assistant/custom_components/spark_agent_conversation`) |

---

## 4. Hardware Realities & Hard-Won Constraints (Do Not Violate!)

### A. ReSpeaker Clip (`Clip B1FB`, MAC `F9:6B:1C:0B:81:12`, Firmware `v1.0.5`)
1. **Single BLE Bond Only (`CONFIG_BT_MAX_PAIRED=1`, `CONFIG_BT_MAX_CONN=1`):** The Clip can only bond and connect to **one** Bluetooth host at a time. Spark (`lilspark`) is the sole BLE owner via `respeaker.service`. Never open a second BLE connection from another daemon or PC while Spark holds the bond.
   **Two adapters on Spark (2026-12-28):** `hci0` built-in, `hci1` TP-Link UB500. The bond belongs to one adapter address, and bleak's default adapter is random between them, so `client.py` asks BlueZ which adapter holds the bond (`_pinespeak_adapter`). `AT+PAIR=reset` erases every recording on the Clip: never use it to move the bond.
   **Empty last segment (2026-12-28):** a recording stopped on a 3 s boundary lists a zero-byte last file that the Clip never sends. `transfer.py` accepts it when the byte totals match. A sync that makes no progress gets `QUICK_RETRIES` fast tries, then the normal backoff; it once retried every 2.6 s without end and kept the link busy.
2. **Do NOT Force `LE 2M` PHY on Spark:** Tested live via `hcitool cmd 0x08 0x0032` — at `-74` to `-84 dBm` through household walls, `LE 2M` drops the BLE link immediately (`Not connected`). Keep `LE 1M` PHY (510-byte MTU).
3. **Wi-Fi vs Recording Hardware RAM Sharing (`button.c:174-203`):**
   - The nRF5340 shares RAM between Wi-Fi and recording. Whenever Clip is in `WIFI_SYNC` (Wi-Fi ON), **physical recording is blocked by firmware** (`"Cannot Record / WiFi Is On"`) and **idle double-tap (`button.double_click`) is only emitted in `CLIP_STATE_IDLE`**.
   - **Therefore, Clip MUST stay in `IDLE` (Wi-Fi OFF, `AT+UDP=auto,0`) during everyday use!**
4. **How Hybrid Bluetooth + 5 GHz Wi-Fi Actually Works Today:**
   - **Short everyday dictations:** Stay in `IDLE` over BLE 100% of the time so hold-to-record and double-tap ALWAYS respond immediately. BLE Fast-Sync skips `AT+LIST=<sid>` when `start_file` is unset or `"0001.opus"`, saving ~1.0–1.5 s per clip.
   - **Large clips and backlogs (returning home) also use BLE, since 2026-12-28.** The old automatic Wi-Fi burst blocked double-tap and recording for ~20 s on arrival, and a multi-clip backlog never switched Wi-Fi off again (only the job that woke it could). BLE is slower (roughly 3-15 KB/s), but the button works throughout. `Worker.release_wifi` also switches off Wi-Fi left on by hand after ~20 s unused. Do not bring the burst back.
   - **Reconnecting:** while the Clip is away `worker.py` searches almost continuously (3 s between attempts).
   - **1-Click PC-to-Clip 5 GHz Auto-Link:** `POST http://127.0.0.1:8189/wifi/auto-join` reads the PC's currently connected Wi-Fi SSID and saved WPA2 key in memory via `netsh wlan show profile name="..." key=clear`, forwards it to Spark's `/api/v1/pinespeak/wifi/join`, saves it on Clip flash, and never persists, logs, or returns the password.

5. **Live sync: the recording arrives while it is being made (firmware `1.0.1`, 2026-12-27).**
   - The firmware closes a file every 3 s while it is being downloaded (`CONFIG_CLIP_AUDIO_SEGMENT_DURATION_SYNC=3`), records at 24 kbps, and ends a live transfer promptly after the last file. Stock 1.0.0 used 60 s files, so nothing was sent until recording stopped.
   - `integrations/pinespeak_live_sync.py` (in the Clip owner, `respeaker.service`) starts the download at `recording.started`. It hands the result to `/api/sync` only when the Clip's own final file count matches a gapless set. Otherwise the ordinary download runs and resumes from what arrived. The Clip keeps the full recording either way.
   - It only runs on firmware `>= 1.0.1`.
   - **Reflashing is over USB in the charging dock, not Bluetooth.** The dock is on the Windows PC. Send `AT+USB=on` over BLE and the Clip appears as `2886:0069` (COM11); `clip.dfu.exe --port COM11 --list` puts it into recovery (`2886:8069`, COM9); then `clip.dfu.exe --bootloader --port COM9 --timeout 60 <zip>`. Takes about 90 s and keeps the bond and recordings. Never use `--erase-settings` or `--erase-sd`.
   - Packages: `%LOCALAPPDATA%\PineSpeak\firmware-update\clip-live-sync-1.0.1-ota.zip` (current) and `clip-idle-history-production-ota.zip` (1.0.0, known-good fallback).
6. **Glyphy on the Clip's screen (firmware `1.0.3`).** `applications/clip/src/glyphy.c` draws the canonical face cell for cell from Quanta (`system/src/avatar/glyphy.js`) with Pine Box Radio's moods; do not restyle it. He listens during capture (mouth and side bars follow the voice), shows a random emotion when a recording ends, and shows tasks: Reading, Typed, History, Marked. On the idle screen he is the battery and fills up to the charge level; while syncing he leans in from the side and winks (this wakes a dark screen, but never covers a recording). Spark sends `AT+GLYPHY=reading|typed` in the background, only for a recording made in the last 2 minutes and only while the link is idle, so it never delays a transcription. Package: `clip-glyphy-1.0.3-ota.zip`; `clip-glyphy-1.0.2-ota.zip` is the version before it.

   **PineLink updates itself through Pine Box (2026-12-28).** `PineLinkUpdater` in `pinespeak-live-link.cjs` checks 20 s after Pine Box starts and every 5 min. If the files on the Spark share (or Pine Box's own bundle) differ from `%LOCALAPPDATA%\PineLink`, it stages them and runs `install-pinelink.ps1`, never during a capture or while History is open. If PineLink does not answer afterwards, it reinstalls the previous files and gives that version up after two failures. It never installs PineLink on a PC that lacks it; that stays the Install button. A new PineLink file must be added to `PINELINK_FILES` and `bin/pinespeak_deploy_sync`. Results are in the live-link diagnostics (`pinelink_updated`, `pinelink_update_failed`). So pushing to `main` is enough: do not copy PineLink files by hand.

   **Project icons in Clipboard History (2026-12-28).** `PROJECTS` in `pinespeak-live-link.cjs` holds the words that select a project; `PROJECTS` in `pinespeak-activity.html` holds its name and embedded 64 px icon under the same id (`tests/test_project_icons.cjs` keeps them in step). An entry belongs to a project when its words or its tags name it. Clicking an icon sends the query `project:<id>`, which Pine Box resolves itself because the server's word search cannot match several spellings. The bubble receives project ids only, never the transcript. The right-click menu offers every product as a drifting icon strip. Products whose names are ordinary words (pattern `null`) match only by tag.

### B. User UI & Double-Tap Contract
- **Hardware double-tap MUST open ONLY Pine Box Desktop's original `Clipboard history` popup attached directly above the `PINESPEAK / LIVE LINK` activity pill (`pinespeak-activity.html`).**
- **Do NOT re-enable `PineLinkTray.exe`'s automatic double-tap WinForms popup** (`?client=tray-overlay`). `GET http://127.0.0.1:8189/health` must report `"native_history_overlay": false`. The tray's own window is strictly manual (left-click the pine tree icon by the clock).
- **Nabu dictation bubble:** the same activity pill shows Listening, Transcribing, Inserting and Text inserted. Path: Home Assistant `report_activity` → `POST /nabu/activity` → `/dictations/poll` (active PC only) → PineLink `/events` (`nabu.activity`) → `widget.showNabu`. Its close button hides that dictation only and never turns off Live Link.
- **`auto_walkup_rtc` defaults to `false` (opt-in)** in `pinelink_service.py` so PineLink does not steal the Clip lease or fight PineBox for double-tap history.
- **Formatting inserted text:** `formatDialogue()` in `pinespeak-live-link.cjs` cleans stray mid-sentence newlines/gaps, fixes capitalization, spacing around punctuation, and standalone `I`/`I'm`/`I've`/`I'll`/`I'd`.
- **Never leave Pine Box Desktop closed:** After any edit or restart on Windows, verify `electron.exe` is running in **Session 1** with `MainWindowHandle != 0`.

### C. Local Parakeet V3 vs Spark GPU Whisper Racing
- Spark GPU (`whisper.cpp` CUDA `ggml-large-v3-turbo.bin`) transcribes a 2–24 s clip in **~0.3–1.5 s** (`~35–65 ms` per audio second).
- Local Windows Handy Parakeet V3 ONNX (`%APPDATA%\com.pais.handy\models\parakeet-tdt-0.6b-v3-int8`) on `CPUExecutionProvider` benchmarks at **~583 ms/audio-sec** (measured using a realistic synthetic 220/660 Hz tone in `pinespeak-local-asr.py`, replacing an earlier `np.zeros` silence warmup that falsely reported `0.1 ms/s`).
- Spark's `LocalAsrCoordinator` gates parallel racing using measured `ms_per_audio_sec`: CPU-only PCs defer immediately to Spark GPU (`large-v3-turbo`), while any PC with GPU ONNX acceleration (CUDA/DirectML) wins locally automatically.

---

## 5. Measured Latency Baseline & High-Impact Next Optimizations

From live `dictation_traces` (SQLite schema v7, 145 active recordings / 151 traces on 2026-12-27):

| Stage | Short Clip (3–4 s, ~15–22 KB) | Medium Clip (23–24 s, ~92–97 KB raw Opus) | Notes |
|---|---|---|---|
| **BLE Transfer (`LE 1M`)** | `4.2 – 7.0 s` | `22 – 36 s` | **#1 bottleneck** (~2.5–4 KB/s through walls on `LE 1M`) |
| **OGG Import & Validation** | `0.17 – 0.41 s` | `0.39 – 0.48 s` | Fast, local on Spark |
| **Spark GPU ASR (`large-v3-turbo`)** | `0.31 – 0.51 s` | `0.94 – 1.48 s` | Already sub-second for short clips! |
| **Event Delivery (Spark → PC)** | `~0.02 – 0.06 s` | `~0.02 – 0.05 s` | Direct `:8179` fast-path + 50 ms polling |
| **Win32 Probe + Ctrl+V Paste** | `0.13 – 0.31 s` | `0.13 – 0.18 s` | Persistent compiled C# daemon (`live-input.exe --daemon`) |

The BLE row above predates live sync (section 4.A.5). Replace it once enough 1.0.1 recordings have been measured.

### Remaining Future Hardware / Firmware Opportunities (Optional)

1. **True Sub-Second (`< 1 s`) Everyday Clip Pendant Dictation:**
   - Note: The **desk Nabu Voice PE** ALREADY achieves sub-second (`~0.35–0.50 s`) dictation over Wi-Fi via 2nd-press immediate transcribe!
   - For the **wearable ReSpeaker Clip** over BLE (`LE 1M`, ~3 KB/s through walls), breaking past the `~3–7 s` BLE floor on short clips requires either:
     - **(a) Live Audio Streaming During Speech (`AT+RTC`):** Audio arrives during speech (`~0 ms` post-speech transfer); scaffolding exists in `pinespeak/live_link.py`, `integrations/clip_rtc_owner.py`, and `pinelink/pinelink_service.py` (`auto_walkup_rtc`).
     - **(b) Lower Opus bitrate:** done at 24 kbps in firmware 1.0.1. On 14 recordings (586 words) 24 kbps changed 4 words and 16 kbps changed 11, so do not go lower.
2. **Windows GPU ONNX Acceleration (`onnxruntime-directml`):**
   - Installing `onnxruntime-directml` in `%LOCALAPPDATA%\PineLink\vendor` lets Handy Parakeet V3 run on Windows GPUs (`~30–60 ms/audio-sec`) instead of `CPUExecutionProvider` (`~316–583 ms/audio-sec`).

*(Already completed from earlier optimization backlog: fresh long-clip `>= 22 s` 5 GHz Wi-Fi burst detection via `dictation_traces`, earliest `sync_started_at` preservation in `trace_upsert`, `format_dialogue()` on Nabu ingest, and automatic `pinebox_pinespeak.py` + `ha_spark_agent_conversation` deploy mirroring!)*

---

## 6. Key API Endpoints

### Spark PineSpeak (`http://10.89.1.246:8179`)
*All `/api/v1/pinespeak/*` routes require `Authorization: Bearer <token>` from `runtime/clients/*.token`.*

- **Discovery & Health:** `GET /healthz`, `GET /.well-known/pinespeak.json`, `GET /openapi.json`, `GET /api/v1/pinespeak/status`
- **Library & History:** `GET /api/v1/pinespeak/history`, `GET /api/v1/pinespeak/history/{id}`, `POST /api/v1/pinespeak/history/{id}/delete`, `POST /api/v1/pinespeak/history/{id}/tags`, `GET/POST /api/v1/pinespeak/tags`, `GET /api/v1/pinespeak/recordings/{id}/content`, `PATCH /api/v1/pinespeak/recordings/{id}`
- **Sync & Jobs:** `POST /api/v1/pinespeak/sync`, `POST /api/v1/pinespeak/jobs/transcribe`, `GET /api/v1/pinespeak/jobs`
- **Physical Button Link & Multi-PC Routing:** `GET /api/v1/pinespeak/button-link`, `GET /api/v1/pinespeak/gestures?after=N`, `POST /api/v1/pinespeak/button-link/start`, `POST /api/v1/pinespeak/button-link/{id}/heartbeat`, `POST /api/v1/pinespeak/button-link/{id}/stop`, `GET /api/v1/pinespeak/button-link/{id}/events`, `POST /api/v1/pinespeak/button-link/claim`, `POST /api/v1/pinespeak/button-link/history-wake/poll`
- **5 GHz Wi-Fi Bridge Proxy:** `GET /api/v1/pinespeak/wifi/status`, `POST /api/v1/pinespeak/wifi/scan`, `POST /api/v1/pinespeak/wifi/join`, `POST /api/v1/pinespeak/wifi/wake`, `POST /api/v1/pinespeak/wifi/off`
- **Nabu Dictation Mode & Active-PC Routing:** `GET /api/v1/pinespeak/nabu/status`, `POST /api/v1/pinespeak/nabu/mode`, `POST /api/v1/pinespeak/dictations/ingest`, `POST /api/v1/pinespeak/dictations/poll`
- **Learned Vocabulary / Word Corrections:** `GET /api/v1/pinespeak/vocabulary/corrections`, `POST /api/v1/pinespeak/vocabulary/corrections`, `DELETE /api/v1/pinespeak/vocabulary/corrections/{wrong}`
- **Local ASR Coordinator:** `POST /api/v1/pinespeak/local-asr/register`, `/poll`, `/submit`
- **3D Profiler Telemetry:** `GET /api/v1/pinespeak/profiler/traces?limit=40`, `POST /api/v1/pinespeak/profiler/delivery`
- **MCP Streamable HTTP:** `POST/GET /mcp`

### Windows PineLink Service (`http://127.0.0.1:8189`, localhost-only)
- `GET /health`, `GET /status`, `GET /models`, `GET /events` (SSE), `GET /profiler` (3D UI), `GET /profiler/traces`
- `POST /transcribe`, `GET /history`, `POST /history/{id}/{copy|insert|tags|delete}`, `POST /sync`, `POST /insert`, `POST /clipboard`
- `POST /live-link/{enable|disable|claim}`
- `GET /wifi/status`, `GET /wifi/pc-network` (non-secret SSID list), `POST /wifi/auto-join`, `POST /wifi/scan`, `POST /wifi/join`, `POST /wifi/wake`, `POST /wifi/off`

---

## 7. Operational Runbook & Deployment Gotchas

### Spark Service Commands
```bash
# Status & lifecycle (never casually pass --force during active recording)
ssh ehm_eckx@10.89.1.246 pinespeak_status --json
ssh ehm_eckx@10.89.1.246 pinespeak_restart
ssh ehm_eckx@10.89.1.246 sudo systemctl restart respeaker.service

# Live logs
ssh ehm_eckx@10.89.1.246 "journalctl -u pinespeak.service -u respeaker.service -n 80 --no-pager"

# Quick Clip status & Wi-Fi state
ssh ehm_eckx@10.89.1.246 "curl -s http://127.0.0.1:5000/api/status; echo; curl -s http://127.0.0.1:5000/api/wifi/status; echo"
```

### Running the Test Suites (on Spark)
```bash
cd /home/ehm_eckx/pineSpeak
.venv/bin/python -m pytest -q
node --test tests/test_live_link.cjs tests/pinespeak-library.test.cjs tests/pinespeak-manager.test.cjs
```
*(Always invoke `.venv/bin/python -m pytest` rather than bare `.venv/bin/pytest` so the repository root is on `sys.path` for `from integrations...` tests.)*

### Deploying PineSpeak Desktop / PineLink Updates on Windows (CRITICAL GOTCHAS!)

0. **Local Windows Git Workflow (Auto-Sync to Spark + GitHub):**
   - Do **NOT** add `\\10.89.1.246\ehm_eckx\pineSpeak` directly to GitHub Desktop (SMB `git status -uall` stalls Samba). Instead, use the local Windows clone **`C:\_tools\pineSpeak`** (or run `scripts/setup-local-spark-push.ps1` on any new Windows clone).
   - **Two-layer automatic Spark sync:**
     1. **Instant push hook (`.git/hooks/pre-push` on local clone → `spark` remote):** Whenever you push `main` to `origin` in GitHub Desktop on LAN, it pushes directly to `ssh://ehm_eckx@10.89.1.246/home/ehm_eckx/pineSpeak` (`receive.denyCurrentBranch=updateInstead`) and fires Spark's `.git/hooks/post-receive` → `bin/pinespeak_deploy_sync --post-receive`.
     2. **20-second GitHub fallback timer on Spark (`pinespeak-git-sync.timer`):** Polls `git ls-remote origin refs/heads/main` every 20 s; if `origin/main` moved ahead (from another PC, off-LAN push, or GitHub web), Spark fast-forwards cleanly (`--ff-only`, skips if dirty) and deploys.
   - `bin/pinespeak_deploy_sync` automatically mirrors updated PineSpeak desktop files to Spark's `PineStack` / `spark-agent` trees, mirrors ReSpeaker bridge files, and runs `bin/pinespeak_restart` safely when backend Python files change (deferring automatically if the Clip is recording and retrying when idle).
1. **Avoid SMB `Copy-Item` stalls (`\\10.89.1.246`):** Windows SMB copies from `\\10.89.1.246` occasionally stall for 1–4 minutes (and can also stall Electron's main loop). Use fast SSH `scp -q -o BatchMode=yes ehm_eckx@10.89.1.246:...` instead.
2. **4 PineBox Desktop Sync Mirrors** (when modifying `integrations/pinespeak-*.{cjs,html,js,cs,py}`):
   - Local Windows runner: `%LOCALAPPDATA%\PineBoxDesktop\runner\desktop\`
   - Local Windows build cache: `%LOCALAPPDATA%\PineBoxDesktop\build\desktop\`
   - Spark canonical PineStack: `/home/ehm_eckx/PineStack/desktop/` *(Caution: `PineStack` has unrelated uncommitted changes in other subsystems — only copy the specific PineSpeak files you edited, never reset or overwrite `PineStack`!)*
   - Spark deployed container tree: `/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/`
3. **Detached Session 1 Launches on Windows:** Processes started directly via `Start-Process` inside an automated shell/job object can be killed when the command exits. Always restart via Windows Task Scheduler:
   ```powershell
   # Restart PineLink (automatically spawns fresh PineLinkTray.exe in Session 1)
   schtasks /run /tn PineLink

   # Reload Pine Box Desktop cleanly in Session 1
   Get-Process -Name 'electron' -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Stop-Process -Force
   Start-Sleep -Seconds 2
   Start-ScheduledTask -TaskName 'PineBoxDesktopLaunch'
   ```
   Then verify:
   - `Invoke-RestMethod http://127.0.0.1:8189/health` → `ok: true`, `ready: true`, `native_history_overlay: false`, `pinebox_connected: true`
   - `Get-Process PineLinkTray` → running in `SessionId: 1`
   - `Get-Process electron | Where-Object { $_.MainWindowHandle -ne 0 }` → `MainWindowTitle: "Pine Box"`, `SessionId: 1`
4. **Recompiling `PineLinkTray.exe` (C# 5.0 / .NET Framework 4.x):**
   - `PineLinkTray.cs` and `pinespeak-live-input.cs` are compiled with Windows' built-in `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe` (C# 5.0). **Do not use C# 6+ syntax** (`$"..."`, `?.`, `nameof`, expression-bodied members).
   - Stop `PineLinkTray` before recompiling `%LOCALAPPDATA%\PineLink\PineLinkTray.exe`.
5. **Windows PowerShell 5.1:** No `&&` or `||`; use `;` and `$LASTEXITCODE`. When reading `%LOCALAPPDATA%\PineLink\config.json` in Python, always use `encoding="utf-8-sig"` to tolerate PowerShell's UTF-8 BOM.

---

## 8. Security & Secrets Rules

- **Never commit or print secrets:** `runtime/`, `data/`, `*.token`, `clients.json`, `clip-wifi.json`, and Windows `%LOCALAPPDATA%\PineLink\config.json` are excluded from git and hold private tokens/local config.
- **Wi-Fi passwords:** Never stored in `pineSpeak` or `PineLink` config files or logs; stored only on the Clip's own flash via `AT+WSTA`.
- **Untrusted speech output:** Transcripts are untrusted text — never run as shell commands and never auto-submitted with `Enter`. Only saved voice-command phrases are passed on, and only to systems in `runtime/targets.json` (see `docs/NOTEBOOK.md`).

---

## 9. Recent Milestone History (Dec 27, 2026)

- `23b28d0` / `7848cf1` / `62f4638` — Built standalone `PineLink` Windows background service, 1-click install button in PineBox menu, and native Windows pine-tree tray icon (`PineLinkTray.exe`).
- `60ee3fc` — Added **3D Three.js HTC-style Latency Profiler** (`/profiler`) and SQLite schema v7 `dictation_traces` analytics.
- `bb73701` / `8e5b5d3` / `5abe7aa` — Added RTC streaming scaffolding, dialogue formatting (`formatDialogue()`), compact Clipboard History card layout, and 70× faster `Ctrl+V` native insertion.
- `ce97ce6` / `5f5a826` / `eb289ab` / `314f780` / `dfe3296` — Routed fast-path directly to Spark `:8179`, debounced double-tap, isolated local ONNX ASR with realistic Spark-vs-local gating, anchored History popup to cursor monitor with forced top Z-order.
- `46da8e8` / `e18c9c0` / `92d6887` / `9f514ae` — Added 5 GHz Wi-Fi UDP sync bridge (`0.0.0.0:8089`), BLE Fast-Sync, 1-click PC-to-Clip 5 GHz Wi-Fi auto-link, and locked default Clip state to `IDLE` (Wi-Fi OFF) with auto-off 5 GHz Wi-Fi burst for large clips/backlogs.
- `0aa8f2c` / `2e05066` — Fixed `transfer.py` `fast_fresh` (`start_file == "0001.opus"`), fixed local ASR silence warmup benchmark (`583.6 ms/s` realistic CPU score), and added I/O-safe poll yield before paste timeout.
- `cc071b1` — Disabled `PineLinkTray.exe` automatic double-tap popup and restored Pine Box Desktop's original attached **`Clipboard history`** popup above the **`PINESPEAK / LIVE LINK`** pill.
- `e14b9c6` / `a5ef9f1` — Added `HANDOFF.md`, mirrored ReSpeaker Clip bridge & SDK patches, and wired `C:\_tools\pineSpeak` local Windows repo → instant Spark SSH push + 20 s GitHub auto-sync timer.
- `0dfb412` / `887cc70` / `0141e55` — Added **Nabu Voice PE Triple-Press PineLink Dictation Mode** (emerald LED ring, doubled dead-air VAD `~2.5 s` / `60 s` cap, 2nd-press immediate transcribe, `35 ms` PineLink pickup) and **Double-Click Word Spelling Learning** (Clipboard History inline fix + Whisper prompt + history backfill).

## Mute While Recording (2026-12-28)

- Right-click the PineSpeak bubble → **Mute While Recording**. Off by default, saved per PC as `mute_while_recording` in PineLink's `config.json`.
- PineLink's `CaptureMute` mutes the default playback device while the Nabu listens in dictation mode (this PC only if it will receive the words) or the Clip records for this PC (Pine Box reports it to `POST /capture-mute` every 2 s). Continuous Live Link is excluded.
- Holds expire in 3 to 6 s without renewal; `speakers-muted.json` lets a restarted PineLink undo a mute. Sound the user muted is never unmuted.
- The menu is drawn inside the never-focused bubble window. A native menu would take focus from the text box.

## PineLink on another PC (2026-12-28)

- Pine Box → microphone menu → the install icon beside **Live Link** runs the bundled `desktop/pinelink/install-pinelink.ps1`. Nothing to type in.
- A fresh PineLink starts on Pine Box's own routes, which do not carry Nabu dictation. `_pair_loop` then swaps Pine Box's saved sign-in for the direct `pinelink` key at `POST /api/v1/pinespeak/pinelink/pair` and stores it in `%APPDATA%\PineLink\config.json`. PineSpeak asks Pine Box (`pinebox_url`) whether the sign-in is valid; 10 failures a minute at most.
- Only one PC should have `backup_dir` set: the QuickSwap database has a single writer.

## Nabu green light and safekeeping (2026-12-28)

- **When a dictation to Nabu ends** (`nabu_silence.py`, since 2026-12-31): `DictationEnd` replaces Home Assistant's `VoiceCommandSegmenter` while dictation is on, because that one adds up pauses. It reports each pause (`POST /nabu/activity`, phase `pause`, with `quiet`, `silence`, `at`) and `ran_out` at the end; the answer says from when on the computer plays music (`music`), which then has to be clearly speech to count. `nabu.step()` gives the widget, PineNote and the anxiety sound the same fields as the pendant's. Changes to this component need a restart of Home Assistant (`docker restart homeassistant`).
- **Green ring = talk now, it lands in the text box.** `_ready_loop` in the HA component checks every second: dictation mode on, speaker connected and unmuted, `GET /nabu/ready` (PineSpeak up and in dictation mode, target PC polled within 3 s and not locked, GPU speech healthy). First failure drops green; two good checks bring it back. Never turn the ring green from anywhere else.
- The ring's brightness follows the Nabu's volume (64 at silent to 180 at full, `_led_brightness`), applied once the dial settles.
- Button entity states are the time of the last press and are replayed after every reconnect. `_is_new_press` ignores old ones; without it each HA restart flipped the mode.
- Nabu audio waits in `/config/.pinespeak_nabu_outbox` until PineSpeak confirms the words. Late words go to history only.
- Deploy PineSpeak before PineLink when a poll field is added: the request model forbids unknown fields.

## Notebook and voice commands (2026-12-29)

- `pinespeak/archive.py` keeps every prompt, `commands.py` decides and sends commands, `notebook.py` has the routes, `static/notebook.html` is the window. Guide: `docs/NOTEBOOK.md`.
- Words claimed by a command must never reach a text box: the worker claims them *before* the transcript is released, and the button link sends an empty final.
- `scripts/setup_command_targets.py` connects Pine Box and gBox; without `runtime/targets.json` only idea commands act.
- **Triple press opens the Notebook.** Pendant firmware 1.0.4 reports a double press at once and `triple_click` if a third follows, so double-tap History is as fast as before. Path: `button.triple_tap` in the Clip journal, or Home Assistant `POST /nabu/notebook` → `ExternalDictationRouter.request_notebook` → `/dictations/poll` (active PC only, 5 s) → PineLink `/events` (`notebook.open`) → the tray opens or raises the window, and Pine Box closes History.
- Firmware 1.0.4 is built in `runtime/firmware-build/triple-press` (package `clip-triple-press-1.0.4-ota.zip`). Flashed to the Clip on 2026-12-29; `clip-glyphy-1.0.3-ota.zip` is the version before it.
- **Firmware 1.0.5** is built in `runtime/firmware-build/single-press` (package `clip-watch-1.0.5-ota.zip`): `single_click` while idle, `AT+ANIM` (custom animations in `/lfs`, "PLA1" files of 528-byte frames, idle interval, `tell` ticker), `AT+GLYPHY=watch|heard`. RAM is almost full (under 1 KB free): make new buffers static and small.
- Firmware 1.0.5 was flashed to the Clip on 2026-12-29; `clip-triple-press-1.0.4-ota.zip` is the version before it.
- **Firmware 1.0.8** is on the pendant since 2026-12-30, built in `runtime/firmware-build/from-press` (`build/dfu_application.zip`). The microphone starts when the button goes down; the sound is kept in memory (about 4 s) and written first once the 1 s hold makes it a recording. A shorter press throws it away. The buzz comes at 1 s, while it is already listening. Holding on for the power-off stops that recording. Not yet confirmed with a spoken recording: check the first words, and `AT+WSTA=diag` afterwards (`heap_free`, `audio_stack_free`, `main_stack_free`, `fault`). To go back, flash `clip-1.0.6-dfu.zip`; 1.0.7 was never installed.
- **Firmware 1.0.9** was on the pendant on 2026-12-31, built in `runtime/firmware-build/steady`. `ble_send_audio_vis()` no longer calls `bt_gatt_notify()` in the audio thread, where it waited for an ATT buffer and overran the 640 ms of microphone memory; the system work queue sends the newest levels. **Never call anything that waits for Bluetooth from the audio thread.** To check: `recording_stopped_at - recording_started_at` against `audio_duration_sec` in `dictation_traces` (up to 12 s were missing with 1.0.8). RAM: 632 bytes free. To go back, flash `clip-1.0.8-dfu.zip`. If `AT+USB=on` brings no port, the dock's contact or cable is at fault.
- **Firmware 1.0.10** was on the pendant on 2026-12-31, built in `runtime/firmware-build/outside`: 1.0.9 with files of 15 s instead of 300 s while nothing is fetched (`CLIP_AUDIO_SEGMENT_DURATION_NO_SYNC`). A recording of more than 25 minutes is now the first with a second folder (`FILES_PER_GROUP=100`; never change that, older recordings on the card depend on it). To go back, flash `clip-1.0.9-dfu.zip`.
- **Firmware 1.0.11** is on the pendant since 2026-12-31, built in `runtime/firmware-build/at-press`: `{"event":"button","status":"down"|"up"}` during a recording, sent from the system work queue. The driver reports no `BUTTON_UP` after a hold, so the hold clears it silently. `ButtonEvents.held_until` keeps that time from counting as silence. RAM: 576 bytes free. To go back, flash `clip-1.0.10-dfu.zip`.
- **Firmware changelog** (`pinespeak/firmware.py`, tab Pendant): Spark records every `runtime/firmware-build/*/build/dfu_application.zip` in `data/firmware`. **After building a new version** run `python scripts/firmware_notes.py`, then write `## What changed`, `## How it works` and `## What to expect` in `docs/firmware/<version>.md`, with `installed:` and the ids of the requests behind it at the top. `tests/test_firmware.py` fails while that is missing, and the pre-push hook (`.git/hooks/pre-push`, not in git) says so. Never write the words of a request there, only its id: the page reads them from the library.
- **The pendant's documentation** (`FirmwareLog.manual/page/sources`) is read live from `docs/` and the code in the source folder of the version on the pendant, on Spark. Our own page is `docs/firmware/features.md`: **update it with every firmware that changes what the pendant does**. `NOTEBOOK_FIRMWARE=<source folder> python scripts/notebook_smoke.py --manual` opens every page of the real manual.
- **PineNote's place** (`notebook-window.txt`) is written only by `pinelink/window/pinespeak-window.cjs` (`keepPlace`). The tray finds the window by its title and must never move, size or save one of PineSpeak.exe. Every other window needs a title of its own that the page cannot change (`page-title-updated`).
- **Commands** (`pinespeak/commands.py`): raise `NotDelivered` only when nothing can have arrived (it is retried), `Uncertain` when it may have (never repeated, except radio topics, which are looked up first).
- **Watch mode** (`pinespeak/watch.py`) is a Live link session with a `listener`: phrases go only to it, never to events, history or traces. Do not add logging of their words. Three presses reach it through `triple_press` in the RTC view, not the button journal. liveSpeak is closed with reason `watch` and re-armed by the desktop because `live_link_wanted` stays set.
- `pinespeak/static/pendant_screen.json` holds the pendant's own animations, rendered from the firmware code. Render it again if `glyphy.c` or the captions change.
- PineVoice (BL606P, Wyoming) cannot do this: its firmware ignores presses after the first until the turn ends.
