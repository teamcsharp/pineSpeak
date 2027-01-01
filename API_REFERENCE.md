# API reference

All private endpoints require `Authorization: Bearer TOKEN`. New credentials default to read-only. Write and device scopes are separate. No transcript, audio, job, device or event data is exposed by public health or discovery routes.

The authoritative schemas and parameter constraints are generated at `/openapi.json`. The common prefix below is `/api/v1/pinespeak`.

| Method | Path | Permission | Behavior |
|---|---|---|---|
| GET | /health, /services | read | Provider health, scheduler ownership, queue counts and cached device state |
| GET | /configuration | read | Sanitized capabilities and caller scopes |
| GET | /devices, /devices/{id}/status | read | Cached status with last observation/error; no competing BLE session |
| POST | /devices/{id}/record/{action} | device | Explicit start, stop, pause, resume or bookmark |
| GET | /sessions | read | Persistent device inventory, limit/offset |
| POST | /sync | device | Queue full paginated discovery |
| POST | /sessions/{id}/sync | device | Queue/retry one completed session; retain device original |
| GET | /entries, /transcripts, /recordings, /search | read | Central repository, limit 1-500, offset, q and project filters |
| GET | /entries/latest | read | Latest available transcript; 404 if none |
| GET | /entries/{id}, /transcripts/{id}, /recordings/{id} | read | Stable record, original and edited text, metadata |
| PATCH | /entries/{id}, /transcripts/{id} | write | edited_text, tags, favorite, projects, links; originals preserved |
| GET | /entries/{id}/revisions | read | Historical machine/user text |
| GET | /recordings/{id}/audio | read | OGG streaming, byte ranges, 206/416 support |
| POST | /jobs/transcribe | write | recording_id, force=false, priority -10..10 |
| GET | /jobs, /jobs/{id} | read | Durable states, attempts and errors |
| POST | /jobs/{id}/retry | write (+ device for device jobs) | Failed/cancelled jobs only |
| POST | /jobs/{id}/cancel | write (+ device for device jobs) | Queued, waiting-for-device or awaiting-retry jobs only |
| GET | /events | read | Ordered durable replay; after cursor and limit |
| GET | /events/stream | read | SSE with id/event/data and Last-Event-ID resume |
| POST | /destinations | write | Register or heartbeat a caller-owned PineBox/agent session inbox |
| GET | /destinations | read | Discover target names, kind, heartbeat and availability; optional kind, limit 1-500/default 200, offset |
| POST | /deliveries | write | Explicitly queue selected text as a draft; offline targets accepted |
| GET | /deliveries/{id} | read + sender/owner | Read draft and receipt status |
| GET | /destinations/{id}/deliveries | read + owner | Poll pending/claimed inbox; optional status, limit 1-200/default 100, offset |
| POST | /deliveries/{id}/claim | write + owner | Idempotently claim a draft; acknowledged drafts cannot be claimed again |
| POST | /deliveries/{id}/acknowledge | write + owner | Idempotently confirm acceptance of a pending or claimed draft |
| GET | /projects, /projects/{id}/entries | read | Project associations |

Identifiers are opaque except the physical SDK session ID. Timestamps are Unix UTC seconds. Device timestamps are distinct from host synchronization timestamps; unreliable device clocks are not promoted to host time.

Jobs report queued, waiting_for_device, synchronizing, preprocessing, transcribing, awaiting_retry, completed, failed or cancelled. Inference does not expose numerical progress or running-job cancellation. A queued request is not proof of synchronization completion. SDK complete=true or a validated explicit already_synced manifest, followed by canonical audio verification, is required.

Device entries and services.clip include connected (boolean), availability (online/offline/checking/unknown), last_seen, last_checked, checking, busy, stale, retry_at and poll_interval alongside the existing status/error fields. Clients should use connected to display the detected microphone and retain library access while disconnected. These GET routes read cached state and never start a competing Bluetooth connection. Configuration exposes presence_interval separately from the inventory poll_interval.

waiting_for_device is durable and remains part of active-job deduplication. Loss of connection suspends pending device jobs; a confirmed return queues them again automatically and emits job.resumed. Offline time and recording-busy deferrals do not spend transfer retry attempts. Cancellation remains final until an explicit retry; source-validation failures retain bounded retries.

Automatic events include device.connected, device.disconnected, recording.available, recording.changed, transcript.imported, entry.updated, job state transitions, and transcription.completed. State and completion events commit together. Consumers persist next_cursor after processing and tolerate repeated delivery. No event retention is enabled initially; back up the SQLite database.

The generated MCP schemas are discoverable via tools/list. Tools cover entries, search, edits/tags/links, devices, explicit recording control, sessions/sync, recording metadata, transcription, jobs/retry and projects. Resource URIs include:
- pinespeak://entries/latest
- pinespeak://entries/{entry_id}
- pinespeak://recordings/{recording_id}
- pinespeak://projects/{project_id}/entries

MCP recording resources return metadata and an authenticated HTTP audio endpoint, rather than embedding large audio blobs. No server-side copy tool is advertised: clipboard copying happens in the viewing client.

## Session draft inbox

