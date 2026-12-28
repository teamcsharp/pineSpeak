# PineSpeak hardware clipboard history

The Windows popup, Spark history route and passive event adapter are installed.
The approved custom Clip firmware was uploaded through Windows COM9 on
2026-12-25. The updater reported application version 1.0.0 and reset the device;
Spark then reconnected and observed four genuine idle double-tap events.
The user reloaded PinePiP with F5 and confirmed that a physical double-tap opens
the Windows History popup. The new controller started at 14:23:58.778 UTC,
armed Live Link at 14:24:24.783 UTC, and received `history.requested` at
14:24:31.619 UTC. This verifies the hardware-to-Windows popup path.
Manual clipboard paste has not been verified.
The metadata audit is recorded in
[`hardware-history-windows-20261225T142502Z.json`](../runtime/verification/hardware-history-windows-20261225T142502Z.json);
it includes the matching installed controller hash, process start, accepted
gesture event, and the user's visual confirmation.

## Use

After installing the remembered-computer update, choose **Update and rebuild
Pine** once, then explicitly enable Live Link on the computer that should receive
Clip history. This registers the new persistent desktop identity. Existing
in-memory identities are not adopted automatically.

1. Leave PineBox running and place the cursor in a text field in any application.
2. With the connected Clip idle, tap its physical button twice quickly (the
   existing device window is 200 ms). The nonactivating insertion-history popup
   opens on the computer that last successfully enabled Live Link. It also works
   when that computer has since turned Live Link off.
3. Scroll the newest-first history and click an entry to insert its full saved
   transcription into the selected writable field. A successful insertion closes
   history. The separate copy icon copies without inserting, and the lower pill
   displays **Copied to clipboard**. Paste normally with Ctrl+V.
4. If Live Link is off, use **Enable Live Link** in history to arm it quietly on
   this computer. Opening history alone does not enable dictation or recording.
5. Either corner X dismisses the history window and its pill. Pending history
   actions are cancelled. An already-armed Live Link remains quietly armed.

A different computer becomes the recipient only after a successful explicit
Live Link enable there. A busy lease is never transferred by a history gesture.
PineBox must be running; this shortcut does not launch a closed app or wake a
sleeping computer. Use the Pine menu to enable Live Link on a new installation
before its first hardware shortcut.

The list includes saved Clip recordings and retained live/quick captures.
Pending transcripts cannot be copied until ready. History is still available
from the PineSpeak menu when the Clip is away. Double-tap while recording or
paused retains the device's pause/resume action.

History can open even when editable-field detection is unavailable. It uses the
last field location for monitor placement when available, otherwise the cursor
monitor, and does not take keyboard focus. Insertion rechecks the actual focused
field; unavailable fields leave history open with a message so the copy icon
remains usable. Merely opening history never copies, inserts, submits text or
starts a recording.

## Explicit entry insertion

The single-paste repair is installed in PineStack, the PineBox distribution and
this Windows installation. Press F5 inside PinePiP to load it. Validation: 159
native/menu tests, the affected history UI suite and the real Windows helper's
compile, focus/paste selftests and no-I/O command-routing test passed. Deployment:
`docs/history-entry-insert-deployment.json`. Windows helper evidence:
`docs/history-entry-paste-windows-helper-results.json`.

A card click sends only the saved entry ID. The native host probes the currently
focused writable field before fetching the authoritative full transcript and
revalidates that exact field. The popup remains nonactivating; automatic
dictation stays blocked while history is open. The copy icon is a separate
action that copies without pasting.

Explicit card insertion puts the full Unicode transcript on the Windows
clipboard, verifies its content and sequence, revalidates the exact field, then
sends one Ctrl+V shortcut. The selected entry intentionally stays on the
clipboard. Line breaks and tabs are preserved. The helper does not press Enter,
truncate to the preview or send thousands of per-character input events.
The transcript limit is 2,000,000 characters; invalid controls and larger
transcripts are rejected before copying. The request uses explicit UTF-8
transport and an eight-second paste timeout; automatic dictation's existing
insertion path remains unchanged.

Missing fields, focus changes, pending transcripts and clipboard errors leave
history open. Closing history cancels pending work. A partial or uncertain
shortcut is not retried; cleanup only releases keys that were pressed. An
accepted shortcut closes history and leaves Live Link armed, but shortcut
acceptance alone does not prove that the target app rendered the full text.
The actual app result is recorded separately in the deployment report.

