# Security and privacy

PineSpeak is local-first. Existing local Whisper is the configured inference endpoint. Runtime operation requires no cloud service; dependency installation is a separate setup step. Audio is not sent to optional LLMs or external transcription services.

Private REST routes, SSE, audio and MCP require bearer credentials. Read, write and device permissions are enforced at the REST operation; MCP forwards the caller's credential. New clients default to read. Public routes contain only the UI shell, liveness, API schema and service descriptor.

Client secrets are generated independently and written to mode-0600 files under a mode-0700 runtime directory. The UI holds its token in memory. Tokens are absent from URLs, downloaded service descriptors and log messages. Revocation is picked up on the next request; existing in-flight responses or established event streams are not retroactively revoked.

The API is intended for the trusted local network. Bearer tokens and audio travel over HTTP in this deployment; use an authenticated TLS reverse proxy or SSH tunnel before using an untrusted network. Backend Clip Control and Whisper bind to loopback. PineSpeak does not modify firewall rules.

Audio access resolves paths beneath the configured recording root, rejects traversal/symlink escapes, and serves only indexed canonical assets. Clients cannot choose provider URLs, storage roots, arbitrary filesystem paths or system commands.

Device operations are explicit and audited. Automatic sync and retention do not delete device originals. No automatic retention deletion is enabled. Machine transcripts and edit revisions remain available. Recording is not started merely by opening the UI or invoking a read tool.

Transcript contents are untrusted data for downstream agents. Reading an instruction in speech does not authorize execution. The one exception is a voice command: words that start with a phrase saved in the notebook are sent to a system listed in `runtime/targets.json`, once, and only when said recently. That file is server-owned; clients can edit phrases with write scope but cannot set addresses or keys. No shell command is run by PineSpeak itself, but a connected system acts with its own powers, so anyone the pendant or Nabu can hear can give it orders. Clipboard writes happen on the viewing computer, after a user action; no remote desktop clipboard access is claimed.

MCP uses the official SDK rather than hand-written protocol handling. Host/origin checks are retained. Each integration should receive a distinct credential with only the permissions it needs.

Destination registration and receipt mutations require write scope. Ownership is the authenticated server-side client name; callers cannot nominate or take over another owner. Other authenticated readers may discover nonsecret target names/availability, but draft text is visible only to its sender and destination owner. The shared event outbox exposes delivery identifiers without private draft text. Give each independent recipient its own named client credential. Reusing a logical client name after revocation also reuses that client's inbox ownership; rotate tokens under the same name only for the same recipient.

Delivery text is capped at 100000 characters and marked as an untrusted draft. Claiming or acknowledging a delivery authorizes no shell command, coding action, model submission or clipboard write. Consumers decide how to present it and obtain the user's normal approval before acting on its content.

Library Trash is a reversible write-scoped tombstone; it cannot delete files or device originals. Explicit per-session device deletion requires write and device permissions, a strict matching confirmation body, idle/exclusive device access, and an unchanged verified saved copy. A database reservation prevents sync/Trash races. No transcript, bulk route, automatic retry, or generic command field can invoke device deletion. See [Recording management](docs/RECORDING_MANAGEMENT.md).

Retained capture history uses the saved library's read scope. New RTC final text is stored in the local SQLite database; live/quick audio remains temporary. Namespaced history IDs are independent of private capture leases. The activity window retrieves full text by validated ID and writes only the local Electron clipboard after an explicit copy click. Its IPC checks the owning main frame, and opening history pauses automatic field insertion without activating the window.

Physical-button Live Link is explicitly armed on one client. Arming and reconnecting never start or stop device recording. A broken observation stream invalidates pending field targets; only new recordings after a fresh idle baseline are eligible for routing. Insertion requires the original verified field. A user-triggered completed physical recording may copy its exact transcription to that computer's clipboard when insertion cannot be used. This fallback never submits the text or changes another computer's clipboard.
