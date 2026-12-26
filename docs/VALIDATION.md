# Spark deployment validation

Deployment dates: December 24-25, 2026. Host: lilspark (10.89.1.246), ARM64 Linux.

## Verified

- PineSpeak installed in /home/ehm_eckx/pineSpeak and enabled as a systemd service on port 8179.
- Twelve existing recordings and transcripts adopted without retranscription or modification of the legacy transcript files.
- Existing Clip Control remains the sole Bluetooth owner. Existing Whisper.cpp remains the inference provider.
- Legacy respeaker-sync scheduler disabled. PineSpeak owns discovery and persistent synchronization jobs.
- Ten automated tests passed, including concurrent claims, deduplication, restart recovery, edits, stale result rejection, permissions, pagination, complete/incomplete SDK responses, audio validation, ranges and real MCP HTTP/stdio interoperability.
- Live REST authentication, HTTP Range playback and durable SSE replay passed.
- The running spark-agent container successfully consumed the repository using a separate read-only PineSpeak credential.
- Live MCP initialization, 22 tools, resource access and denial of device actions to a reader passed.
- Real FFmpeg preprocessing and existing Whisper inference completed in an isolated temporary repository using one second of generated silence. The result artifact and completion event were verified; personal recordings were not changed by this test.
- Headless ARM64 Chromium checks passed for navigation, unsaved edit preservation, authenticated audio without autoplay, mobile overflow and credential clearing on disconnect.
- A PineSpeak-only restart preserved all twelve recordings while both existing provider process IDs stayed unchanged.
- Pine Client source and live desktop/control-panel templates contain the PineSpeak entry point.

Machine-readable evidence: acceptance-results.json, restart-results.json and hardware-results.json. UI screenshots are under ignored runtime/screenshots because they may show private library data.

## Hardware observations

The Clip initially could not be discovered, then automatically reconnected. PineSpeak read IDLE state, battery information and the session inventory. Existing synchronized sessions exercised an SDK response path that omits the complete field. The adapter now accepts that explicit already_synced status only with a consistent nonempty chunk manifest; explicit incomplete responses remain rejected.

The oldest session began a real Bluetooth download, but the connection dropped before file completion. A final independent audit found its existing local chunk contains 294781 bytes while the device reports 389496. Its imported text is preserved with verification_error; playback and retranscription are blocked pending a correct sync. The other eleven sessions completed reconciliation and passed exact encoded-packet comparison between OGG and raw chunks. The queue exposes bounded retries and manual retry for source/processing failures. The subsequent December 25 presence update adds durable waiting_for_device and automatic resumption for connection loss. This is not a passed end-to-end physical recording test.

## Not verified or implemented

A full host reboot and physical microphone start/stop/bookmark sequence were not verified during this deployment. Service enablement and daemon restart were verified separately. The previously incomplete session subsequently completed, as recorded in the follow-up below.

Standalone Windows/Linux packaging, WinRT Bluetooth, native tray/global hotkeys/deep links, remote clipboard delivery, segment merge/split, SRT/VTT exports, additional inference providers and semantic processing remain follow-on work, as recorded in IMPLEMENTATION_PLAN.md.

## December 25 presence update: code validation

The backend now exposes cached connection/freshness fields and polls through the existing Clip owner while local inference runs. Device jobs persist across time away and resume automatically on confirmed return. Source-validation failures and cancellations stay final. Review also removed a scheduling wait that could delay local transcription behind a slow presence check.

Behavioral regression tests cover repeated absence beyond the normal retry budget, mid-transfer loss, restart preservation, cancellation/deduplication, busy recording, stale status, lock exclusion, presence during inference, local inference during a slow presence request, and an isolated automatic discovery/sync/transcription/completion-event chain after return. This test evidence uses fake hardware; physical disappearance/reappearance and any subsequent live deployment are recorded separately.

## December 25 follow-up hardware audit

A subsequent read-only live audit observed the Clip in IDLE with battery 75. All 12 library entries had transcripts and device_inventory_verified=true, with zero flagged sources. The previously incomplete session 00000000000007 had completed synchronization and a subsequent transcription job. This confirms that its background transfer/reconciliation recovered; it does not establish a physically controlled out-of-range/return acceptance test for the new monitor.

## Session inbox and final backend regression evidence

The full backend command .venv/bin/python -m pytest -q tests/test_inbox.py tests/test_presence.py tests/test_service.py passed 22 tests in 18.46 seconds with three dependency deprecation warnings. The inbox tests use isolated repositories and fake recipient identities. Actual MCP HTTP/stdio interoperability was exercised against a temporary service, including owner-bound registration, draft send/read/claim/acknowledgement and foreign-inbox denial. No command execution or chat submission is part of delivery. These results validate code; deployment of the new routes and recipient credentials is recorded separately by the integration work.

## RTC implementation verification

The same-owner RTC extension and opt-in Live link/quick capture backend were tested with synthetic PCM, fake device/HTTP transports, and staged legacy SDK imports. No live microphone capture was started during implementation or deployment testing. Event-driven native insertion and clipboard delivery require an explicit user capture gesture for hardware acceptance. See [Live link](LIVE_LINK.md) for the tested contract and bounded lifecycle.

Final pre-deployment verification on December 25, 2026: the staging script regenerated runtime/rtc-stage/patches.json; the SDK virtual environment ran scripts/test_rtc_sdk.py successfully (actual staged command guard, task ownership, notification tap, route installation and idle import). The complete command .venv/bin/python -m pytest -q passed 54 tests in 23.61 seconds, with three existing dependency deprecation warnings. This includes sixteen RTC tests and the physical RECORDING/PAUSED-to-IDLE immediate discovery test. Independent review findings for delayed final audio, full inference queues, bounded startup, disconnect during stop, and concurrent empty-page stop were fixed and covered. Installed SDK deployment and hardware acceptance are separate from these fixture results.

A post-deployment read-only diagnosis found BlueZ still reported the known Clip Connected=true and ServicesResolved=true while the restarted SDK's raw-address Bleak discovery reported DeviceNotFound. This identified an existing owner-restart recovery defect, not evidence that the Clip was physically absent. A minimal cached BLEDevice adoption and graceful existing-device shutdown repair was staged against the installed RTC SDK hashes; scripts/test_rtc_sdk.py passed all new fake-cache/cleanup cases without scanning or connecting. Actual adoption acceptance is recorded separately by the deployment owner.

## Saved-library management and silence control

Final pre-deployment command .venv/bin/python -m pytest -q passed 84 tests in 29.29 seconds, with three existing dependency deprecation warnings. Coverage includes schema2-to3 preservation; reversible Trash visibility, restoration and export; atomic job/Trash exclusion, pending cancellation, retry/reimport suppression; strict explicit per-session device confirmation, both scopes, saved-file/hash/inventory verification, active recording/live/sync rejection, failure/absence idempotence, and restart reconciliation without replaying deletion. The bridge integration also exercises real synthetic-backend Range playback, export, edit, Trash/restore and file preservation.

Silence-delay fixtures verify the exact20ms minimum,1.5-second default,4-second maximum, an active phrase changing settings, owner and scope enforcement, start/settings echo, and invalid nonfinite/out-of-range/boolean values. Both docs/LIVE_LINK.md and integrations/LIVE_LINK.md describe the new start/settings contract. These tests use fake devices and temporary repositories; no real device session or saved recording was deleted, and no microphone was activated. This backend change requires no additional SDK patch. Deployment must back up the database before the additive schema3 migration.
