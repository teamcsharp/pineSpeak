# Recording management

PineSpeak separates the saved library from the Clip's device storage. Library Trash is reversible and does not remove audio files, transcripts, edits, revisions, or device originals. Deleting a confirmed device session removes only that session from the Clip and retains the verified saved recording. There is no bulk delete, format or purge API. Recordings whose words were used are later removed from the Clip automatically; see below.

## Library routes

All routes use /api/v1/pinespeak and scoped bearer authentication.

| Route | Scope | Behavior |
| --- | --- | --- |
| GET /entries?trash=exclude | read | Default active saved library; normal pagination/search/project filters apply |
| GET /entries?trash=only | read | Trashed rows for review/restore, including text and trash timestamp |
| POST /entries/{id}/trash | write | Idempotently move the saved entry to Trash |
| POST /entries/{id}/restore | write | Idempotently restore the saved entry |
| PATCH /entries/{id} | write | Existing edited_text, tags, favorite, projects and links update |
| GET /entries/{id}/export?format=txt | read | UTF-8 edited text when present, otherwise machine transcript, as an attachment |
| GET /entries/{id}/export?format=json | read | Sanitized entry metadata/transcript JSON attachment without server path |
| GET /recordings/{id}/audio | read | Existing OGG playback/download with HTTP Range support |
| POST /jobs/transcribe | write | Existing explicit transcription/retranscription request |

Trash/restore return the full sanitized entry, including trashed, trashed_at, device_deleted, and device_deleted_at. Trashed audio_available is false. Default lists, latest, search, project lists and library counts exclude Trash. Normal detail, edits, revisions, audio, export and transcription endpoints reject a trashed entry until restored. Text remains reviewable in the explicit Trash list. Previously emitted activity events and already-delivered drafts are retained; Trash is organization, not erasure.

Trash checks active work and marks the tombstone in one SQLite transaction. A running synchronization, preprocessing/transcription job or device-delete reservation causes409. Pending/retry/waiting jobs for the recording/session are cancelled atomically. Retry/enqueue/claim guards prevent new work for Trash, and reimport/resync cannot clear its tombstone or overwrite its retained transcript. Restore does not restart cancelled jobs; transcription can be requested explicitly afterward. Audio files remain byte-for-byte in place.

## Explicit device-session deletion

POST /devices/Clip_B1FB/sessions/{session_id}/delete requires both write and device scopes and body { "confirm": true, "session_id": "00000000000007" }, with the exact path identifier repeated. Identifiers must be exactly fourteen decimal digits, matching the official SDK. False, numeric substitutes for true, mismatched IDs, additional body fields, and path-like values are rejected.

The operation requires device controls enabled, no Live link, no other device operation, a fresh IDLE status with no recording/transfer, and an active saved recording whose inventory verification and file hash are unchanged. Its session must have completed synchronization, with no active sync job. A transaction reserves the session against synchronization and Trash while its fresh device inventory is checked. File count and raw size must still match the completed sync inventory. Only then does the existing owner receive one per-session DELETE request. The local official SDK documents confirm=True for this AT+DELETE operation; firmware source also rejects deletion of the active recording or the session being transferred.

A positive firmware deleted=true receipt produces { "ok": true, "session_id": "...", "device_deleted": true, "local_preserved": true }. A fresh inventory that confirms the session is already absent returns the same response with already_deleted=true and sends no delete command. A failed/unconfirmed operation returns an error and does not claim success or automatically retry deletion. If a command may have been sent, or the service restarts with a deletion reservation, state becomes delete_unconfirmed. The next complete inventory reconciles whether the original is present or absent without replaying DELETE. Sync waits for that reconciliation. The user may also explicitly retry with a new matching confirmation.

The saved file and transcript remain accessible after confirmed device deletion; sync back to a known deleted original is blocked. Device actions are audited under the authenticated client and emit a session deletion/unconfirmed event. Nothing in a transcript can invoke this operation.

## Automatic removal after use

Once a recording's words have been pasted or copied, PineSpeak removes the Clip's copy after `offload_used_after_hours` (default 24; set it in `runtime/config.json`, 0 turns it off). Automatic insertion, automatic clipboard delivery, and inserting or copying from Clipboard History all count; using the words again restarts the wait. History use is stored as `recordings.used_at` and does not alter latency traces. A recording with no recorded use is never removed automatically.

Removal runs one session at a time under the device lock, right after a complete listing, and applies every check of the explicit route above: IDLE, verified and unchanged saved audio, matching file count and size, no active work. It also needs a nonempty transcript. The audit actor is `auto-offload`. A failure waits 15 minutes and leaves `delete_unconfirmed` to be settled by the next full listing.

The Clip lists 200 recordings at most, so what is recorded after that is missing from its list. While it lists more than 120, a used recording therefore leaves after 2 hours instead of 24.

A recording whose start was seen but that never arrived (listening moved to another computer, or Spark restarted) is fetched by its own name as soon as the Clip is idle: at once, then after 20 seconds, 2 minutes, 15 minutes and an hour. It appears in the library; it is not typed into a computer that did not start it.

Without a set clock the Clip names recordings by uptime, so a restart can give a new recording the name of a deleted one. The Clip service therefore sets the clock on every connection (`sync_time=True`), and removal stays off until the Clip lists at least one dated (`20...`) recording.

## Shared-folder backup

A PineLink computer with `"backup_dir"` in `%APPDATA%\PineLink\config.json` copies the whole library there: `Recordings\YYYY-MM` (audio and text), `Captures\YYYY-MM` (text) and `pinespeak.sqlite3` (tables `entries` and `versions`). It checks for new items every minute and re-reads everything hourly. Audio is verified by SHA-256 and copies are read back. The backup is one way and never deletes; edited text and replaced audio are kept in `versions`.

Spark always keeps the full library. When the folder is unreachable, new items wait in `%APPDATA%\PineLink\backup` and move across when it returns. `GET http://127.0.0.1:8189/status` reports `library_backup`. Set `backup_dir` on one computer only: each keeps its own database and would replace the other's.

## Migration and tests

Schema3 adds nullable trashed_at and device_deleted_at columns without changing existing recording IDs, files, text, revisions, jobs or inbox data. Existing schema2 databases migrate on startup. Back up the database before deployment.

tests/test_management.py uses temporary repositories and fake device transports. It exercises migration, path visibility, exports, atomic claim/trash exclusion, pending cancellation, retry and reimport guards, device confirmation/scopes, active recording/live/sync exclusions, unchanged-source checks, deletion failure, already-absent idempotence, and preservation of saved files. No real recording or device session is deleted in tests.
