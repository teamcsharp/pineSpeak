# PineSpeak, PineBox and GBox ? engineering handoff

Prepared 26 December 2026. Implementation was stopped at the user's request so another maintainer can take over. This document covers the voice project, its desktop/service integrations, and the interrupted GBox playback repair. Observed service state is a dated snapshot, not a promise that processes or device connections are unchanged.

## Start here

The latest task was to investigate Tailscale reports and restore the black GBox corner in PineBox PiP. Two games were running, but the selected stream's encoder was repeatedly failing because its temporary output directories were missing. Recreating those directories restored actual game video without restarting either game or GBox.

**The durable GBox backend and player repairs are staged, not deployed.** Only the temporary-directory recovery and a report-diagnostic correction were applied. Do not tell the user that the new fallback player is installed. No further implementation should proceed merely because this handoff exists; continue according to the user's next instruction.

| Area | State at handoff |
|---|---|
| GBox game video | Restored and verified with advancing playlists and decoded, nonblack, changing frames. |
| GBox server retry repair | Four-line source change staged; production Python unchanged. |
| GBox player/status/MJPEG fallback | Staged; 30 Node tests and 23 synthetic browser checks passed. No player deployment or Windows patch performed. |
| Tailscale report probe | Corrected in deployed PineBox frontend; canonical source lacked the matching probe and was left unchanged. |
| PineSpeak service/integrations | Existing service and prior integration updates installed. Latest backend/bridge checks passed before GBox work. |
| Latest PineSpeak desktop activation | Files installed, but full desktop rebuild and explicit Live Link enable were still pending verification. F5 is not a universal substitute for restarting native Electron code. |
| Real Windows dictation/insertion | Do not infer success from unit tests. Earlier user tests reported missing or partial delivery; complete end-to-end verification remains important. |

## What the user is building

PineSpeak is a Spark-hosted voice repository and transcription service shared by PineBox, Pine Client, coding/agent sessions and other authorized applications. A ReSpeaker Clip/pendant records while connected or away. Spark should recognize its return, retain and synchronize completed recordings, transcribe them, and make the results available across systems.

PineBox is the cross-system user interface. Its PiP microphone menu opens the recording manager, history, capture and Live Link controls. Windows-specific integration delivers text to the selected field or the local clipboard; this does not mean the Spark server itself can write any computer's clipboard.

GBox is a separate game/capture service surfaced inside PineBox. The current requirement is that its corner shows an available game whenever GBox is up with a reachable live source. With two active games, a broken selected transport should not leave an unexplained black rectangle. Actual source loss must remain visible rather than be represented as successful playback.

## Hosts, repositories and runtime boundaries

| Component | Location / interface |
|---|---|
| Spark | `lilspark`, ARM64, `10.89.1.246`; existing SSH alias `spark` |
| PineSpeak source and runtime | `/home/ehm_eckx/pineSpeak` |
| Windows view of PineSpeak | `\\10.89.1.246\ehm_eckx\pineSpeak` |
| PineBox canonical source | `/home/ehm_eckx/PineStack` / `\\10.89.1.246\ehm_eckx\PineStack` |
| PineBox deployed tree | `/home/ehm_eckx/pinevoice-stack/spark-agent` |
| PineBox server | Docker container `spark-agent`; host networking, deployed tree mounted at `/app` |
| Installed Windows desktop | `C:\Users\Ehm Ecks\AppData\Local\PineBoxDesktop\runner\desktop` |
| GBox source | `/home/ehm_eckx/gBox/system` |
| PineSpeak environment | `/home/ehm_eckx/pineSpeak/.venv` |
| GBox environment | `/home/ehm_eckx/gBox/system/.venv-linux-aarch64` |

| Interface | Observed address / port |
|---|---|
| PineSpeak UI | `http://10.89.1.246:8179/` |
| PineSpeak REST | `http://10.89.1.246:8179/api/v1/pinespeak` |
| PineSpeak MCP | `http://10.89.1.246:8179/mcp` |
| Discovery / health / schemas | `/.well-known/pinespeak.json`, `/healthz`, `/openapi.json` on 8179 |
| PineBox private studio/API | 8096 |
| PineBox public media gateway | 8097 |
| Station public backend | loopback 18097 |
| Private media gateway | 18098 |
| GBox API / MCP | 8765 / 8766 |

