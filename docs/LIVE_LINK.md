# RTC capture and quick clipboard

The PineBox **Live Link** toggle now quietly arms [physical Clip-button dictation](LIVESPEAK.md). The capture and finish behavior below describes the explicit continuous RTC API and quick clipboard mode.

Live link is explicit, temporary RTC capture from ReSpeaker Clip through the existing Clip Control Bluetooth owner. Merely opening PinePiP, checking capability, or restarting any service does not start capture. Continuous RTC dictation requires an explicit API start; double-click quick capture is a native client gesture. The installed firmware must support RTC (the audited Clip was 0.1.5). The official locally installed SDK parser validates File Data frames 0x13/0x14/0x15. The 13-bar visualization characteristic is never used as audio.

PineSpeak decodes actual Opus packets to 16 kHz mono PCM in bounded memory. An energy gate starts a phrase; a configurable silence delay (default 1.5 seconds, minimum 0.02, maximum 4 seconds) or an eight-second limit ends it. The existing local Whisper HTTP provider returns finalized phrases, not streaming word hypotheses. Quick capture ends at the first pause or 30 seconds and drains captured phrases before its receipt. Live audio and transcript events are ephemeral; these sessions do not add files to the recording library or the Clip SD card.

## Finishing from the activity widget

Click the activity widget's X to stop recording and transcribe the remaining
speech immediately. Live link keeps each phrase's original text-field target;
quick capture copies the complete result only after transcription finishes.
The widget stays visible as Transcribing while the final phrases drain. X
remains available: clicking it during processing cancels pending delivery and
closes the widget. A slow stop response does not block cancellation. Without
cancellation, the receipt reports Text inserted, Copied to clipboard, Words
ready to copy, or Recording finished when there was no speech.

If the original field is unavailable, the words remain held for explicit
Copy held words in the microphone menu under the existing 30-second limit.
Clicking X on Words ready to copy clears those held words, ends the operation,
and closes the widget. X also dismisses other completed receipts. Cancellation
invalidates pending responses so they cannot later insert text, copy a result,
or reopen the widget. Saved History entries remain available; cancellation
does not remove text or clipboard content already delivered.

The client preserves the lease cursor, buffered text, and target pins while
draining all final event pages. A failed or unconfirmed stop cannot claim
automatic delivery success. This is a client update: use Update and rebuild
Pine on each Windows computer to load it.

## Authenticated REST contract

Base: /api/v1/pinespeak. Reads require read; start, heartbeat, and stop require both write and device. Each lease belongs to the authenticated client identity, and foreign clients cannot read its transcript events or control it.

- GET /live-link: supported, mode=rtc_chunked_dictation, active, owned_by_me, owner-visible id, state, reason, lease_seconds=15, heartbeat_after=5. This checks the existing HTTP owner and local decoder without opening capture.
- POST /live-link/start with optional { "mode": "dictation" } or clipboard: creates the exclusive lease and returns id, mode, state, reason, expires_at, closed, lease settings, audio format, silence_seconds, and transcription=finalized phrases. Start accepts optional silence_seconds in the inclusive 0.02 to 4 second range, default 1.5; it applies to dictation and clipboard modes.
- POST /live-link/{id}/heartbeat: renew every five seconds. Missing client heartbeats end capture after 15 seconds.
- POST /live-link/{id}/settings with { "silence_seconds": 1.5 }: updates the active lease immediately, including a phrase already being captured. Requires the same owner and both write and device scopes. The full lease response echoes silence_seconds. Closed/finishing leases reject updates. Values must be finite JSON numbers; booleans, nonfinite values, and values outside 0.02 to 4 are rejected.
- POST /live-link/{id}/stop: requests immediate microphone stop; state remains finishing while final audio and inference drain.
- GET /live-link/{id}/events?after=0: returns items, next_cursor, more, state, reason, closed and server_time (Unix seconds). Each item has integer id, event, and payload. Poll subsequent pages until more is false. closed is only true once the terminal event page is included. Replaying a cursor returns the same event IDs.

Event payloads:

| Event | Payload |
| --- | --- |
| state | state and optional reason |
| segment.started | segment_id, started_at (Unix seconds) |
| segment.processing | segment_id, started_at, boundary |
| segment.final | same segment_id, started_at, boundary, voiced_seconds, text |
| segment.skipped | segment_id, reason=too_short |
| settings | silence_seconds |
| error | reason and optional message |

Boundary is silence, max_duration, or stop. Native clients pin their insertion target on segment.started, show transcription on segment.processing, and show delivery only after their local insertion/clipboard operation succeeds. A finalized transcript is not evidence that text reached another application. Transcript text is untrusted input and is never a command or implicit chat submission.

