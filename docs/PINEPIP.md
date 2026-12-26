# PineSpeak in PinePiP

For the microphone menu's **Copy latest words** action and adjacent **Capture history** icon, see [Copy latest Clip words](LATEST_WORDS.md). The retrieval action waits for the newest stored Clip recording to sync and transcribe, then copies locally; **Record to clipboard** remains a separate new-capture action.

Saved transcripts can also be browsed through **Pine > pinespeak > History...**. See [Transcription history](HISTORY.md) for copying, search, scrolling and management.

The top bar reserves its far-left slot for the microphone and moves the existing Spark/dialogue dot right. The microphone appears when the Clip is connected. Saved recordings remain accessible while the Clip is away through the main right-click menu's **pinespeak** section and the popup catalog's **PineSpeak voice clipboard** entry.

## Recordings and transcripts

Single-click the mic to open **PineSpeak Manager** in its own desktop window. Drag its title bar to move it beyond PinePiP, drag an edge or corner to resize it, or maximize it for more room. Opening it again brings the same window forward. **Library** contains synchronized recordings; **While away** groups recordings collected after reconnecting; **On Clip** shows the device inventory. **Trash** contains saved recordings you can restore. Search, select, edit locally, and choose **Copy text** to copy to the computer running Pine Box. Browser and tablet clients keep the in-app manager.

New recordings synchronize and transcribe after capture or reconnection. Stopping a recording requests synchronization immediately. The newest finished transcript opens automatically unless the current text has local edits; in that case **New transcript ready** lets you switch deliberately. Names use the first words of the effective transcript and the device session number, so similar recordings stay distinguishable.

The library and transcript pane use the available window space and scroll independently; compact layouts stack the panes. Both the window X and the manager's close button hide the desktop manager while retaining its selection and unsaved edits until Pine Box exits or the manager reloads. Reopening restores it; its position and size are remembered on this computer. Hidden windows pause polling and audio playback. **Save edits** persists the effective transcript in PineSpeak. **Audio & library tools** provides explicit playback, audio/text export, and Trash controls. The text export uses the current draft, while Copy text always copies the visible text.

Live Link stays armed when the manager opens or closes. While you work in the manager, its controls are excluded from automatic dictation delivery. Switch focus to another application to continue dictation there while leaving the manager open.

The main right-click **pinespeak** section provides Library, On Clip, Trash, recent recordings with copy/transcribe/export actions, device sync and recording controls, Quick capture, and Live link. PineTab exposes the same section in its PiP settings panel. Device-away state keeps saved material accessible.

Moving a library item to Trash retains its audio and transcript for restoration and prevents automatic reimport from bringing it back. Deleting a recording from the physical Clip requires a separate confirmation and a verified saved local copy; that saved copy is left intact. No menu hover or opening action starts playback, capture, transcription or deletion.

Desktop exports use the native Save As dialog, with bounded streamed audio and temporary-file cleanup on failure. Android uses Pine Box's native Downloads/MediaStore tools; browser clients use a bounded audio download. Native playback buffers at most 32MiB; desktop audio exports permit up to 512MiB.

## Quick clipboard capture

Double-click the mic to capture speech from the ReSpeaker Clip. Pause briefly to finish, or double-click again to finish early. PineSpeak transcribes the capture and Pine Box copies the completed text to this computer's clipboard. Paste normally into any application.

The capture is limited to 30 seconds, and longer speech is processed in bounded phrases. Cancellation, an empty capture, or an error leaves the previous clipboard unchanged. Quick capture and Live link are mutually exclusive. Neither starts automatically on app launch or device reconnection.

## Live Link and activity widget

Right-click the microphone and enable **Live Link**. This quietly arms physical-button dictation on this computer: no microphone capture or activity popup starts just from enabling it. Select a text field and use the Clip's physical recording button. The widget appears when the device starts recording, then shows transcription after the recording stops. The Windows host inserts the transcript into the same verified field, or copies the full text to this computer's clipboard when the field cannot be used. It never presses Enter or submits a message. After the brief receipt, the widget hides and the link remains armed.