These trees have drifted. The deployed frontend has fixes that canonical PineStack does not contain. PineStack also has unrelated uncommitted changes, especially desktop and PineSpeak integrations. Never replace the whole deployed tree, reset the repository, or overwrite a complete desktop renderer just to update its GBox section.

## PineSpeak architecture and data flow

```mermaid
flowchart LR
    Clip[ReSpeaker Clip: SD recordings and button events] --> Owner[Existing ReSpeaker Control: sole BLE owner]
    Owner --> Speak[PineSpeak: presence monitor, jobs, API and events]
    Speak --> Audio[Existing SDK audio repository]
    Speak --> Whisper[Existing local Whisper.cpp provider]
    Speak --> DB[Local SQLite WAL library and durable jobs]
    Speak --> MCP[MCP HTTP or stdio applications]
    Speak --> Bridge[PineBox authenticated bridge]
    Bridge --> Desktop[Windows native adapter and PiP UI]
    Desktop --> Field[Verified field or local clipboard]
    Speak --> Inbox[Explicit session draft inboxes]
```

PineSpeak uses Python 3.11+, FastAPI/Uvicorn, HTTPX and the official MCP SDK. The console entry point is `pinespeak.cli:main`. ReSpeaker Control remains the only Bluetooth connection owner; Whisper.cpp remains the inference provider. Do not introduce another BLE connection, GPU model or synchronization daemon.

Main modules are documented in [ARCHITECTURE.md](../ARCHITECTURE.md): configuration, store, media validation, provider adapters, worker, auth, API, MCP server and browser UI. Physical-button routing is in `pinespeak/button_link.py`; the reusable MCP consumer is `pinespeak/dictation_client.py`.

The normal recording lifecycle is:

1. Observe device presence and inventory through the existing owner.
2. Persist deduplicated discovery/synchronization work.
3. Transfer a completed session and verify the provider's completion response.
4. Validate canonical OGG decoding and its content fingerprint.
5. Index one recording per device/session and adopt valid existing transcripts where appropriate.
6. Queue local transcription and publish text plus events transactionally.
7. Expose the same saved result through REST, MCP, history and explicit session delivery.

Presence checks and device operations share a lock. Device absence suspends applicable jobs as `waiting_for_device` without spending the transfer retry budget. Confirmed return resumes those jobs. Local transcription can continue while the device is away. Cancelled work and permanent validation failures are not silently revived.

The legacy `respeaker-sync` scheduler is disabled in the migrated deployment; do not re-enable it alongside PineSpeak. Device recording, transfer and RTC capture must respect the existing operation/lease controls.

### Data and retention

SQLite is `/home/ehm_eckx/pineSpeak/data/pinespeak.sqlite3`, with WAL, transactional changes and an exclusive process lock. Run it on Spark's local filesystem, not through a Windows SQLite client on SMB. The share is a view of the project, not a database execution location.

The documented schema includes recordings, sessions, jobs, revisions, events, audit, destinations and deliveries. Recordings preserve original machine text separately from edits. A changed audio digest invalidates readiness rather than attaching an old transcript to changed audio. Provider results are stored under `data/transcripts/ENTRY/JOB.json`.

Audio stays in the existing SDK repository. Automatic sync does not delete the Clip originals. Trash retains local content for restoration; physical-device deletion is a separate explicit operation requiring a verified saved copy. Preserve all original audio, transcripts, database state and user edits during repairs. Use SQLite's online backup API for a live database; do not copy only its main file while ignoring WAL.

**While away** means first collected after a confirmed disconnect/reconnect, not a proven wall-clock recording timestamp. **New** badges are local per-computer read state; polling must not mark entries read. See [OFFLINE_RECORDINGS.md](OFFLINE_RECORDINGS.md), [RETURN_AND_TRANSCRIBE.md](RETURN_AND_TRANSCRIBE.md) and [DATA_MODEL.md](../DATA_MODEL.md).