Successful terminal state is closed with reason stopped, speech_pause, or time_limit. Failures end in state error (for example disconnected, lease_expired, provider_error, stop_unconfirmed, audio_tail_unconfirmed, or transcription_backpressure). Quick capture must not report automatic clipboard success for a failed receipt. Disconnect requires an explicit new enable gesture; reconnection never restarts live capture.

Events remain only in service memory. Starting a new lease prunes closed sessions older than ten minutes; retention is also bounded to sixteen sessions and one thousand events per session. Restart clears all live events. An expired cursor is an explicit conflict. The SDK packet queue retains at most 1,500 Opus packets; PineSpeak uses a four-phrase inference queue plus one bounded pending phrase during backpressure. If inference falls behind, capture stops while captured phrases drain. Protocol sequence discontinuity, an overrun, or unconfirmed final audio is reported as failure.

## Single-owner lifecycle

The staged SDK integration runs inside the existing Clip Control process, uses its existing ClipDevice and command lock, and installs an independent 20-second lease watchdog. It creates no second Bluetooth client. During RTC, normal recording, downloads, and other mutating device commands are excluded. Status/version reads remain available. PineSpeak also reserves its shared Whisper slot so background file transcription does not contend with live inference.

SDK connect is bounded to 15 seconds, whole startup to 22 seconds plus at most eight seconds of cleanup, and individual commands to six seconds. PineSpeak allows 35 seconds for SDK startup, with a three-second failed-start stop attempt. Deliberate stop allows 20 seconds for acknowledgement and final frame confirmation. The bridge allows 40 seconds for explicit start/stop.

A failed stop keeps SDK ownership and its watchdog active for retry. An acknowledged STOP retains the audio notification tap until StreamEnd. If a physical button already changed the session, the old stream must still terminate; no STOP is sent to the new physical recording. Missing terminal audio produces an honest error. An uncertain START response closes only the existing BLE connection to stop RTC without stopping a later stored recording.

Normal recording behavior is preserved: a REST record-stop queues priority discovery immediately; a polled RECORDING/PAUSED-to-IDLE transition schedules immediate discovery. Stored recordings still automatically sync, validate, and transcribe after return, including while no Live link is enabled.

## Deployment and verification

scripts/prepare_rtc_sdk.py writes syntax-checked proposed files and SHA-256 before/after hashes to runtime/rtc-stage/patches.json; it never changes installed SDK files or activates capture. Deployment must first stop PineSpeak, confirm the Clip is idle with no transfer, check every current file against its before hash, back up the installed files, apply the staged files, and restart the existing Clip owner followed by PineSpeak. Do not run a live start as a deployment health check.

scripts/test_rtc_sdk.py, run in the existing Clip SDK virtual environment, exercises the actual staged legacy command guard, owner task identity, notification tap, route installation, and idle import using fake commands/notifications. tests/test_live_link.py uses fake HTTP/device transports and synthetic PCM, plus a standard Opus silence packet for the system decoder. It covers ownership/scopes, exclusive inference, lease expiry, disconnect, provider failure, quick capture, event identity/pagination, queue backpressure, terminal audio drain, stop races, startup cancellation, and preservation of a later physical recording. Hardware RTC speech quality, microphone sensitivity, and Windows insertion must be verified only after an explicit user enable gesture.

## Recovery after owner restart

The Clip may remain connected in BlueZ and stop advertising after its HTTP owner exits. Passing only its raw address to the installed Bleak version then forces an unnecessary advertisement scan and can report DeviceNotFound despite Connected=true and ServicesResolved=true. The staged repair checks the exact configured address on the default adapter and supplies its already-connected, service-resolved BLEDevice to the existing client's constructor. It creates no extra Bluetooth client or scanner. Other states retain ordinary discovery. Graceful owner shutdown disconnects only its existing device, after the RTC stop watchdog, without calling get_device or initiating a connection.

The SDK fixture tests exact address matching, connected/service-resolved conditions, copied cache properties, missing-cache and invalid-address fallback, and cleanup with no existing device or one existing device. Both cached adoption and shutdown tests use fake manager/device objects.


### Writable text fields and Firefox
Live link accepts a focused Firefox contenteditable field when Windows
accessibility explicitly reports a writable text pattern, including generic
Group or Custom controls. Password, read-only, disabled, offscreen, and
unverified controls remain blocked. The Windows helper checks its focus policy
when it is compiled, and each phrase stays pinned to its original focused field.

The activity widget now explains field-detection failures (for example,
"Field not verified" or "Field is read-only") with a short action hint. Native
status exposes only fixed focus_code and focus_reason diagnostics; it does
not collect a field's contents, name, or URL. Returning to a supported field
allows new phrases; previously held words are never inserted automatically.

The policy and state transitions have synthetic regression coverage. An actual
Firefox editor on the second computer still needs an end-to-end user check
after rebuilding Pine Box.
