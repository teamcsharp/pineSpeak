# PinePiP voice capture

The microphone supports three gestures:

- Single click opens the recording and transcription library.
- Double click starts quick voice clipboard capture. Speak, then pause. After
  transcription finishes, the complete utterance replaces this computer's
  clipboard once. Double click again to finish early. Cancel leaves the
  clipboard unchanged.
- Right click opens the menu for explicitly enabling or disabling Live link.

Live link inserts finalized phrases into the focused editable text field on
the computer running Pine Box. It currently supports Windows fields that
expose a writable UI Automation Edit or Document control. Password fields,
read-only controls, unknown targets, held modifiers, and focus changes block
insertion. The focused field is sampled before and after event requests and
rechecked immediately before Unicode input. Moving away during a phrase
invalidates its target. A phrase whose target is uncertain is held for review
for 30 seconds; **Copy held words** explicitly copies it. Held phrases are
never replayed automatically into a new field.

Live link preserves the clipboard and never sends Enter, tabs, newlines, or
other control characters. It does not submit prompts or run commands.
Other operating systems currently report native Live link insertion as
unavailable. Quick clipboard capture uses Electron's native clipboard and
does not require the Windows UI Automation helper.

A floating activity pill shows listening, transcription, inserted/copied
text, focus-needed, and errors. It stays above the taskbar on the target
monitor and cannot take keyboard focus. Its X stops capture or dismisses a
completed result. The pill receives status only, with no transcript text.

Capture begins only after an explicit gesture. Live link and quick capture
are mutually exclusive. The Clip disconnecting, Pine Box reloading or
closing, a renderer failure, or losing the service connection stops the
desktop link. Capture does not restart automatically when the Clip returns.
The service lease also expires when heartbeats cease.

The silence delay slider applies to Live link and quick capture. It defaults
to 1.5 seconds, accepts 0.02 through 4 seconds, and is saved per desktop.
Changing it updates an active lease without restarting capture.

Quick capture stops at the first speech pause or after 30 seconds, then
waits for admitted transcription segments to finish. Silence, cancellation,
and capture failure do not replace the clipboard. Available partial text
from a failed capture can be reviewed through **Copy held words**.

## Native integration

Copy these files alongside desktop main.js:

- pinespeak-live-link.cjs
- pinespeak-live-input.cs
- pinespeak-activity.html
- pinespeak-activity-preload.cjs

Install the module with the existing authenticated get/post helpers,
ipcMain, getWindow, userData, Electron clipboard, BrowserWindow, screen, and
app. It binds main-window lifecycle events lazily on the first authorized
renderer IPC, so installation before window creation is supported.

The Windows helper source is compiled with the installed .NET compiler into
the current user's writable Pine Box data directory. Its cache name includes
the current source hash. Pine Box never runs a native binary from the shared
source tree. Compilation and the helper's non-input selftest occur before
Live link starts.

The main renderer preload exposes:

- pinespeakLiveStatus()
- pinespeakLiveSetEnabled(boolean)
- pinespeakLiveSetSilence(seconds)
- pinespeakLiveSetUiBlocked(blocked, source = "popup")
- pinespeakLivePendingText(), resolving a plain string
- pinespeakQuickCapture(), starting or finishing quick capture
- pinespeakQuickCancel()
- onPinespeakLiveState(callback), returning an unsubscribe function

The isolated activity preload exposes only getStatus(), onState(callback),
and stop(). Main-window and widget IPC each check their exact sender.

A full desktop reconstitution/relaunch is needed to load changed main-process
or preload code; updating renderer JavaScript alone cannot install native IPC.

## Verification

Run:

~~~sh
node --test tests/test_live_link.cjs
.venv/bin/python -m pytest tests/test_pinebox_bridge.py tests/test_agent_session.py -q
~~~

Controller tests use synthetic event streams, focus providers, and clipboards.
They do not capture audio or type into user applications. The Windows helper
also supports a selftest request that checks native input struct layout and
text restrictions without inspecting focus or sending input. Actual hardware
dictation and editable-field compatibility still require a user-driven trial.

Silence delay: POST start accepts silence_seconds (finite numeric 0.02-4 inclusive, default1.5) for dictation and clipboard. POST /live-link/{id}/settings with { "silence_seconds": 1.5 } updates an active phrase immediately; owner identity and both write/device scopes are required. Start, heartbeat, settings and stop lease views echo silence_seconds; settings events carry the new value. No microphone activation occurs when changing the idle native preference.