## PineBox and application integration

PineBox's Python bridge is `integrations/pinebox_pinespeak.py` in this project, installed as `pinebox_pinespeak.py` in the PineBox tree. Browser/desktop callers use PineBox authentication; the bridge uses the dedicated PineSpeak client credential. Preserve its scope boundary. The user approved a dedicated `pinebox-pip` credential with read/write/device access.

Native desktop pieces include `pinespeak-live-link.cjs`, `pinespeak-activity.html`, `pinespeak-activity-preload.cjs`, the manager modules, preload/main hooks and the renderer microphone/menu integration. Keep changes inside the managed PineSpeak blocks when editing shared desktop files. Creating Electron windows or reading `screen` before `app.ready` previously caused startup crashes; startup order is material.

The desktop manager is a separate resizable window, with independently scrolling panes, responsive stacking, search, Library, While away, On Clip and Trash. Reopening should reuse the window and preserve local drafts. Browser/tablet clients retain the in-app manager. A manager or history control must not become an automatic dictation target.

### Three different capture/history paths

| Path | Contract |
|---|---|
| Background recording collection | Independent of an open PineBox window or armed Live Link. Collect completed device recordings when the Clip returns. |
| Live Link / physical liveSpeak API | Quietly arm one computer, observe a new physical recording, process it, then deliver to the verified original field or local clipboard. Enabling alone must not record or open the activity widget. |
| Quick RTC capture | Explicit live capture with pause-based phrase finalization; separate from retrieving previously saved words. Mutually exclusive with the device lease used by physical Live Link. |
| Copy latest words | Retrieve, synchronize and transcribe the newest stored recording before copying; do not substitute an older transcript while the newest one is pending. |
| History entry action | Fetch authoritative full text by saved ID. Card click inserts; copy icon only copies. Never paste a shortened title or preview. |

The current [LIVESPEAK.md](LIVESPEAK.md) describes connected physical pause-to-stop using fresh audio-level telemetry after speech. Silence defaults to 1.5 seconds, adjustable 0.02?4 seconds. Device telemetry is coarse, approximately 0.2 seconds; missing telemetry is not silence. Out of range, hold the physical button to stop normally.

**Documentation drift:** older passages in `docs/PINEPIP.md` and MCP/architecture prose describe earlier physical-stop or no-live-transcription behavior. Reconcile them against current code and `docs/LIVESPEAK.md`; do not redesign behavior from stale prose. Current documented hardware controls distinguish hold-to-record/stop, single-click bookmark, double-click pause/resume while recording, and the custom idle double-tap history event.

Physical leases are owned by a client identity and random `client_instance`; heartbeat every five seconds renews a 15-second lease. Event consumers preserve cursors and deduplicate finals. Connection gaps revoke field pins. Continuity recovery may permit clipboard-only delivery, never insertion into whatever field happens to be active later. Ambiguous offline batches remain in History rather than guessing a destination or latest spoken item. See [PHYSICAL_RECOVERY.md](PHYSICAL_RECOVERY.md).

Native insertion is Windows-specific. Password/read-only/unavailable fields are excluded; no Enter or message submission is sent. Explicit History insertion now uses full Unicode clipboard text plus one Ctrl+V, with clipboard verification and field revalidation, instead of thousands of character events. An accepted shortcut is not proof that a particular application rendered the whole text.

### Hardware history and last-computer routing

Custom Clip firmware was previously approved and flashed. The user confirmed that an idle physical double-tap opened History on Windows. That verified the hardware-to-popup path, not every later insertion or clipboard change.

The latest remembered-computer update routes fresh idle double-tap gestures to the last desktop that successfully explicitly enabled Live Link. It may open History when that desktop has since disarmed, but PineBox must still be running. Opening History does not itself arm or record. The popup offers explicit Enable Live Link, a lower-pill copy receipt, and dismissal through either X while preserving an already armed watch.