The previous character-injection version passed mocked tests but inserted only
a few words in the user's Codex field. The single-paste path replaces that
History action following this reported failure; it does not repeat the already
inserted fragment automatically.

Implementation references:
[SendInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput),
[clipboard sequence numbers](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getclipboardsequencenumber),
and [Unicode clipboard text](https://learn.microsoft.com/en-us/dotnet/api/system.windows.forms.clipboard.settext).

## Event behavior

Firmware emits `{"event":"button","status":"double_click"}` only while idle,
connected and subscribed. It queues work off the button thread, drops old or
changed-connection requests, and pins the original BLE connection for sending.
The one-second firmware check limits queue/send admission; Bluetooth delivery
latency cannot be guaranteed.

Spark forwards a genuine, fresh post-arm event only to the active computer's
lease as `history.requested`. When no capture lease is active, a separate passive
poll may deliver it only to the last successful explicit Live Link recipient.
The recipient is stored as the authenticated client name plus a hash of a random
private installation nonce in existing library metadata. It contains no
transcript, computer name or credentials. A fresh per-process observer nonce
prevents a restarted desktop from inheriting an old event cursor.

The passive route is `POST /api/v1/pinespeak/button-link/history-wake/poll`
(bridged through `/api/pinespeak/button-link/history-wake/poll`) with
`client_instance` and `observer_instance`. It requires read, write and device scopes, does not
create a lease, and reads the existing Clip owner's cached journal. Successful
read-only polls do not create per-second audit rows; denied requests retain
normal authentication/scope auditing.

Stable gesture IDs prevent repeat opening. The first poll, service/desktop
restart, observer gap, connection change, malformed event page, or busy/away
snapshot establishes a fresh baseline without replay. Events expire after five
seconds. No recording start/stop heuristic is used.

`history_gesture_protocol_supported` describes installed host support.
`history_gesture_supported` becomes true only after a genuine idle gesture is
observed during the current connection. It resets on reconnect and must not be
interpreted as an installed firmware version check.

## Validation and artifacts

- 352 Python tests passed; 147 native/menu tests passed.
- Activity browser tests passed at 380x430, 300x350 and 240x280, including actual
  wheel scrolling, pagination, explicit copy, escaped text and quiet opening.
- Installed Electron startup check passed with no windows created, clipboard
  writes, device requests or network requests.
- Real hardware popup verified after F5: controller PID 35100 received the
  physical History event and the user confirmed the popup appeared.
- Post-flash health at 14:23:52 UTC: Clip connected and IDLE, worker running,
  Whisper healthy, 44 recordings and 44 transcripts. The existing owner
  returned firmware version 1.0.0; the read-only query left the same connection
  epoch and IDLE state. This check did not start recording or change clipboard
  contents.
- Production firmware compiled with zero compiler diagnostics. The build report
  separately records 38 CMake/Kconfig configuration warnings; these are not
  represented as a warning-free configuration.
- Signed application: 924,260 bytes, below the 950,272-byte limit.

The firmware package is
`runtime/firmware-build/artifacts/clip-idle-history-production-ota.zip`
(app and network core). SHA-256:
`84259ddaa1bfbf063c46c81ea66ed504cffc43a3d189a511b67be529901bf726`.
The signed application SHA-256 is
`7434b3c51eae1eb25a17a581eeef1a03809fcb3ef7a038ea94a73c14f9b435d3`.

The isolated NCS 3.3.0 / ARM64 Zephyr SDK 0.17.0 environment, verified MCUboot
patches, reproducible build script and logs are in `runtime/firmware-build/`.
Source diff: `runtime/clip-idle-history.patch`. Host deployment records are in
`docs/hardware-history-deployment.json`,
`docs/hardware-history-windows-deployment.json` and
`docs/hardware-history-electron-results.json`.

## Approved USB firmware installation

The user approved package SHA-256
`84259ddaa1bfbf063c46c81ea66ed504cffc43a3d189a511b67be529901bf726`
and confirmed Recovery Mode. The charging base was connected to this Windows
computer. Recovery enumerated as VID:PID `2886:8069` on COM9 and COM10; read-only
image listing succeeded on COM9 and timed out on COM10. COM9 reported the previous
application version 0.1.5 before upload.

The executed command used the verified local package and isolated Python 3.12
SDK environment:

```powershell
& 'C:\Users\Ehm Ecks\AppData\Local\PineSpeak\firmware-update-venv\Scripts\clip.dfu.exe' --bootloader --port COM9 --timeout 60 'C:\Users\Ehm Ecks\AppData\Local\PineSpeak\firmware-update\clip-idle-history-production-ota.zip'
```

Both images reached 100 percent. The updater reported 1,089,992 image bytes
transferred in 89.4 seconds, application version 1.0.0 with image hash prefix
`6909f0f2c802ab11`, and a successful reset request. The stdout log completed at
14:09:09 UTC; stderr is empty. There is no erase-settings, erase-SD, factory
reset, pairing reset or programmer-recover operation in this installation.

| Image | ZIP member | Bytes |
|---|---|---:|
| Application, index 0 | `clip.signed.bin` | 924,260 |
| Network core, index 1 | `ipc_radio.bin` | 165,732 |

At 14:13:14 UTC Spark's passive observer showed connected IDLE, connection epoch
23, zero errors and four genuine `button.double_tap` events. The history gesture
capability became true. Health and button-link endpoints stayed healthy through
14:14:14 UTC. Live Link was off, so these events did not open a Windows popup or
change the clipboard; old events are not replayed when it is enabled later.

Before upload, the v0.1.5-to-v1.0.0 review verified unchanged partition maps,
bootloader configuration, required patches and signing keys. The device has
now booted the uploaded application and emitted its new gesture event. The
package updates application and network-core images, not MCUboot itself.
MCUboot remains overwrite-only; recovery from a bad future image requires USB
recovery and another image upload rather than automatic rollback.

Artifacts and evidence:

- `runtime/firmware-build/approved-history-flash.stdout.log`
- `runtime/firmware-build/approved-history-flash.stderr.log`
- `runtime/firmware-build/upgrade-compatibility-v0.1.5.json`
- `runtime/firmware-build/dfu-readiness.json`
- `runtime/firmware-build/dfu-windows-readiness.json`
- `runtime/firmware-build/post-flash-validation.json`

The modern DFU SDK environments are isolated from PineBox and the running legacy
Clip owner. Ten in-memory DFU tests passed on each host before upload. Offline
package validation checked member paths and CRCs, manifest sizes, MCUboot
headers and application size limits. This preparation did not send device
commands; the actual installation above occurred only after approval.

## Tap-to-popup latency

The desktop keeps this path warm so a double-tap does not wait on polling, a
window launch or a network request:

- `GET /button-link/{lease}/events?after=N&wait=S` (S up to 5 seconds) holds an
  empty response and answers as soon as an event is observed. Responses to a
  held request add `long_poll` and `held_seconds`. Clients that omit `wait` see
  the original behavior, and a desktop talking to an older server falls back to
  50 ms polling. Only an idle desktop holds requests; recordings and receipts
  keep short polling. Heartbeats alone renew the lease.
- Pine Box keeps one hidden, loaded spare window. It is built while the current
  popup is showing. Dismissal still destroys the visible window, except that it
  stays hidden (10 seconds at most) while its replacement is still loading.
- The newest history page is cached in memory, never on disk, and refreshed
  every 20 seconds, after a dictation finishes, and on every open. Deleting,
  tagging or correcting an entry discards it.
- PineLink and the Pine Box main process raise themselves to Above Normal.
  Task Scheduler starts both Below Normal, which starved them on a busy PC.
  Local speech recognition stays Below Normal.

Do not run `tests/test_live_link.cjs` on a PC with PineLink running unless
`PINELINK_URL` points at an unused port (for example `http://127.0.0.1:9`).
Otherwise the install tests send start requests to the live service.

## Weak or lost Bluetooth link

A tap made while the Clip is disconnected is discarded by the Clip itself. PineSpeak limits those gaps: a drop seen in the button journal triggers a reconnect at once, then every 2 seconds for 5 minutes. A command on a dead link now fails immediately instead of holding the connection for up to 42 seconds. After a brief gap only the newest page of recordings is listed, and a link that drops 3 times in 30 minutes gets fewer routine listings. Pine Box shows "Pendant disconnected" once a gap lasts 4 seconds.
