# Data model

SQLite schema version 3 uses WAL and a 15-second busy timeout. The database is /home/ehm_eckx/pineSpeak/data/pinespeak.sqlite3 on Spark's local filesystem.

- recordings: UUID5 identity from device/session; canonical file path, SHA-256 content fingerprint, byte size, duration, host sync time, optional device time, SDK metadata/bookmarks, original machine text, optional user edit, model/language, tags, favorite, projects, links and version.
- sessions: SDK session identity, original metadata/fingerprint, sync state and observation time.
- jobs: stable UUID, kind, recording/session reference, unique deduplication key, captured input digest, state, priority, attempts, error, retry time and lifecycle timestamps.
- destinations: stable ID, authenticated owner client, name, kind, creation time and heartbeat.
- deliveries: immutable draft text snapshot, destination/sender, optional recording reference, status and receipt timestamps.
- revisions: previous machine and edited text, actor, entry and time.
- events: monotonically increasing ID, type, payload and timestamp.
- audit: client, operation/target, acceptance or denial and time.

Large audio assets remain in the established SDK repository. Provider JSON results live under data/transcripts/ENTRY/JOB.json and are atomically published before the database commit; interrupted jobs reconcile an existing result. Legacy JSON/TXT files remain untouched.

Job claims and edits use SQLite transactions. Only one process can hold the repository's flock. Restart recovery occurs after acquiring that lock. A second process cannot requeue another live worker's work. Completed artifacts are idempotent; provider calls interrupted before artifact publication may execute again.

Changing an audio digest archives prior transcript text and invalidates machine text. Completion verifies the job's captured digest. Legacy adoption is explicitly marked as imported provenance: decoding verifies audio usability, not that historical text semantically corresponds to every audio sample.

Projects, tags and links are JSON arrays on entries in this initial schema. No automatic retention or deletion occurs. Future schema migrations must preserve IDs and back up the database before upgrading.

waiting_for_device is a durable job state, included in deduplication but excluded from job claims. Only sync/discover jobs enter it. A confirmed connection requeues those same IDs and emits job.resumed; restart recovery leaves them suspended until presence is confirmed. Offline deferral refunds the claim attempt, while ordinary processing errors retain bounded attempts. Cancelled and failed rows are not automatically resumed. Presence observations themselves are cached in memory and start unknown after a service restart; connection/disconnection transitions are recorded in the event outbox. No schema migration is needed because job states are stored as text.

Schema version 2 adds destinations and deliveries with CREATE TABLE IF NOT EXISTS and an inbox index. Existing recording/job tables and IDs are unchanged. Destination ownership survives token rotation under the same logical client name. Deleting/reusing a credential name changes which token controls that logical client's inbox, so provision a separate named client for each recipient trust boundary. Delivery text is preserved independently of later transcript edits. Receipt transitions and identifier-only events are committed in one transaction; concurrent claims are idempotent. No automatic expiration or deletion of destinations/deliveries is enabled.

Schema3 adds nullable recordings.trashed_at and recordings.device_deleted_at. Tombstones persist through restart and import; active default queries exclude them. Trash mutation, active-job checks and pending cancellation share one transaction. Session state deleting reserves an explicit device deletion against sync/Trash; device_deleted records a confirmed absent original while retaining all local data. Existing schema2 rows migrate with null timestamps. See [Recording management](docs/RECORDING_MANAGEMENT.md).

An interrupted deleting reservation becomes delete_unconfirmed during exclusive startup recovery. A subsequent complete device inventory resolves it to complete or device_deleted. Reconciliation never replays a destructive command; saved audio/transcripts remain unchanged.

The notebook adds four tables with CREATE TABLE IF NOT EXISTS and no schema version change: prompts (one page per thing said, or per page made by hand; removed_at hides it), prompt_revisions (earlier wording), voice_commands (phrases, target, template) and command_runs (unique per prompt, so nothing runs twice). Trashing or deleting a library entry leaves its page. Two more tables hold named notebooks: prompt_books (removed_at hides one) and prompt_book_pages. Added columns on prompts: filed_day and place (where a page was moved to; spoken_at never changes), parent (subpages) and unread. prompt_products holds icons made for tags (removed_at hides one); the files they were cut from are in data/products.

prompts.reminder, due_at, reminded_at and done_at hold reminders (reminders.py); reminder_set and due_set mark what was set by hand, and awaiting_idea is 2 while a lone "reminder" waits for its words. The clips table is the rolling clipboard (clips.py): kept rows are macros, of the others the last 200 stay.

prompts.ink holds what is drawn on a page (ink.py) and prompts.learned_for the wording whose corrections were already learned from. library_metadata learned_words keeps corrections that were refused, are only suspected, or were learned by themselves (learning.py).

library_metadata page_transition is the design of the widget that shows when a page was made (notebook.py Transition), and page_transition_pages the pages where it is on or off regardless of it.

prompts.whole marks a short page as meant, so it is not listed as a failed capture; which pages are is worked out when listed and never stored.

PineShare (the Quick Board before) adds prompts.board and the table prompt_files (one row per file on a page). The files themselves are in data/board, named by prompt_files.blob; copied pages share one, and it is deleted with the last row that names it. References from pages to entries are worked out when shown and never stored; only corrections are: board_words (words added to or taken off an entry), board_choices (an entry put on or taken off one page) and board_settings (how closely words must match, and words to ignore).

A picture in prompts.page may carry data-file, the prompt_files.id it stands for (the page holds a small preview). Copying a page points it at the copied file.