The passive endpoint is `POST /api/v1/pinespeak/button-link/history-wake/poll`, bridged as `/api/pinespeak/button-link/history-wake/poll`. It uses persistent private installation identity plus a fresh observer identity. Gesture cursors reset across restart, gaps and connection changes; stale gestures are not replayed. Do not use recording-state heuristics in place of the genuine firmware event.

Latest deployment evidence: [history-last-owner-deployment.json](history-last-owner-deployment.json). At that verification, 91 recordings were retained; PineSpeak and bridge were healthy. The backend and bridge changes were activated, and three native files were installed on this Windows computer. **Native activation still required Update and rebuild Pine, then one explicit Live Link enable.** The record reports 104 Python, 153 native and 42 manager/library checks plus two browser suites. These counts describe that deployment, not a fresh comprehensive run during this handoff.

See [hardware-clipboard-history.md](hardware-clipboard-history.md) for firmware provenance, flash evidence and insertion details. Do not reflash firmware as a generic troubleshooting step.

### MCP, REST and session delivery

Use scoped Bearer credentials, never tokens in frontend source, logs or URLs. Credential files live privately under `runtime/clients/`; this handoff deliberately includes no values. Prefer one identity per application. Read-only library access needs `read`; dictation/device operations require the documented read/write/device scopes.

HTTP MCP uses Streamable HTTP at `http://10.89.1.246:8179/mcp`. For stdio on Spark, launch `.venv/bin/pinespeak mcp` with `PINESPEAK_TOKEN_FILE` pointing to that application's private token. Connecting or discovering tools does not start recording. Tool schemas and the service descriptor are authoritative for capabilities and arguments.

Relevant tools include `pinespeak_get_capabilities`, `pinespeak_get_service_status`, `pinespeak_list_history`, `pinespeak_get_history_entry`, RTC `pinespeak_live_link_start`, and physical `pinespeak_live_speak_start`. Full history text comes from the entry endpoint, not its preview. `pinespeak.dictation_client` provides the heartbeat/event loop; do not rely on conversational LLM tool timing to keep a lease alive.

MCP delivers transcription events; an application decides how to use them in its editor. Cross-application Windows typing is provided by PineBox's native adapter, not MCP alone. Session destinations have owner-bound durable inboxes. Sending captures an explicit untrusted draft snapshot, with claim/acknowledgement receipts. Speech does not authorize command execution or submitting a chat message. See [MCP_APPLICATIONS.md](MCP_APPLICATIONS.md), [API_REFERENCE.md](../API_REFERENCE.md), [PINE_CLIENT_INTEGRATION.md](../PINE_CLIENT_INTEGRATION.md) and [AGENT_SESSIONS.md](../integrations/AGENT_SESSIONS.md).

## Service operations

```sh
ssh spark pinespeak_status
ssh spark pinespeak_status --json
```

Installed `/bin` launchers are `pinespeak_up`, `pinespeak_down`, `pinespeak_status` and `pinespeak_restart`; Spark's `/bin` resolves to `/usr/bin`. `up` starts missing dependencies; `down` stops PineSpeak but preserves shared Clip/Whisper providers; `restart` validates and repairs supported setup before restarting PineSpeak. None starts a microphone recording.

Active capture, an armed physical watch or running work blocks normal down/restart. Do not bypass that guard casually. `--force` can interrupt work and is not a routine activation step. Configuration corruption or custom units should be reported rather than overwritten. The previous PineBox container restart took roughly six minutes to become healthy; avoid restarting it for static JS-only changes.

Use [TERMINAL_COMMANDS.md](TERMINAL_COMMANDS.md), [DEPLOYMENT.md](../DEPLOYMENT.md), [SECURITY.md](../SECURITY.md) and [TROUBLESHOOTING.md](../TROUBLESHOOTING.md) before lifecycle work. The normal service is `pinespeak.service`; existing providers are `respeaker.service` and `whisper.service`.

## GBox / PineStream integration and current incident

GBox captures game sessions and selects a program feed. PineBox displays it through an embedded PiP page and the shared HLS player. The observed active games were **RE4 on Spark** and **PSO Blue Burst on i9-NUC**. Their capture images were fresh and nonblack. Auto selection chose RE4. Pine stage settings were `layout=one`, `broadcast=program`, `tiles=['program']`, `composition=video-pip`.

