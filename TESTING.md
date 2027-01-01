# Testing and acceptance

Run .venv/bin/pytest -q for isolated tests. Tests use temporary databases/files, mock device HTTP and an actual temporary MCP server. They do not activate the physical microphone.

Edit history checks: `python -m pytest -q tests/test_edit_history.py
tests/test_page_history_folders.py tests/test_edit_history_clients.py` covers
paragraph attribution (including duplicates), unchanged saves, explicit activity,
date search, selection copying with assets, MCP queries, and portable version
graphs/media through page moves, exports, imports and PineLink backup.
`python scripts/notebook_edit_history_smoke.py` exercises context menus, timestamp
links, selected rich text/media, clicked-page actions, date filters, the single
toolbar row and expandable Notebooks/Requests headings in an isolated browser.
Its synthetic screenshot and results are saved under `runtime/notebook-edit-history-*`.

Notebook workspace checks: `python -m pytest -q tests/test_notebook_workspace.py`
covers workspace membership, atomic page creation, idea filtering, focus expiry,
reloads, delayed speech, duplicate delivery and native-paste suppression. Run
`python scripts/notebook_workspace_smoke.py` for the real browser flow, including
notebook/page creation, search, mode and page restoration, and simultaneous typing
and dictated paragraphs. It uses a temporary library and synthetic speech, and saves
its screenshot to `runtime/notebook-workspace.png`. The test environment must respect
the project's `mcp>=1.20,<2` requirement.

Notebook hierarchy checks: `python -m pytest -q tests/test_notebook_hierarchy.py
tests/test_notebook_folders.py` covers notebook migration, nesting and cycle
validation, subpage memberships, thumbnails, portable notebook ZIPs and relative
links, rename/move/delete, and recovery after interrupted folder writes.
`python scripts/notebook_hierarchy_smoke.py` exercises the notebook/page tree,
thumbnails, whole-tree moves/copies, export, and folder-retry feedback in a temporary
library, saving screenshots and results under `runtime/notebook-hierarchy-*`.

Sidebar checks: `python scripts/notebook_sidebar_smoke.py` uses an isolated library
and an actual browser to drag sections, move them by keyboard, reload saved order,
switch workspaces, and verify global Ideas/Removed and request counts. It also
checks that section drags cannot create PineShare entries, ordinary file drops
still work, and trash remains visible while the sections scroll. Screenshots and
results are saved under `runtime/notebook-sidebar-*`.

Notebook move checks: `python -m pytest -q tests/test_notebook_moves.py` covers
durable per-notebook ordering, preserved dates and subtree membership, migration,
gap renumbering, and atomic rejection of invalid destinations.

Notebook drag checks: `python scripts/notebook_drag_smoke.py` uses real browser
mouse drags and a temporary library. It covers request-to-notebook hover navigation,
subpage suggestions, before/after order across dates and reload, whole-subtree
transfers, invalid descendant targets, the open-page drag handle, and cancellation.
It verifies the resulting Markdown/media/3D files, preserved capture provenance,
old-folder cleanup and ZIP export. Results and screenshots are saved under
`runtime/notebook-drag-*`.

3D asset checks: `python -m pytest -q tests/test_notebook_models.py
tests/test_page_folders.py tests/test_blender_assets.py tests/test_library_backup.py
tests/test_board.py` covers resource ownership, default views, original-byte
preservation, Blender preview identity, native copy/export, page-folder round trips,
audio/ink, shared companions during page moves, backup compatibility and scoped
access. Native tests use synthetic clipboards and temporary directories.
`python scripts/notebook_models_smoke.py` runs actual WebGL loaders in a temporary
library with synthetic OBJ/MTL/texture, GLB and FBX assets, checks orbit/zoom and
saved-view restoration, rejects remote model resources, and verifies that canvas
controls never enter the saved editor HTML. It saves `runtime/notebook-models.png`.
Viewer dependencies are pinned locally by `scripts/vendor_notebook_models.cjs`;
their version and license are in `pinespeak/static/models/vendor/`.
`node tests/notebook_model_resources.mjs` checks resource resolution against the
attachment manifest, including traversal, ambiguous names and external URLs.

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

## PineLink installation, desktop copying and capture visibility

