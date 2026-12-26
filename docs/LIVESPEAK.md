# Live Link: quiet dictation from the Clip button

Live Link is an armed state on the computer where you enable it. Enabling it does not record audio, open the activity popup, or require a text field to be selected. The former liveSpeak option and Live link toggle are consolidated into one **Live Link** control.

## Use it

1. On the intended Windows PC, press **F5 while in PinePiP**, fully reopen PineBox, or select **Update and rebuild Pine** to load the current native client. A refreshed renderer refuses to enable quiet Live Link on an older native host, so it cannot accidentally start the former continuous capture.
2. In the microphone's right-click menu or **Pine > pinespeak**, enable **Live Link**. It stays quiet while waiting, including when the Clip is away. Only one computer can be armed at a time.
3. Click inside the field you want to dictate into. With the Clip idle, hold its recording button for about one second, then release to start recording. Only that newly observed recording opens the activity widget.
4. Speak, then hold the Clip button for about one second to stop, or pause your speech while connected. With Live Link armed and connected, fresh audio-level telemetry triggers a guarded stop after the selected silence delay. The widget shows syncing/transcription while Spark processes the saved clip.
5. Keep the original field focused. The client inserts the transcript into that field and shows a short confirmation. If the field cannot be verified, focus changed, or insertion fails, the complete transcript is copied to this computer's clipboard instead. No Enter key or message submission is sent.
6. Live Link remains armed for the next recording. You can start another physical capture while previous text is processing; completed transcripts are delivered in recording order. The widget hides once activity and its brief receipt finish.

If the field adapter is unavailable but the local clipboard works, Live Link can still capture through the physical button and copy the result. A failed clipboard write leaves a visible error and the saved recording remains accessible through History. Opening History is an explicit action and keeps its panel visible until closed.

The **Silence before transcription** slider applies to Live Link and quick capture: default 1.5 seconds, range 0.02 to 4 seconds. The physical Clip sends coarse audio-level updates about every 0.2 seconds, so its pause timing is approximate and can add a few tenths of a second. Missing telemetry is never treated as silence, and speech must have been observed first. **Record to clipboard** remains a separate RTC capture action and cannot run at the same time as an armed Live Link watch.

A single button click adds a bookmark; a double-click pauses or resumes an active recording. Out of range, silence does not stop recording: use the hold-to-stop action. [Offline recordings](OFFLINE_RECORDINGS.md) explains automatic library collection without Live Link.

The toolbar microphone stays visible and clickable during recording, processing, device absence, and temporary status errors. Its color and tooltip report the current state; History and Copy latest words remain reachable.

## Turning it off and returning to range

Turn off **Live Link** in the menu to disarm this computer. The activity widget's **X also disarms the computer link only** in physical-button mode. It does not stop an SD recording; hold the Clip button for about one second to stop it. In Quick clipboard or an explicit RTC API capture, X stops an active recording and begins transcription. During processing, another X cancels pending delivery. On held words or a completed receipt, X clears the current operation and closes the widget. Saved recordings and History entries remain available.

Brief observer or network errors are retried within the same live lease. A connection gap revokes every field target but keeps bounded ownership of recordings started while this computer was watching. After a fresh stable return inventory verifies their completion, their words can reach this computer's clipboard even if the stop happened out of range. This does not infer a stop timestamp or insert into whatever field is focused later.

For recordings made entirely out of range, PineSpeak first needs a complete device inventory taken after Live Link was enabled. It requests that baseline promptly through the regular idle worker. A later stable inventory can then prove which recording IDs are new during the same continuously renewed lease. A single proven new recording is clipboard-only. If several entirely offline IDs arrive together, all are synced and transcribed into History, with a notice instead of guessing which is latest. Missing baseline, reused IDs, ambiguous inventory, or a return more than one hour after the gap means History-only access. Do not assume the device clock or discovery order proves which of several offline clips was spoken last.