Auto selection already prefers a fresh active MercMode feed, excludes parked/warm sessions, follows successor sessions and yields a stale or ended auto source to another fresh game. Explicit PC pins intentionally remain pinned. `hide_agents=true` can hide RE4 from picker rows without preventing the program feed from rendering it. Separate PineStream screen sharing was off; it is not the GBox program-selection mechanism.

Key source locations in PineBox are `gboxstream.py`, `gbox_hls.py`, `media_gateway.py`, `frontend/pine-hls.js`, `frontend/gbox-pip.{html,js}`, `frontend/gbox-tune.js` and the GBox block in `desktop/renderer/pine-pip.js`. GBox's encoder supervisor is `/home/ehm_eckx/gBox/system/gbox/broadcast.py`.

The private PiP page is `/gbox-tune/gbox-pip.html`, with authorized query parameters derived from GBox state. `/api/gbox/state` requires PineBox authorization. HLS uses `/api/gbox/hls` with feed `k` and signed authorization `s` or `t`; saver requests add `quality=saver`. The shared player can rewrite private HLS from 8096 to gateway 18098. The proposed MJPEG fallback must stay on the page's origin at `/api/gbox/live.mjpg`, preserving the same authorized feed; it is not served by that HLS-only gateway. Do not print signed URLs or Docker environment values.

### Reports and confirmed cause

The relevant inbox is `/home/ehm_eckx/pinevoice-stack/spark-agent/data/pine_requests.md`, with snapshots under `data/car_reports/`. The older `data/script_reports` incidents were not the relevant reports.

- **#3355:** 25 December, 15:43:50 CST, note ?Stuttering?. Snapshot `2026-12-25_15-43-50_100.92.208.88.json`.
- **#3358:** 25 December, 15:51:16 CST. Snapshot `2026-12-25_15-51-16_100.92.208.88.json`.

Both recorded saver playlist HTTP 503, zero decoded frames, no advancing media/buffer, and watchdog or manifest failures. They establish failed playback at those times; they do not by themselves prove that every historical failure had the same underlying cause as the current fault.

The current central GBox process was PID 1217065. Its root `/dev/shm/gbox-broadcast-1217065` existed, but `program` and `program/saver` did not. The encoder had retried about 6,502 times and emitted no data; launch failed because its working directory was missing. Both game capture sources were still healthy. Encoder startup creates directories, but supervised `_launch()` retries did not recreate them.

A possible old-encoder cleanup/new-encoder handover race was identified, but the exact historical deletion trigger was **not proven**. Do not present that hypothesis as established cause. The directory name is process-specific: a future maintainer must rediscover and verify the current root rather than blindly recreate the old PID path.

### Changes actually applied

1. Verified ownership, path boundaries and absence of symlinks, then recreated only `program` and `program/saver` beneath the active tmpfs root. No service, game or emulator was restarted; selection was unchanged.
2. Existing retries recovered. Program HLS returned 200 in approximately 0.56?0.97 seconds and sequence advanced 43 to 46. Video-only decoding produced two distinct nonblack frames.
3. The exact saver rendition also returned advancing manifests/segments and decoded six nonblack, changing frames without audio output.
4. Corrected deployed `frontend/car-diag.js` at **2026-12-26 11:04:41 UTC**. The old report probe parsed a 503 error body as if it were a playlist and could fetch an error line as a segment URL, producing a misleading 403. The fix validates HTTP 200, `#EXTM3U`, `#EXTINF` media entries and same-origin HTTP(S) URLs before probing a segment. Nine synthetic tests and syntax validation passed.

The reported segment 403 is therefore not reliable proof of an authentication fault. The canonical `PineStack/frontend/car-diag.js` lacked the matching `gboxHlsProbe` block and was deliberately not overwritten.

### Work staged but not applied

**Backend:** `runtime/gbox-repair-backend/broadcast.py` adds the following at the beginning of `Encoder._launch`, before `wall = self.wall()`:

```python
# The transient HLS folder may disappear during cleanup or an encoder
# handover. Every supervised launch must restore its own workspace.
self.dir.mkdir(parents=True, exist_ok=True)
(self.dir / "saver").mkdir(exist_ok=True)
```

Production `gbox/broadcast.py` is unchanged. Candidate SHA-256 at staging was `02e0ba161ed6762667f86b0d7daa4b9a23fbd1042416c03cf765281c7b3c7aed`. Rehash and compare the original before installation. Installing Python source alone would not change the running process; activation needs a separately considered normal GBox restart. The observed user unit `gbox.service` did not exist, so do not guess its lifecycle command. `gbox-mcp.service` and `gbox-pine-media.service` were active.

**Frontend:** `runtime/gbox-repair-ui/` contains staged changes to:

- `frontend/pine-hls.js`
- `frontend/gbox-pip.js`
- `frontend/gbox-pip.html`
- `frontend/gbox-tune.js`
- `desktop/renderer/pine-pip.js`, only the block from `  let gboxState =` to `  async function syncPanel()`

The candidate adds visible loading/reconnecting/no-source feedback, corrects zero-frame watchdog handling, prevents play before HLS setup, and supplies a same-feed authorized MJPEG fallback at 2 fps after sustained loss of a decoded picture. It retains one HLS decoder/retry loop, removes fallback when HLS frames return, and cleans up on hidden/off/pagehide. The recovery label is ?Video recovery ? reduced frame rate?. Parent recovery is limited to an unresponsive iframe rather than competing with child decoder recovery.

No installer, deployment manifest, unified patch or Windows block artifact was generated for the player work. Final candidate hashes were not collected. Its originals and baseline hashes are under `runtime/gbox-repair-ui/original/`.

### Verification and limits

| Check | Result |
|---|---|
| Backend new directory/failover tests | 3 passed |
| Latest broad backend staged run | 112 passed, 2 skipped, 4 failed |
| Broad failures | Production baseline reproduced docs-alias and asynchronous-retap failures; other failures were staged CJS resource lookup and timing-sensitive MJPEG frame count. Final runner correction was not executed. |
| Player Node regressions | 30 passed |
| Synthetic browser checks | 23 passed, no browser errors |
| Report probe tests | 9 passed |
| Real main and saver media | Nonblack, changing frames decoded with FFmpeg; playlists/segments advanced |
| Isolated Chromium live decode | Not valid playback evidence: installed ARM browser lacks H.264/AAC support |
| Real multipart MJPEG fallback | First-frame/load behavior not yet tested |
| Actual Windows/PinePiP playback | Not visually verified in this repair |

The test browser's black `game.png` is failure/limitation evidence, not a successful gameplay screenshot. Windows automation could not initialize because its kernel failed with `CreateProcessWithLogonW failed: 267`. No UI check on the user's actual desktop was completed. An earlier private `/api/gbox/frame.jpg` preview GET returned 404; do not assume the untested MJPEG endpoint works merely because HLS is repaired.

Several shell operations failed before execution because automatic approval routing timed out. Those were infrastructure failures, not determinations that actions were unsafe. Bounded retries sometimes succeeded. Do not bypass approval controls; verify whether an interrupted operation actually committed before retrying it.

## Continuation plan for the next maintainer

