# Device protocol and ownership

The installed Seeed SDK, not PineSpeak, owns BlueZ/Bleak and the Clip connection. PineSpeak calls the existing HTTP service on 127.0.0.1:5000. Device address F9:6B:1C:0B:81:12 and initialization timeout/lock patches are retained.

The staged compatibility patch adds:
1. Bounded page/per_page parameters to /api/sessions, mapped to SDK AT+LIST?page&per_page.
2. A per-device asynchronous command lock around the existing send_command implementation. Notification callbacks remain independent.
3. Reconnection when the SDK marks an otherwise connected link unsynchronized.

PineSpeak serializes whole discovery/synchronization/control operations at its service boundary. The underlying lock serializes SDK commands, including SDK-internal continuous-sync requests. Arbitrary SDK WebSocket commands are not exposed by PineSpeak. The old web service is restricted to loopback after migration.

Pagination uses the number of distinct sessions received, not the requested page size: firmware can clamp that size. Repeated or prematurely empty pages fail visibly instead of silently truncating the library.

A sync job always sends delete_after=false. A successful HTTP response alone is insufficient: the result must include complete=true, or the installed SDK must explicitly report already_synced with a positive, internally consistent chunk manifest. The latter SDK path has already checked the device synced count and local chunk count; it omits the complete field. An explicit complete=false is always rejected. PineSpeak then validates the canonical SESSION.ogg with ffprobe and full FFmpeg decoding, and verifies an unchanged content digest. Raw Opus chunks are retained and never independently queued for inference. Their count and summed bytes must match the saved device inventory. Every encoded OGG audio packet must also match the complete sequence of raw Opus frames, preventing a stale but decodable merged file from passing. A mismatch flags the existing entry without deleting its text and blocks playback or retranscription until verified.

The SDK supports resumption based on its existing on-disk files. PineSpeak retries synchronization rather than inventing a second transfer protocol. Device power loss and missing discovery suspend jobs as waiting_for_device; confirmed return resumes them automatically. The monitor checks status every presence_interval seconds (default 10) after the previous check finishes, through the same HTTP owner and operation gate. The installed SDK can spend 60 seconds finding a missing device, so detection is not guaranteed within 10 seconds. A status check never interrupts an active transfer. Transfer/content failures with a confirmed live connection retain bounded retries and remain visible.

Offline recording is owned by the Clip firmware. Live transcription is not implemented or advertised; audio visualization packets are not treated as speech audio. Physical recording start/stop acceptance requires a reachable device and explicit user use of the controls.

Presence is independent of local inference: a long Whisper request does not stop arrival detection, and a slow connection probe does not stop local queued transcription. Confirmed return resets discovery timing. The scheduler then enumerates completed sessions, performs verified synchronization, and automatically queues missing transcripts. A recording currently in progress is deferred until the Clip becomes idle.

## RTC

Firmware RTC uses AT+START=rtc and AT+DOWNLOAD of the returned session, with official File Data frames 0x13/0x14/0x15 carrying actual Opus packets. The existing BLE owner is extended in place; the audio visualization characteristic is not audio. See [Live link lifecycle](docs/LIVE_LINK.md).
