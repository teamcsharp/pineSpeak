# Transcription history in Pine

For the microphone menu's **Copy latest words** action and adjacent **Capture history** icon, see [Copy latest Clip words](LATEST_WORDS.md). The retrieval action waits for the newest stored Clip recording to sync and transcribe, then copies locally; **Record to clipboard** remains a separate new-capture action.

## Activity microphone: capture history

Click the microphone at the left of the floating PineSpeak activity pill. A scrollable panel opens above it, listing previous transcriptions newest first. Click the copy icon on the right of an entry to copy its full text to this computer's clipboard. The text preview is shortened for display; copying reads the complete current transcript.

The panel combines saved Clip recordings with new Live link and quick voice clipboard captures. New Live link phrases are retained individually. A quick capture becomes one entry that grows as phrases finish; an interrupted capture is marked partial, and its finalized words can still be copied. Pending entries cannot be copied until text is available. Refresh or use the page arrows to browse further back.

While History is open, either **X** (the History header or the activity bar beneath it) dismisses the entire window. Live Link stays armed. A new physical recording or explicitly opening History can show the widget again; repeated status updates do not reopen the dismissed window. Closing also cancels pending History reads, copies, and insertions.

The panel does not take keyboard focus from the application you are using. While history is open, automatic field insertion is paused. Physical-button results use the clipboard fallback; RTC words are held for review. Close history to return to dictation. When History is closed, the X on the activity pill stops an active RTC recording and begins transcription. During processing, it cancels pending delivery; on held words or a completed receipt, it clears the operation and closes the widget. It also closes History and cancels any History copy still loading. In physical-button Live Link mode, X disarms the computer link. These actions do not delete saved History entries.

If saving history fails, the widget shows **History not saved** without interrupting transcription or copying. The hint contains safe guidance rather than internal error details.

Retained history lives on Spark and survives PineSpeak restarts. It uses the same read permission as the saved library. Live/quick audio is not archived by this change. Older temporary capture events that expired before this update cannot be reconstructed.

## Saved-recording manager

Open **Pine > pinespeak > History...** or the microphone's right-click History shortcut for the saved Clip recording manager. Its History tab includes search, scrolling, Copy text, saved edits, export, and Trash/restore. These recording-management tools apply to saved Clip entries, including physical-button Live Link recordings. Library continues to offer its latest-transcript workflow, and On Clip shows the device inventory.

Windows clients need **Update and rebuild Pine** to load the new native activity window and preload controls.

## Capture-history deployment - 2026-12-25

Installed eight activity/native/bridge files across PineStack and the live PineBox tree, followed by the two updated activity HTML copies for the safe history-save warning. The final installer dry-run reports zero changes. PineSpeak and PineBox were restarted; ReSpeaker and Whisper were left running. The additive SQLite migration is version 5.

Validation passed 226 Python tests, 71 native integration tests, and both widget browser suites. The history layout was checked at 380x430, 300x350 and 240x280 with real pointer/wheel interactions in a synthetic browser fixture. Both HTTP and terminal MCP clients expose all 51 tools. Live read-only checks verified all 19 original recording rows unchanged, original audio present, and exact full text matching through PineBox for every entry. No physical capture or real clipboard write was initiated by validation.

The database backup is `runtime/backups/capture-history-20261225T093103458373Z/pinespeak.sqlite3`. Client backups are `runtime/backups/pinepip-20261225T093121891989Z` and `runtime/backups/pinepip-20261225T093632824535Z`. Windows clients need **Update and rebuild Pine** to activate the new native window and IPC; an ordinary page refresh does not reload the Electron main process or preload.

Evidence: [deployment](capture-history-deployment-results.json), [backend data checks](capture-history-backend-live-results.json), [PineBox bridge checks](capture-history-bridge-live-results.json), [history widget checks](pinespeak-activity-history-results.json), [existing activity states](pinespeak-activity-results.json), [MCP checks](mcp-application-live-results.json).

## Earlier saved-recording manager rollout - 2026-12-25

Installed 10 menu, renderer JavaScript and CSS files across PineStack and the live PineBox tree. No service restart or database migration was needed. A second installer dry-run reports zero changes. Backup: `runtime/backups/pinepip-20261225T091451124631Z`.

The History fixture passes seven grouped flow/layout checks using 137 synthetic recordings and all 54 PineBox stylesheets. It covers native/tablet menu routing, copying, edits, export, Trash/restore, server pagination/search, stable selection, and actual wheel/pointer access at 320x400, 320x800, 490x426 and 900x700. Narrow lists now pass wheel scrolling to their enclosing popup at the list boundary. Existing menu, management, layout and microphone-gesture checks also pass.

Read-only deployment verification found all 15 original recording rows unchanged; one new recording arrived during normal operation, bringing the PineBox library to 16. PineSpeak, ReSpeaker and Whisper remain active. No physical capture or real clipboard write was initiated by validation.

Evidence: [History browser checks](pinepip-history-results.json), [deployment checks](history-deployment-results.json). Windows clients still need **Update and rebuild Pine** to load the new native dropdown and renderer.