The device /sessions routes remain Clip recording inventory. Session targets use /destinations. Registration takes name (1-160 characters), kind (pinebox or agent), and optional id (1-80 ASCII letters, digits, underscores or hyphens). Omit id for a generated UUID; repeat the same registration every 60 seconds to heartbeat. Only the authenticated client that registered an ID may rename or heartbeat it. The owner is bound to the server's client identity, never supplied in the body. Kind is immutable.

GET /destinations returns items, total, limit, offset and heartbeat_ttl=120. Items expose id, name, kind, created_at, last_seen, available and owned_by_me. Availability is a recent heartbeat, not proof of a human watching the session. Offline destinations remain discoverable and may receive durable queued drafts. No private owner identifiers or secret metadata are exposed.

POST /deliveries takes destination_id, text (1-100000 characters, nonblank) and optional recording_id. The supplied selected/edited text is a snapshot; it does not overwrite the source recording. Response fields include id, destination_id, recording_id, text, status, timestamps, source=pinespeak, mode=draft and untrusted_text=true. Status progresses from pending to claimed (optional) to acknowledged. Acknowledgement means the recipient accepted the draft, never that any instruction executed. The sender can read its receipt; only the destination owner can read the inbox or claim/acknowledge it. Other authenticated clients cannot read draft contents. Shared delivery events contain identifiers and status, not draft text.

The default inbox includes pending and claimed items so consumers can recover after restarting. Consumers deduplicate by delivery id, retain claimed work until accepted, and explicitly acknowledge only after accepting the draft into their session. There is no command execution, automatic chat submission, webhook, filesystem export or remote clipboard side effect in this API. Each send call creates a new draft; preserve its returned id when polling rather than resending on a receipt timeout.

Seven MCP tools expose the same contract and token-bound checks: pinespeak_register_destination, pinespeak_list_destinations, pinespeak_send_delivery, pinespeak_get_delivery, pinespeak_list_inbox, pinespeak_claim_delivery and pinespeak_acknowledge_delivery. PineSpeak now advertises 51 MCP tools in total, including live dictation and library management.

## Live link

The authenticated opt-in RTC lease and phrase event routes are documented in [Live link](docs/LIVE_LINK.md). GET capability never starts capture. Start/heartbeat/stop require both write and device scopes; event reads are owner-bound.

## Saved library management

Trash/restore, edited-text export and explicit per-session device deletion are documented in [Recording management](docs/RECORDING_MANAGEMENT.md). Default list/latest/search/project routes exclude Trash. Device deletion requires exact confirmation plus both write and device scopes and preserves the verified local copy.

## MCP application dictation

The [application integration guide](docs/MCP_APPLICATIONS.md) documents the
51-tool surface, HTTP/stdio setup and deterministic client helper. Authenticated
`pinespeak_get_capabilities`, `pinespeak_get_configuration` and
`pinespeak_get_service_status` expose support and readiness. The corresponding
resources are `pinespeak://capabilities`, `pinespeak://configuration` and
`pinespeak://status`.

`pinespeak_live_link_*` exposes RTC status, start, heartbeat, settings, stop and
cursor events. `pinespeak_live_speak_*` exposes physical-button status, start,
heartbeat, stop and cursor events. They use the existing scoped REST leases and
do not implement server-side OS typing. Application code owns its draft field;
PineBox's native Windows adapter supplies cross-application insertion.

Additional MCP tools poll durable events, trash/restore entries, export current
transcript text, cancel eligible jobs and set session references. Listing entries
supports the same search, project, Trash and session-reference filters as REST.

## Retained capture history

`GET /history?limit=100&offset=0&q=` (limit 1-500, nonnegative offset, query up to 500 characters) lists saved Clip entries and durable text-only Live link/quick captures, newest saved first. `GET /history/{history_id}` returns exact full text. Both require read scope; the PineBox bridge exposes the same routes under `/api/pinespeak`.

IDs are namespaced `recording:<id>` or `capture:<id>`. Rows include `kind`, `source`, `title`, `text`, `saved_at`, `recording_id`/`capture_id`, `transcript_ready`, `status` and `completion`. Sources are `clip`, `live_link` and `quick_clipboard`; incomplete quick captures retain finalized words with `completion: partial`. Trashed Clip recordings are excluded. No private capture lease ID is returned. History storage events contain metadata, not speech text.

MCP clients use the read-only `pinespeak_list_history` and `pinespeak_get_history_entry` tools. They return data without changing a clipboard or inserting text. New live/quick capture text is retained from this release; previously expired temporary events cannot be recovered.

## Notebook and voice commands

See [docs/NOTEBOOK.md](docs/NOTEBOOK.md#api). A button-link `transcript.final` whose words were a command has an empty `text` and `command: {name, target}`; clients must not insert or copy anything for it.

`POST /button-link/reset` (device permission) gives up recordings that are still waited for and reconnects the pendant. It answers `{"ok", "ended", "connection"}`, where `connection` is `renewed`, `recording` (kept, because it records) or `unavailable`. On a computer, `POST /pendant/reinitialize` at PineLink does the same and stops the music.