The **Silence delay** slider controls quick RTC capture: **1.5 seconds** by default, adjustable from **0.02 to 4 seconds** in 0.02-second steps. It saves on this computer. It does not stop physical SD recording; use the Clip button to finish that recording. Moving the slider never activates capture.

The activity window never takes keyboard focus. Password, read-only and unavailable fields are excluded from insertion. In physical-button mode the widget's X disarms this computer without stopping its SD recording. Quick capture keeps its existing stop-and-transcribe control. Click the activity microphone to browse History and copy previous text.

Native field insertion supports Windows. A desktop with a usable clipboard can still use the physical-button mode for copying. Web/tablet clients provide the library and explicit copying, without claiming native desktop insertion. See [Live Link](LIVESPEAK.md) for physical-button behavior and [RTC capture](LIVE_LINK.md) for the continuous API mode.

## Connections and destinations

Clip presence checks, recording transfers and RTC capture share the existing BLE owner. The Clip can leave and return; saved transcripts remain available and normal synchronization resumes. The physical-button Live Link watch waits quietly across a device disconnect and rearms from a fresh idle baseline; earlier/offline recordings are synced to History without being typed. A continuous RTC API capture ends on disconnection and must be started explicitly again.

Choose **Pine Box conversation** to open an editable draft, then explicitly choose **Send to Pine Box**. Registered coding/agent sessions appear in the destination selector. Sending to a session creates a durable pending receipt, which the destination claims and acknowledges. Nothing executes automatically. Connect sessions using the REST/MCP inbox or the receiver described in [AGENT_SESSIONS.md](../integrations/AGENT_SESSIONS.md).

## Installation and rollback

The sources live in integrations/. The installer patches PineStack and deployed Pine Box independently, preserving unrelated differences:

    .venv/bin/python scripts/install_pinepip.py
    .venv/bin/python scripts/install_pinepip.py --apply

It bundles the popup and conversation helper into desktop and tablet PiP JavaScript, installs the authenticated server bridge, updates styles, and installs the desktop native host, helper source and activity widget. Every changed file is backed up first under runtime/backups/pinepip-*. The detached manager adds native desktop files and preload methods, so its first activation requires a Pine Box rebuild/relaunch; a renderer-only refresh cannot load those methods. The current desktop's **Update and rebuild Pine** action loads them. Subsequent manager opens reuse the existing window.

    .venv/bin/python scripts/install_pinepip.py --rollback runtime/backups/pinepip-TIMESTAMP

Rollback refuses to overwrite files changed after installation. The dedicated pinebox-pip credential has the explicitly approved read, write and device scopes. Its token stays in live Pine Box data/integrations/pinespeak.token with mode0600 and is not sent to the renderer.

Desktop styles can update while the window remains open. Native main/preload changes require Pine Box's **Update and rebuild Pine** action, which restarts the desktop from the staged source. A renderer-only reload does not load a new native host.

## Validation

The browser fixtures use synthetic transcript text. They exercise all 54 stylesheets linked by the actual desktop shell, including 490x426, 900x500 and 320x400 windows. The hot-style regression also loads the previous JavaScript bundle to verify that the overlap correction applies to an already-open popup.

Service tests cover ownership, reconnection, recording verification, inbox delivery and MCP. Live capture tests use synthetic device packets/audio and native helper self-tests; they do not turn on the physical microphone, type into user applications, or send real conversations. Physical capture and native text insertion still need a user-triggered check after the desktop rebuild.

Machine-readable evidence is stored in docs/pinepip-*-results.json. Deployment results are recorded after the final service update.

## Deployment record ? 2026-12-25

PineSpeak and the existing ReSpeaker owner were updated while the Clip reported IDLE. The authenticated Pine Box routes are active. Both services pass their health checks; the RTC capability reports supported and inactive. No capture was started during deployment.