When the exact previously owned recording returns while still recording, PineSpeak may restore passive observation using its original device-start proof. After an actual Bluetooth connection change, audio-level history is cleared: new speech and a fresh silence interval are required before an automatic stop. A temporary HTTP observation outage within the same unchanged connection may preserve already-fresh, continuous telemetry for that exact owned recording. No pause can be detected while the Clip is physically out of range; hold its button for about one second to finish there. Unknown ongoing recordings are never adopted for field insertion.

PineSpeak continues normal discovery, synchronization and library transcription independently. Closing/restarting the client or losing its heartbeat ends the lease; enable Live Link again on the intended computer. A watch that closes because of an unrecoverable service error also needs explicit re-enabling.

## Limits and verification

The existing Clip SDK owner passively observes recording state notifications;
enabling Live Link does not issue a recording command or create another
Bluetooth connection. Commands sent through that owner are excluded from
button-origin routing. The firmware does not identify whether an unsolicited
recording transition came from the physical button or a separate USB/serial
controller. A direct USB/serial recording command can therefore appear to be a
physical button press. Avoid simultaneous external recording control while
Live Link is armed.

Automated checks cover routing, focus pinning, clipboard fallback, quiet arming and reconnect baselines, the passive observer,
and widget states. The user's physical test produced a saved transcript but delivered it to neither the field nor the clipboard. Investigation identified a reset that filtered the start before the desktop consumed it. Synthetic Python-to-native checks cover the resulting clipboard-only recovery; successful delivery on the user's actual Windows PC still needs confirmation after the updated service and client are loaded.

[scripts/livespeak_live_check.py](../scripts/livespeak_live_check.py) performs
read-only deployed checks. It reads two SDK observer snapshots, authenticated
service and Pine Box status, advertised capabilities, service activity, and
library counts. It does not enable a watch, start/stop recording, read audio,
send transcript text, or insert text. Its report excludes credentials,
recording contents, and lease identities.

## Integration contract

Use `/api/v1/pinespeak/button-link` directly with a scoped PineSpeak credential,
or `/api/pinespeak/button-link` through Pine Box's existing authentication.
Status is a read-only GET; it never returns the active computer's lease ID.

- POST `/start` with a fresh local `client_instance` (16-128 letters, digits,
  underscores or hyphens) explicitly arms one computer and returns its private
  lease ID. If the Clip is absent or already recording, the watch waits for a connected idle baseline. Read, write and device scopes
  are required.
- Optional `silence_seconds` on start defaults to 1.5 and accepts finite numbers from 0.02 to 4. POST `/{id}/settings` with the same field updates an owned active watch. The MCP equivalent is `pinespeak_live_speak_settings`.
- POST `/{id}/heartbeat` every five seconds keeps the 15-second lease alive. Native renewal runs independently of focus probing and event reads.
- GET `/{id}/events?after=0` returns cursor-based events with `server_time`.
  `recording.started`, `recording.stopped`, `processing`, `transcript.final`, and
  `recording.failed` retain the same `session_id` and `segment_id`.
- POST `/{id}/stop` ends routing only. It never sends a stop command to the Clip.

Clients must reject closed watches and deduplicate finals. Every connection gap revokes field pins. A watch.reset may carry retained_segments for pending metadata, but those captures are clipboard-only. A final can carry either observed_capture (both edges observed) or continuity_capture (completion verified after a gap); never infer a field target from either proof. Validate the current owned lease, event ordering, finite timestamps against server_time, fixed proof expiry, and clipboard_only.

The continuity proof contains basis (observed_start or inventory_delta), claimed_at, completed_at, order_event_id, expires_at, and clipboard_only=true. capture.pending announces a clipboard-only candidate; recording=true means an exact owned recording resumed passive observation, not a fabricated new start. Recording ownership across a gap lasts at most one hour; final delivery proof lasts ten minutes and replay cannot extend it. Closed/expired/new leases cannot inherit the former computer's routing. Background import and saved History remain independent and durable.

See [PHYSICAL_RECOVERY.md](PHYSICAL_RECOVERY.md) for consumer rules. A single offline recording uses the pre-gap/baseline cursor for clipboard ordering, so a late discovery cannot replace newer live words. Multiple unknown offline recordings discovered together remain in History rather than receiving guessed chronological order.
