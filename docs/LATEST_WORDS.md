# Copy latest Clip words

With the Clip idle, hold its recording button for about one second and release to start recording. Speak, then hold the button for about one second to stop. In PinePiP's microphone menu, choose **Copy latest words**. PineSpeak scans the Clip, selects its newest recording, syncs its audio, and transcribes that recording on Spark. PineBox copies the completed text to the clipboard of the computer where you clicked.

The adjacent **Capture history** icon opens saved Clip and voice-capture transcripts. Scroll or page through older entries and use the copy icon on the right of the entry you want. Copy uses the complete saved text, not the list preview. Existing recording management remains available through Open recordings.

If the Clip is away, still recording, or busy, the latest-words request waits and shows its progress. It does not start another capture or stop the physical recording. Hold the Clip button for about one second to finish recording; a single click adds a bookmark rather than stopping. PineSpeak does not silently substitute an older ready transcript while the selected latest recording is pending or has failed.

Closing the latest-words menu or its cancel control cancels the local clipboard intent. Background synchronization and transcription may continue, and their results remain accessible in History. A late completion cannot overwrite your clipboard after you have dismissed the request. The feature cannot recover speech that was never recorded.

[Offline recordings](OFFLINE_RECORDINGS.md) explains how completed recordings made out of range are collected automatically. Silence-based stopping needs connected Live Link; it does not run while the Clip is alone.

**Record to clipboard** and double-clicking the toolbar microphone remain separate quick-capture actions: they start a new RTC recording rather than retrieve a stored Clip recording. Quiet Live Link continues to arm physical-button dictation on the active computer.

## Application interface

PineSpeak exposes POST /api/v1/pinespeak/extract/latest and GET /api/v1/pinespeak/extract/{id}. PineBox forwards the same operations under /api/pinespeak. Creation queues a bounded asynchronous extraction request. Polling reports queued, waiting_for_device, waiting_for_idle, synchronizing, transcribing, ready, or error. The selected device session and local recording remain pinned for that request; ready responses contain its transcription text. Clipboard access stays in the local client.

These routes require authentication and use the existing device, sync, and transcription services. No schema migration is needed. Request ownership, expiry, and exact audio verification are checked by PineSpeak. History uses the existing authenticated list/detail routes and preserves saved transcript edits.

MCP clients can use `pinespeak_extract_latest_words` and then `pinespeak_get_extraction` with the returned request ID. Starting requires read, write, and device scopes; polling requires read access and the same authenticated actor. Requests time out after 30 minutes. Completed responses are retained in bounded memory, so a service restart requires a new request; audio and ordinary transcription jobs remain in the library.

Device clock timestamps identify normal offline recordings. If the clock reset and the existing device observations cannot prove the newest recording, the result explains that ambiguity and asks you to choose from History. Latest-word extraction returns machine transcription verified against the selected audio; History copy uses the saved transcript, including your edits.
## Installed verification (2026-12-25)

Installed in both PineStack and the Spark PineBox service, then patched only PineSpeak-owned sections of the Windows runner. PineSpeak and the PineBox server were restarted after Live Link was switched off. Press **F5 while in PinePiP** once (or fully reopen PineBox) to load the Windows update; deployment did not restart the running desktop app.

Validation: all 258 Python tests passed, with dedicated native, shared-menu, and browser checks. The deployed REST bridge and official MCP client checks passed; 53 MCP tools are listed. No real audio capture or clipboard insertion was triggered during verification. The Clip was connected and idle. All 22 pre-update recording rows and their audio files were preserved; the library contained 26 recordings after background indexing.

See `latest-words-deployment-results.json`, `latest-words-live-results.json`, `latest-words-windows-results.json`, and `pinepip-latest-copy-results.json` for the verification records. The UI and API reject ambiguous clock-reset ordering and direct the user to History instead of copying potentially older words.