`tests/test_pinelink_notebook_session.py` checks explicit pairing, active-PC
selection, session initialization, failed pairing, local-origin restrictions and
passive status behavior using a temporary configuration and fake Spark responses.
`node --test tests/test_pinelink_install.cjs tests/test_pinelink_tray_install.cjs`
exercises the install bootstrap and Windows PowerShell helpers, including preserving
existing configuration and requiring a confirmed session before opening PineNote.
These checks do not reinstall the user's running service or exercise a physical
pendant button.

`node --test tests/test_pinelink_tray_preferences.cjs tests/test_pinelink_tray_history.cjs`
compiles the native Windows tray code. The preference check exercises default and
persisted click destinations, invalid settings and failed saves. The history
check covers JSON array parsing, rendered recent captures, full-text click-to-copy,
search races and offline behavior. Its clipboard and HTTP calls use isolated test
sinks; it does not replace the user's clipboard or operate their live tray icon.

`node --test scripts/clipboard_check.cjs` covers delayed image decoding, preserving
browser user activation, native failure reporting, rich HTML, invalid image
rejection and dispatch to the clicked embedded panel. Run
`scripts/clipboard_electron_check.cjs` with the installed Electron executable and
an output-report path to test the production sandboxed preload, IPC and native PNG
decoder. Clear `ELECTRON_RUN_AS_NODE` for that child process. With the staged
PineBox renderer present, it also sends an actual Chromium right-click through both
PiP context-menu handlers and verifies **Copy image** reaches the native menu.
All clipboard writes go to a private sink: the user's Windows clipboard is neither
read nor replaced. This does not claim a manual paste into another application.

`node --test tests/test_capture_visibility.cjs` checks the staged vidBox/PineBox
window changes: capture protection stays disabled after show, entrance graphics
remain click-through, and periodic health/status updates do not raise overlays over
capture tools. It requires the staging files and vidBox's TypeScript dependency;
without those, the tests report skips. These adapter checks do not replace a live
Discord display-share or ShareX annotation acceptance check. No running camera,
microphone, PineBox, PineLink or vidBox session is restarted by these tests.

## Pine dropdown history

`node --test tests/pinespeak-library.test.cjs` checks native/tablet History menu dispatch, including when the Clip or service is unavailable. `scripts/pinepip_menu_smoke.py` checks the tablet dropdown with literal long titles. `scripts/pinepip_history_smoke.py` uses synthetic entries, mocked clipboard/export/mutations, and the real PineBox stylesheets to exercise History browsing, search, pagination, copying, management and responsive scrolling. These checks do not access physical capture or modify the real library.

The activity-widget capture-history checks use mocked clipboard and history data. `scripts/pinespeak_activity_history_smoke.py` exercises the microphone toggle, pagination, right-side copy controls, pending/partial records, errors and compact layouts. `tests/test_live_link.cjs` covers native history IPC ownership, focus isolation, bounded requests, authoritative full-text copying, and stale-request cancellation. Real HTTP/stdio MCP tests verify retained history using isolated fake speech providers.

## Quiet physical-button Live Link

The native suite verifies that the public toggle uses a passive button watch, does not create an activity window during arming/idle/waiting/startup failure, and shows a brief receipt after a real observed recording. It covers exact clipboard fallback, insertion cancellation, stale replay rejection, overlapping recordings, quiet return to armed state, clipboard-only clients, and explicitly open History panels.

The button backend fixtures cover enabling while disconnected/non-idle/unavailable, fresh idle baselines on return, generation-filtered old events, heartbeat ownership, and zero recording commands from enable/reconnect. Normal recording synchronization remains separate. Browser fixtures verify the single Live Link menu control, no forced focus on enable, responsive activity/history, quick-capture-only silence wording, and rejection of enable against a pre-update native host. These tests use fake devices, text and clipboard adapters; they do not capture audio or type into real applications.

The startup regression suite models a screen getter that throws before Electron readiness, deferred display listeners/window creation, latest-state replay, quiet armed startup, and shutdown cancellation. `scripts/pinespeak_electron_startup_check.cjs` also runs under the existing Windows Electron executable against a source or installed module. It uses an isolated temporary user-data directory and fake device, field and clipboard adapters, requires zero windows during arming, and exits after readiness verification. Pass a report path and optional module path. It does not launch or terminate the user's PineBox process.
