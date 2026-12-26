# Quiet Live Link and Windows startup repair

The 2026-12-25 update makes PineBox's Live Link toggle a quiet physical-button watch. Enabling it does not open the activity window or start capture. New device recordings show recording/transcription and a brief field-insertion or clipboard receipt, then return to quiet arming. Disconnects reset routing and wait for a fresh idle baseline; offline recordings remain in History.

The follow-up startup repair removes eager access to Electron screen from main.js and defers display listeners/window initialization until app readiness. It retains only the latest pending activity state and cancels initialization on shutdown. A new renderer also refuses to enable against an older native host, preventing accidental continuous RTC capture before rebuild.

Deployment updated ten desktop/renderer files across the source and live PineBox trees, followed by eight startup/compatibility files. Only PineSpeak was restarted; PineBox's server, ReSpeaker and Whisper were left running. No schema migration was needed. Live verification preserved all 20 pre-update recording rows and original audio. Installed source passed the zero-change installer check.

The affected Windows runner was repaired directly with backups and version checks: main.js received a surgical lazy-screen binding, and the native module was updated. Its other PineSpeak files already matched the staged source. The current process was not terminated. **Fully exit and reopen PineBox on this PC.** Other PCs should use **Update and rebuild Pine**.

Validation: 234 Python tests, the final 26 button tests, 91 native/menu tests, and the browser menu/layout/history/activity fixtures passed. An isolated cold start using the installed Electron 37.10.3 runtime and installed native module passed with zero windows, real device requests, network requests or clipboard writes. The button/field/clipboard adapters in that check were synthetic; physical end-to-end speech and target-field insertion still require normal user use.

Evidence: [deployment and backups](quiet-link-deployment-results.json), [live checks](quiet-link-live-results.json), [installed Windows repair](quiet-link-windows-install-results.json), [real Electron startup](quiet-link-electron-startup-results.json). The backend rollback copy was reconstructed by reversing the exact edits; its provenance is recorded beside the backup rather than described as an original snapshot.

## Activity X cancellation repair

The 2026-12-25 follow-up makes X end held/completed operations, clear pending words, close History, and keep the activity widget dismissed. During active RTC listening, the first X still stops recording and begins transcription; X remains usable during processing to cancel delivery. Cancellation invalidates pending event pages, native insertion results, and History copies. Physical-button mode continues to disarm this computer link without stopping an SD recording.

Validation passed 98 controller/widget/library tests and both activity browser suites, including a delayed stop request, late finish responses, startup cancellation, held words, History copying, and quiet startup. Device, focus and clipboard adapters were synthetic; no real capture or clipboard write was performed.

Installed two files in each shared PineBox tree and both files in the Windows runner, with backups and hash checks. The installer reports no remaining changes. Services were not restarted and the running Windows process was not terminated. Fully exit and reopen PineBox on this PC; other PCs should use Update and rebuild Pine.

Evidence: [deployment](activity-stop-deployment-results.json), [Windows files and backup](activity-stop-windows-install-results.json), [widget checks](pinespeak-activity-results.json), [History checks](pinespeak-activity-history-results.json).

## Fresh Live Link activation repair

A fresh or reloaded native host returned activity_visible as undefined outside button mode. The renderer requires a boolean to identify quiet physical-button support, so it incorrectly treated the updated host as obsolete and blocked enabling. The native status now consistently returns false while inactive; older-host protection remains in place.

This was reproduced in an isolated real Electron process using the old module and verified fixed with the installed Windows module. Both checks created zero windows and made no real device, network, or clipboard calls. The installed host passes fresh and reset activation checks. All 82 native tests and the renderer smoke test using actual native IPC status passed.

Both shared PineBox source trees and this Windows runner were updated with backups. PiP F5 invokes sync and relaunch; ordinary non-PiP page reloads do not replace the native host. The desktop-control helper could not start (Windows CreateProcessWithLogonW error 267), so no automated input or restart was performed. The running app needs one further PiP F5 or a full quit/reopen to load this correction.

Read-only checks confirmed Clip connected and IDLE, zero observer errors, no active capture/watch, and healthy direct/PineBox service endpoints.

Evidence: [old-module reproduction](live-link-activation-electron-before.json), [installed Electron check](live-link-activation-electron-results.json), [Windows deployment](live-link-activation-windows-results.json), [device/service checks](live-link-activation-live-results.json).

## Earlier physical-button rollout

### Physical-button liveSpeak deployment

Deployed on 2026-12-25 to Spark's PineSpeak and ReSpeaker services, PineStack source,
and the running PineBox bridge. Windows clients require **Update and rebuild Pine**.
See [LIVESPEAK.md](LIVESPEAK.md) for use and the API contract.

Validation:

- 155 Python tests and 61 Node tests passed.
- The staged SDK simulation passed; observer tests include physical start/stop,
  pause/resume, local command exclusions, disconnect epochs and existing callbacks.
- Real observer -> ButtonLink -> temporary Store synthetic flow delivered one final
  and closed on reconnect. No hardware recording was made by validation.
- 16 PiP UI smoke checks passed; the 300 x 58 widget passed without overlap.
- All 14 existing recording rows compare exactly to the pre-deployment backup.
- Read-only deployed checks passed: both authenticated button-link endpoints,
  unavailable unauthenticated access, advertised capability, zero observer errors,
  healthy services and matching library counts. Neither shared status exposes a lease ID.
- Existing session-reference filtering, return automation, text export and audio Range
  responses passed. Return automation correctly pauses while the user's RTC link is active.
- PineBox and SDK installer dry runs both report no remaining changes.

PineBox's startup indexing temporarily delayed requests; it recovered without another
restart, and the final authenticated button-link response took 0.05 seconds. A real
Clip-button recording through to insertion in the user's Windows field remains untested.
No capture, clipboard replacement, text insertion, recording deletion or session send
was initiated by these checks.

Backups:

- PineBox: `/home/ehm_eckx/pineSpeak/runtime/backups/pinepip-20261225T083708193786Z`
- SDK: `/home/ehm_eckx/pineSpeak/runtime/backups/rtc-20261225T083735941857Z`
- Database: `/home/ehm_eckx/pineSpeak/runtime/backups/livespeak-db-20261225T083733848131Z/pinespeak.sqlite3`

Reports: `livespeak-live-results.json`, `return-processing-live-results.json`,
`pinepip-native-ui-results.json`, `pinespeak-activity-results.json` and
`../runtime/livespeak-deployment.json`.
