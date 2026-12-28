# Recording away from Spark

The Clip can record to its own storage without Bluetooth, PineBox, or Live Link. When it returns to range, the PineSpeak service on Spark discovers completed recordings, downloads their audio, and transcribes them locally. Keep PineSpeak and its Clip-owner service running; no desktop window needs to stay open.

## Record, return, and collect

1. With the Clip powered on and idle, hold its recording button for about one second, then release to start an SD recording.
2. Speak while away from Spark. Hold the button for about one second again to stop; this also stops a paused recording. A single click adds a bookmark, and a double-click pauses or resumes an active recording.
3. Bring the Clip back within Bluetooth range, powered on and idle. PineSpeak reconnects through the existing device owner, refreshes the inventory, and queues completed recordings automatically.
4. Open **Pine > pinespeak > History...** or **Open recordings** to browse saved audio and transcripts. The recording manager offers playback, download, copying, and management. **Capture history** combines saved recording text with retained live/quick-capture text; its copy icon copies the complete transcript.

While a history popup remains open, it checks for newly saved or transcribed entries every five seconds. Refresh pauses during copying or insertion, keeps the current page and scroll position, and resumes afterward. You do not need to keep Live Link armed for offline recordings to enter history.

An idle Clip is not an always-listening recorder. Speech is saved only after recording starts. Outside Bluetooth range, silence cannot trigger PineSpeak's automatic stop: use the physical hold-to-stop action, or the recording continues. Silence-based processing requires an armed, connected Live Link with fresh speech telemetry. Idle double-tap opens clipboard history only while connected; it does not record or queue an offline history request.

## What happens in the background

PineSpeak's scheduler is independent of Live Link and PineBox. Live Link determines delivery to a particular computer's field or clipboard; it is not required to collect recordings into the library. See [Live Link](LIVESPEAK.md) for the separate rules governing automatic delivery after a connection gap.

The worker waits while the device is recording or paused. It does not stop an active SD recording to download it. Presence checks and inventory refreshes run periodically; Bluetooth reconnection, device activity, transfer size, and queued work can delay arrival. The configured defaults are a 10-second presence-check interval and a 60-second routine inventory interval, not a maximum reconnect time.

Interrupted transfers retain resume data and retry after a confirmed return. PineSpeak validates the downloaded audio before marking synchronization complete. Jobs persist in SQLite, and verified local audio can be transcribed after the Clip leaves again. Downloading another completed recording can run while an earlier recording is being transcribed. An active RTC capture can temporarily defer background work.

Temporary Whisper connection errors, timeouts, rate limits, and server failures remain scheduled for retry with a bounded delay of up to five minutes. Invalid audio or other permanent request failures remain visible for review and manual retry. A cancelled job or deliberately trashed recording is not silently revived.

## While away and New entries

The **While away** tab in PineSpeak's recording window lists recordings first collected after a confirmed Clip disconnection and return. It uses the last known device inventory, so recordings already in the library or already queued before the interruption are not treated as new away recordings. The label means **collected after reconnecting**; the Clip does not supply a reliable wall-clock recording time for these entries.

The tab supports the same search, transcription, copying, playback, editing, export, and trash controls as the library. Short trips count too; the grouping does not impose a minimum number of minutes away.

A **New** badge marks unread additions on this computer. The initial view includes the latest recovered away batch, and subsequent imports are marked as they arrive. Select a row explicitly to clear its badge. Polling and automatic previews do not mark it read. Badge state stores entry identifiers and counters locally, without transcript text, and is independent on each computer.

## Storage and practical limits

PineSpeak requests synchronization with automatic device deletion disabled. It keeps downloaded audio and saved text until an explicit library management action removes them. Device recordings whose words were pasted or copied are removed from the Clip a day later, after the Spark copy is verified; unused ones have no retention timer. See [Recording management](RECORDING_MANAGEMENT.md#automatic-removal-after-use). Explicit device cleanup (`AT+GC`) can remove empty sessions and sessions already marked fully synchronized; it does not run automatically at boot. A normal stop can remove an empty recording that contains no audio. Keep the saved Spark copy as the archive.

Recording needs sufficient battery and usable free storage. The current firmware treats storage as full at 95% usage; this can reject a new recording or stop one in progress. Critically low battery can also reject or stop recording. Stop normally and allow the Clip to finish saving before powering it off. An abrupt power loss can lose the active audio segment or its metadata. This is not an unlimited or lossless recording guarantee.

If a clip does not appear, check **On Clip**, the job status, and `pinespeak_status` on Spark. Leave a returning device idle long enough to finish its transfers. Do not delete its only copy while synchronization or transcription is pending. [Copy latest words](LATEST_WORDS.md) can explicitly retrieve the newest saved recording; it waits for completion and does not substitute an older transcript.

Implementation references: [background worker](../pinespeak/worker.py), [device and transcription adapters](../pinespeak/adapters.py), and [audio validation/resume storage](../pinespeak/media.py).