The final library check found 14 transcripts with 14 unique content-derived titles. All prior saved entries remain available. The dedicated credential is active and unauthenticated bridge access returns 401.

Validation: 54 Python service/bridge/receiver tests, 17 native controller tests, Windows helper compilation/selftest, staged legacy SDK integration checks, and the popup/toolbar/activity browser fixtures passed. The SDK tests use official frame decoding with synthetic packets. The native tests do not type into real applications.

Backups:
- Desktop/bridge installation: runtime/backups/pinepip-20261225T065920768889Z
- Final native patch: runtime/backups/pinepip-20261225T070128770023Z
- ReSpeaker owner patch: runtime/backups/rtc-20261225T070835225685Z

The desktop requires **Update and rebuild Pine** to load its new main/preload controls. Physical speech capture and actual Windows text insertion remain a user-triggered acceptance check after that rebuild. The activity widget was visually checked with synthetic listening/transcription/delivery states.

The installer now also detects edits made while candidates are being assembled, preventing a long syntax-validation pass from overwriting concurrent PineBox changes. An unrelated concurrent storage guard was restored from the backup after this race was detected.

### Reconnect acceptance

The final read-only live check confirmed Clip_B1FB online, connected, not stale and not busy through both PineSpeak and Pine Box. RTC support is available and capture remains inactive. The library still contains14 uniquely titled transcripts.

A service restart exposed an existing SDK reconnect issue: BlueZ retained the connected Clip, while raw-address discovery waited for advertisements the connected device did not emit. The existing owner now adopts only the exact configured, connected, services-resolved cached device, and disconnects its device cleanly during shutdown. Normal discovery remains the fallback. The cache-adoption/shutdown fixtures and independent review passed, and deployment recovered the physical Clip without a Bluetooth-wide reset or microphone capture.

Recovery backup: runtime/backups/rtc-20261225T071753378847Z. Final live evidence: [pinepip-live-backend-results.json](pinepip-live-backend-results.json).

## Management and silence-delay deployment - 2026-12-25

Installed the main PiP **pinespeak** menu, tablet settings section, recording playback/export, saved edits, Trash/restore, explicit Clip deletion, and the per-computer **Silence delay** control. Its 1.5-second default and 0.02-4-second bounds are enforced by the deployed service; changes apply to an active lease and pending UI changes are flushed before capture starts. This is the detected-silence threshold; transcription and transport take additional time.

Validation passed: 84 Python backend/bridge tests, 35 native controller/library/menu tests, 14 native library/menu tests repeated on Windows, 11 management browser groups, 10 native gesture groups, 8 tablet-menu checks, and the existing responsive layout suite under all 54 host stylesheets. The 320x400 editor and export tools were also reached and clicked by scrolling. Fixtures used synthetic material and did not enable the physical microphone, type into applications, or delete user recordings.

Read-only live checks confirm PineSpeak and ReSpeaker active, Clip connected and idle, 14 saved transcripts retained, Trash empty, unique content-derived names, 1.5-second default through PineBox, text export 200 and audio Range 206. Unauthenticated audio access returns 401.

Backups:
- Database before schema3: runtime/backups/management-db-20261225T073929905026Z
- Main deployment: runtime/backups/pinepip-20261225T073944167456Z
- Final immediate-capture slider fix: runtime/backups/pinepip-20261225T074112091136Z

Evidence: [management live checks](pinepip-management-live-results.json), [management UI](pinepip-management-results.json), [tablet menu](pinespeak-menu-results.json), and [service health](pinepip-live-backend-results.json).

The source and deployed PineBox trees are updated. Choose **Update and rebuild Pine** from the Windows PiP right-click menu to load the desktop main/preload and renderer updates. Native UI automation could not initialize in this session (Windows working-directory error 267), so a running Windows instance was not rebuilt automatically. No live dictation acceptance test was performed. The Android source also includes the text/plain MIME adjustment for .txt exports; its next APK build will include that native change.
