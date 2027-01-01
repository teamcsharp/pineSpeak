# API reference

All private endpoints require `Authorization: Bearer TOKEN`. New credentials default to read-only. Write and device scopes are separate. No transcript, audio, job, device or event data is exposed by public health or discovery routes.

The authoritative schemas and parameter constraints are generated at `/openapi.json`. The common prefix below is `/api/v1/pinespeak`.

Notebook workspace endpoints:

- `GET /notebook/pages/{id}/edit-info` (read) returns `last_edited_at`,
  `last_active_at`, `by`, `version`, `history_count`, and ordered `sections`.
  Each section includes its `index`, `html`, `text`, `last_edited_at`, `by` and
  `version`; repeated identical paragraphs remain separate occurrences.
- `POST /notebook/pages/{id}/activity` (write) records explicit foreground use
  with a server timestamp, throttled to 30 seconds. It returns `id`,
  `last_active_at` and `changed`. Reading a page or its history does not mark it
  active. Page search accepts `edited:"2027-01-01"`, `active:"last 24 hours"`
  and `order=edited|active`.
- `POST /notebook/pages/{id}/to-notebook` (write) accepts `name` and optional
  `selection: {html, text}`. A selection is copied into a new page while keeping
  the source; omitting it adds the clicked page/subtree to the named new notebook
  while preserving existing memberships. Returns `book` and `page`.
- MCP `pinespeak_page_edit_info(page_id)` reads the same edit metadata without
  recording activity. `pinespeak_search_notebook` accepts the date queries and
  `order=newest|oldest|edited|active`.
- `GET /notebook/pages` and `/notebook/days` accept optional `workspace=requests|notebooks`.
  Notebook membership determines the workspace. `book`, `view=ideas`, and `q` combine;
  notebook ideas include pages containing an inline dictated idea. Inline speech is
  excluded from both workspace lists, even when searching. Omitting `workspace`
  retains the legacy archive behavior. Page responses include active `notebooks` IDs.
- `POST /notebook/books` and `/notebook/books/{id}` (write) accept `parent`, a
  notebook ID or null for the top level. Cycles and missing parents are rejected.
  Notebook list entries include `parent`. Removing a notebook retains its pages
  and reparents its direct child notebooks to the removed notebook's parent.
- `POST /notebook/pages` accepts optional `book` and `parent`. Creation and membership
  are atomic; a missing or deleted notebook returns 404. A subpage inherits its
  parent's notebook membership. A notebook page may start empty.
- `POST /notebook/pages/{id}` accepts `thumbnail`, an attached image file ID or null.
  Page responses include this choice. An image from another page is rejected.
- `GET /notebook/pages/{id}/below?ids=true` returns the root and active subpage IDs
  for whole-tree actions. It returns at most 2,000 IDs and a `more` overflow flag;
  clients must not submit a partial tree as a complete copy. Omitting `ids` keeps
  the existing subpage-detail response. `depths` maps IDs to their depth below the
  root; `max_depth` and `levels` let drag clients validate available nesting depth.
- `POST /notebook/arrange` accepts `book` to move or copy pages into that notebook
  (null removes notebook membership). Moving a parent also moves its subpages;
  copying a tree requires its complete ID list. A target parent supplies membership.
  With an explicit notebook, `anchor` and `side=earlier|later` place pages before or
  after a sibling; `parent` makes them subpages. Notebook placement without `day`
  retains the original dates. `GET /notebook/pages?book=…&order=notebook` returns
  the saved notebook order, independent of the chronological request lists.
- `GET /notebook/books/{id}/bundle` (read) downloads a complete notebook ZIP,
  including child notebooks, page/subpage folders, relative Markdown indexes,
  thumbnails, media and model assets. The stable single-page export remains available.
- `POST /notebook/focus` (write) accepts `{ "window": "unique-window-id", "page": "note:...", "sequence": 1, "claim": true }`.
  A visible, focused notebook window renews every two seconds; the lease lasts eight
  seconds. Send `page: null` on blur, minimize, mode change or close. Each new foreground
  window retires the previous lease. Give each window load a unique ID, increment
  `sequence` on every update, and send `claim: false` for passive heartbeats; only
  explicit focus or user interaction claims the destination from another window.
  Stale updates return `superseded: true`. Send updates sequentially so a heartbeat
  cannot overtake its initial claim. Historical intervals pin delayed transcripts to
  the page open at recording start. A server restart expires current leases but keeps
  their history and delivery receipts. Original transcripts remain in the library;
  append, inline association and the duplicate-delivery receipt share one transaction.

3D assets and portable page folders:

- `POST /notebook/board?name=&page=&folder=&asset=true` streams an original file;
  `asset=true` preserves texture bytes and places it under `assets/`. The response
  includes `uploaded_file` with its ID, page, name, folder, kind, size and SHA-256.
- `POST /notebook/models/register` (write) accepts `file`, optional separate GLB
  `preview`, `resources` (up to 512 attachment IDs), and `source=file|blender`.
  Every resource must belong to the primary file's page, with unique relative paths.
- `GET /notebook/pages/{id}/models` and `GET /notebook/files/{id}/model` (read)
  describe originals, previews, resources and the saved view.
- `POST /notebook/files/{id}/model/view` (write) stores `position`, `target`, `up`,
  `rotation` (radians), `fov` and `zoom`; JSON null resets it. Vectors must be finite,
  the camera cannot equal its target, and up cannot be zero.
- `GET /notebook/pages/{id}/folder`, `/notebook/folders/shared` and
  `/notebook/folders/{id}/files/{relative}` (read) expose the tracked page-folder
  manifest and files. The shared manifest supports PineLink's existing backup.
  Clients opt into the portable `history.json` sidecar with
  `/notebook/folders/shared?history=true`; the default stays compatible with
  older backup clients. Page and notebook ZIPs include the full edit history.
- `GET /notebook/pages/{id}/bundle` (read) streams a ZIP with Markdown, metadata,
  media and assets. `POST /notebook/pages/import?book=` (write) streams a PineNote
  ZIP and restores it as a new page; optional `book` selects a destination notebook.
  Imports check paths, sizes and attachment hashes; maximum expanded size is 8 GiB
  and maximum file count is 2,000. Mutations may return `folder_pending: true` when
  the database save succeeded but the filesystem mirror needs a background retry.
- `GET /notebook/static/models/{path}` serves public, vendored viewer code only.
  Attachment bytes, page manifests and exports always require read permission.
- PineLink's local `/notebook/api/local/models` status and POST `/import`, `/copy`
  use its existing local bearer token and origin protection. Copy targets are
  `blender`, `files`, `folder` (absolute `destination`) or `pineshare`. Optional
  `buffer` is an absolute `copybuffer.blend` path on that PC. These are local
  operations; the server never accesses a PC clipboard directly.
- MCP `pinenote_list_models(page_id)`, `pinenote_import_blender_clipboard(page_id,
  buffer?)` and `pinenote_copy_model(file_id, target, destination?, buffer?)` expose
  discovery and native actions. Native actions enqueue a `pinenote-models` command
  on the active PC; poll `pinespeak_list_command_runs` for completion. No automatic
  paste keystrokes are sent.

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