1. **Confirm current service state read-only.** Check both game captures, selected feed, playlist freshness and decoded frames. The temporary fix may still be working; do not restart games merely to begin troubleshooting.
2. **Review staged deltas against current files.** Preserve newer deployed high-latency HLS refill/retry logic and unrelated PineSpeak/desktop edits. Hash-check every target before a scoped replacement and keep backups.
3. **Validate the proposed fallback against the actual endpoint.** A finite authorized `/api/gbox/live.mjpg??&fps=2` request should yield a valid first JPEG and close cleanly. Test real browser multipart image behavior, hidden/off cleanup, and return to HLS. Investigate the earlier preview 404 if relevant. Synthetic fallback tests are not this proof.
4. **Finish backend source preparation.** Correct staged test resource paths, rerun the three focused tests and syntax check, then install the four-line guard only after baseline comparison. Record that running-process activation is separate. Avoid chasing unrelated broad-suite failures or restarting GBox blindly.
5. **Prepare player deployment across actual mirrors.** Compare `frontend`, `desktop/station-tools`, desktop renderer and Android `app/src/main/assets/pine-views/pine-pip.js` in canonical and deployed trees. Live station-tools HLS/tune files differ from live frontend and were not fully compared. Do not copy one over the other without understanding those differences.
6. **Patch only the bounded GBox renderer block on Windows.** Its observed normalized baseline hash was `d02ca29f91fe1a16ae08e78cefed57ee742b244223573b3f2777058a0218559d`; revalidate rather than assume it remains current. Back up the local file. Keep PineSpeak bundles and unrelated main/preload code intact.
7. **Verify the user's actual PiP and Tailscale path.** Confirm moving game video in the corner, meaningful recovery status during controlled transport failure, available-game failover in auto mode, and restoration to HLS. Avoid transmitting game controls or changing system audio merely to test video.
8. **Complete PineSpeak desktop activation/acceptance separately.** Confirm current native version, rebuild if needed, explicitly arm the intended PC, and verify one recording reaches the selected field or full clipboard. Test hardware idle double-tap, full-history insertion, copy receipt and both X controls. Record actual app results; do not treat accepted input events as proof of complete text delivery.

## Evidence and source map

All paths below are relative to this PineSpeak repository unless absolute.

| Purpose | Artifact |
|---|---|
| Sanitized Tailscale findings | `runtime/gbox-repair/tailnet-report-audit.json` |
| Initial directory recovery | `runtime/gbox-repair-backend/directory-recovery.json` |
| Post-recovery stream evidence | `runtime/gbox-repair-backend/post-directory-recovery.json` |
| Backend original/candidate | `runtime/gbox-repair-backend/broadcast.before.py`, `broadcast.py`, `source-manifest.json` |
| Backend tests and baseline evidence | `runtime/gbox-repair-backend/test_encoder_directory_recovery.py`, `run_tests.py`, `baseline-check.txt` |
| Real saver proof | `runtime/gbox-repair/live-browser-before-ui/saver-decode-result.json`, `saver-decoded-frame.png` |
| Browser codec limitation | `runtime/gbox-repair/live-browser-before-ui/result.json` |
| Report correction/deployment | `runtime/gbox-repair-reports/manifest.json`, `deployment.json`, `car-diag.patch` |
| Report rollback copy | `runtime/gbox-repair-reports/deployment-backups/20261226T110441Z/` |
| Canonical report mismatch | `runtime/gbox-repair-reports/canonical-probe-mismatch.diff` |
| Staged player files/baselines | `runtime/gbox-repair-ui/`, `original/manifest.json` |
| Synthetic player browser evidence | `runtime/gbox-repair-ui/results/browser-results.json` |
| Synthetic screenshots | `runtime/gbox-repair-ui/results/screenshots/gbox-loading-320x180.png`, `gbox-recovery-320x180.png`, `gbox-no-source-640x360.png`, `gbox-reconnecting-640x360.png`, `gbox-listener-recovery-640x360.png` |
| Latest PineSpeak deployment | `docs/history-last-owner-deployment.json`, `runtime/history-last-owner-source.json` |
| PineSpeak remote backup | `runtime/backups/pinepip-20261226T101446830638Z` |
| PineSpeak Windows backup | `runtime/backups/windows-history-last-owner-20261226T101531Z`; local `%LOCALAPPDATA%\PineSpeak\backups\history-last-owner-20261226T101531Z` |

The deployed report-fix SHA-256 is `7b64504ee0de493806af2438ebc41195de3b0307520741534ef1032fe1c607ed`. Runtime artifacts may contain sensitive local state: use sanitized evidence where available, never publish raw report tokens, signed stream URLs or private runtime credentials.

This handoff does not supersede the deployment records or authorize further service changes. It records exactly where work stopped so the next maintainer can finish the remaining integration without repeating the investigation or overwriting working components.
