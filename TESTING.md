# Testing and acceptance

Run .venv/bin/pytest -q for isolated tests. Tests use temporary databases/files, mock device HTTP and an actual temporary MCP server. They do not activate the physical microphone.

Coverage includes:
- Concurrent deduplication/claiming and restart recovery.
- State-transition races, cancellation constraints and edit preservation.
- Rejection of stale transcription publication.
- Read/write/device authorization, malformed parameters and path protection.
- Firmware-clamped session pagination, repeated pages, verified already-synced manifests and incomplete sync.
- Legacy import idempotency, malformed metadata, file integrity and Range audio.
- Device inventory size/count mismatch, stale merged OGG packets, preservation of flagged legacy text and clearing the warning after successful verification.
- Inference failure persistence.
- Eight repeated away/return cycles with a one-attempt limit, durable offline waiting and restart preservation.
- Mid-transfer disconnect recovery, deduplication, cancellation and source-validation failures staying final.
- Busy-recording retry budgets, stale status, presence polling during inference and operation-lock exclusion.
- Automatic away-to-return discovery, synchronization, indexing, transcription and completion-event publication with isolated fake providers.
- Local inference continuing while an existing-owner presence request remains pending.
- Real MCP HTTP and stdio initialization, tool calls, resources and scope denials.

scripts/test_sdk_patch.py validates the installed SDK compatibility patch without Bluetooth. scripts/ui_smoke.py uses existing ARM64 Chromium and Playwright to check live navigation, unsaved edit preservation, authenticated audio without autoplay, mobile overflow and disconnect cleanup. Screenshots stay in ignored runtime/screenshots because the UI can contain private user data.

Live acceptance results are recorded in docs/VALIDATION.md. Service restart is tested without rebooting the whole Spark. A full host reboot and physical remote record/start-stop sequence require an appropriate user-controlled hardware window; do not describe those as tested when only the daemon was restarted.

December 25 presence regression command: .venv/bin/python -m pytest -q tests/test_presence.py tests/test_service.py. This verifies service behavior with fake hardware and temporary repositories; it does not substitute for physically carrying the Clip out of range and back.

The complete December 25 backend suite passed 22 tests: .venv/bin/python -m pytest -q tests/test_inbox.py tests/test_presence.py tests/test_service.py. Inbox tests cover registration takeover denial, write/read scope enforcement, heartbeat expiry, offline queueing, bounded inputs, source text preservation, sender/recipient-only receipts, owner-only claims/acknowledgements, restart persistence, concurrent idempotent claims and absence of draft text from shared events. Actual official MCP HTTP calls exercise all seven inbox tools; stdio confirms destination discovery and foreign-inbox denial. Three dependency deprecation warnings remain (Starlette/httpx and the SDK's older streamable HTTP client alias).

## Live link fixtures

Run .venv/bin/python -m pytest -q tests/test_live_link.py tests/test_presence.py for synthetic RTC and reconnection coverage. Stage SDK code with scripts/prepare_rtc_sdk.py, then run scripts/test_rtc_sdk.py in the existing Clip SDK virtual environment. These commands do not activate microphones. See [Live link](docs/LIVE_LINK.md) for exact lifecycle coverage and hardware acceptance limits.

Management coverage: tests/test_management.py exercises temporary schema migration, exports, Trash visibility/restore, atomic job races and resync suppression, plus fake-device confirmation/permission/source/activity guards. Silence fixtures in tests/test_live_link.py cover20ms,1.5s default,4s maximum, active-phrase updates, owner/scope checks and nonfinite/out-of-range rejection. No real deletion or capture occurs.

## MCP applications and terminal lifecycle

`tests/test_mcp_dictation.py` exercises actual official SDK HTTP and stdio transports
against isolated REST, fake Clip and fake Whisper providers: both dictation modes,
permissions/ownership, timing metadata, final-text delivery, resources and library
management. `tests/test_dictation_client.py` covers the deterministic consumer's
heartbeat concurrency, cancellation, cursor validation, final draining, callbacks,
metadata and physical disarming. `tests/test_service_control.py` covers guarded
systemd actions, already-down idempotence, repair preservation, private paths and
installer validation using mocked commands and temporary files.

`scripts/mcp_application_live_check.py` only initializes MCP sessions and reads
capability/configuration/service data through both transports. It does not start
capture, fetch transcript text or change recordings. `pinespeak_status --json`
provides a read-only deployed diagnostic. Real up/down/restart acceptance is run
only while the controller's busy guard confirms that it can proceed.

## Pine dropdown history

`node --test tests/pinespeak-library.test.cjs` checks native/tablet History menu dispatch, including when the Clip or service is unavailable. `scripts/pinepip_menu_smoke.py` checks the tablet dropdown with literal long titles. `scripts/pinepip_history_smoke.py` uses synthetic entries, mocked clipboard/export/mutations, and the real PineBox stylesheets to exercise History browsing, search, pagination, copying, management and responsive scrolling. These checks do not access physical capture or modify the real library.

The activity-widget capture-history checks use mocked clipboard and history data. `scripts/pinespeak_activity_history_smoke.py` exercises the microphone toggle, pagination, right-side copy controls, pending/partial records, errors and compact layouts. `tests/test_live_link.cjs` covers native history IPC ownership, focus isolation, bounded requests, authoritative full-text copying, and stale-request cancellation. Real HTTP/stdio MCP tests verify retained history using isolated fake speech providers.

## Quiet physical-button Live Link

The native suite verifies that the public toggle uses a passive button watch, does not create an activity window during arming/idle/waiting/startup failure, and shows a brief receipt after a real observed recording. It covers exact clipboard fallback, insertion cancellation, stale replay rejection, overlapping recordings, quiet return to armed state, clipboard-only clients, and explicitly open History panels.

The button backend fixtures cover enabling while disconnected/non-idle/unavailable, fresh idle baselines on return, generation-filtered old events, heartbeat ownership, and zero recording commands from enable/reconnect. Normal recording synchronization remains separate. Browser fixtures verify the single Live Link menu control, no forced focus on enable, responsive activity/history, quick-capture-only silence wording, and rejection of enable against a pre-update native host. These tests use fake devices, text and clipboard adapters; they do not capture audio or type into real applications.

The startup regression suite models a screen getter that throws before Electron readiness, deferred display listeners/window creation, latest-state replay, quiet armed startup, and shutdown cancellation. `scripts/pinespeak_electron_startup_check.cjs` also runs under the existing Windows Electron executable against a source or installed module. It uses an isolated temporary user-data directory and fake device, field and clipboard adapters, requires zero windows during arming, and exits after readiness verification. Pass a report path and optional module path. It does not launch or terminate the user's PineBox process.
