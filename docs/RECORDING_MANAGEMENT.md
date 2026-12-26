# Recording management

PineSpeak separates the saved library from the Clip's device storage. Library Trash is reversible and does not remove audio files, transcripts, edits, revisions, or device originals. Deleting a confirmed device session removes only that session from the Clip and retains the verified saved recording. There is no bulk delete, format, purge, or permanent local-delete API.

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

## Migration and tests

Schema3 adds nullable trashed_at and device_deleted_at columns without changing existing recording IDs, files, text, revisions, jobs or inbox data. Existing schema2 databases migrate on startup. Back up the database before deployment.

tests/test_management.py uses temporary repositories and fake device transports. It exercises migration, path visibility, exports, atomic claim/trash exclusion, pending cancellation, retry and reimport guards, device confirmation/scopes, active recording/live/sync exclusions, unchanged-source checks, deletion failure, already-absent idempotence, and preservation of saved files. No real recording or device session is deleted in tests.
