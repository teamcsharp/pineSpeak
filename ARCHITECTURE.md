# PineSpeak architecture

PineSpeak is initialized on lilspark as a service. ReSpeaker Control remains the sole Bluetooth owner. Whisper.cpp remains the inference provider. All consumers use the same versioned REST API, replayable SSE events or official MCP transports.

The infrastructure audit on December 24, 2026 found an empty PineSpeak project; active respeaker, whisper and respeaker-sync system services; nine canonical OGG assets and nine transcript JSON files; and Pine Box running in the spark-agent container, host networking, with /home/ehm_eckx/pinevoice-stack/spark-agent mounted at /app. /home/ehm_eckx/PineStack is the corresponding source tree. No general service registry or universal event broker was found. Existing conventions are FastAPI REST, Bearer authorization, and SSE for incremental messages.

The Clip SDK contains initialization locking and explicit BLE address targeting. Its session API currently exposes only AT+LIST while the SDK supports AT+LIST?page&per_page. The old synchronization worker considers an existing OGG complete and skips existing transcript JSON without validating it. PineSpeak replaces that scheduler only after deployment checks, with a rollback record.

Modules:
- config: validated filesystem and provider configuration.
- store: SQLite WAL schema, atomic state/event publication and deduplicated durable jobs.
- media: canonical OGG indexing, legacy transcript adoption, safe file resolution and integrity checks.
- adapters: serialized Clip HTTP control and local Whisper audio preprocessing.
- worker: one durable scheduler/job executor plus a presence monitor sharing the same device-operation lock; restart recovery, offline suspension and bounded retries for actual processing failures.
- auth: per-client Bearer credentials with separate read/write/device permissions.
- api: versioned repository, device, queue and event interfaces.
- mcp_server: official SDK, HTTP/stdio access to the same API.
- static: browser management client; clipboard changes occur only on the viewing machine after a user action.
- integrations: Pine service descriptor, consumer client and Pine Client entry point.

SQLite lives on Spark's local disk, never on the SMB filesystem from a client process. The SMB folder is only a view of that local project. Audio stays in the established SDK repository; legacy transcripts remain untouched. New transcript artifacts and revisions live in PineSpeak data.

Lifecycle: discover completed sessions, persist sync job, verify SDK complete response, validate OGG decoding and content digest, index one entry per device/session, queue transcription, publish machine transcript plus event transactionally. Restarts requeue unfinished jobs under an exclusive process lock. Editing never replaces machine text. A changed audio digest invalidates transcription readiness and requires new processing.

Presence checks continue during local inference and skip active device operations. Confirmed return triggers discovery immediately; completed sessions synchronize and recordings without machine text automatically enter the existing transcription pipeline. An absent Clip suspends device jobs as waiting_for_device without consuming the transfer retry budget. A live Clip that is recording also leaves transfer attempts intact. A confirmed return resumes suspended work; cancelled jobs and exhausted source-validation failures remain stopped. Cached status expires after 30 seconds while idle; an active transfer retains its last confirmed connection until the operation finishes. The SDK still owns discovery/connection timing.

PineSpeak does not execute transcribed instructions, change a remote clipboard, advertise live transcription, or open another Bluetooth/GPU engine.

Session distribution uses a durable inbox alongside the voice library. PineBox conversation adapters and coding/agent consumers register destinations under their own scoped client identity. An explicit send captures selected transcript text as an untrusted draft. The recipient polls its owner-bound inbox, claims if needed, and acknowledges acceptance; the sender can inspect its receipt. No inbox operation executes speech or submits a chat message. This distribution path is independent of Clip presence, so an offline microphone does not prevent using existing transcripts.

## Ephemeral live capture

[Live link](docs/LIVE_LINK.md) extends the existing Clip Control owner with official RTC frame parsing and an independent stop watchdog. PineSpeak shares its local Whisper inference lock with normal file transcription. Audio remains bounded in memory, and background sync resumes after the exclusive lease closes.
