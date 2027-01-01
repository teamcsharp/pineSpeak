# Troubleshooting

- Service online, Clip unavailable: the repository and inference interfaces remain usable. Check power/range of Clip B1FB and journalctl -u respeaker. PineSpeak keeps checking through the existing owner and automatically resumes waiting_for_device jobs when the Clip returns. Offline waiting does not exhaust transfer retries. Never start another Bleak client against the same device.
- Unknown device status immediately after startup: the initial connection attempt is still running. Check connected, availability, checking, last_seen and error rather than treating service liveness as hardware readiness. SDK discovery can take 60 seconds; the next check starts 10 seconds after the previous one completes.
- Permission required: read the caller scopes at /api/v1/pinespeak/configuration. operator permits library writes; spark-operator also permits device actions. New integrations receive read-only tokens.
- Retained-scheduler mode: device actions are deliberately disabled until migration. Confirm configuration and actual systemd ownership before changing scheduler settings.
- A device operation is active: synchronization/discovery currently owns the command gate; retry shortly. Transcription itself does not hold the device gate.
- Incomplete sync: the device original remains intact. Connection-loss jobs resume automatically after a successful presence check. A source-validation failure stays bounded and requires a corrected source and explicit retry after exhaustion. An OGG file alone is not proof of completion.
- Failed transcription: check whisper.service and http://127.0.0.1:8178/health; inspect the job, correct the dependency and retry. No second model server is launched.
- Audio changed: request verified synchronization before retranscribing. Source fingerprints prevent stale results from silently replacing current text.
- Duplicate process/port conflict: check systemctl status pinespeak, ss -ltnp and the repository lock. Run one daemon; stdio MCP clients are API bridges.
- Clipboard unavailable on plain HTTP: the UI offers selected text for Ctrl+C/Command+C. Clipboard changes occur on the browser's computer.
- PineSpeak button missing in Pine Client: refresh the panel or reopen the desktop shell. The live template and source template are patched; existing already-loaded pages need a reload.
- Missing device page: full pagination requires the included SDK HTTP patch. A repeated page fails instead of silently omitting recordings.
- Upgrade/rollback: inspect runtime/last-deployment.json and DEPLOYMENT.md. Preserve later source edits; rollback refuses to overwrite them automatically.

Logs intentionally record job IDs and exception types instead of transcript text. SDK debug logging is inherited from the existing deployment and may contain device metadata.

If a pending job is no longer wanted while the Clip is away, cancel waiting_for_device work through the normal job endpoint. A cancelled job will not restart when the device returns. For tuning, presence_interval defaults to 10 seconds and presence_stale_after to 30; the stale limit must be at least twice the presence interval. These controls do not change the SDK connection timeout.

## The pendant stays on "transcribing" and the music goes on

Right-click the PineLink icon and choose **Reinitialize Pendant**. It stops the music, gives up whatever is stuck and connects the pendant again. Recordings are kept in the library.

By itself the music stops after 45 to 120 seconds, depending on how long words usually take. Words that arrived but cannot be handed to a computer are given up after 15 seconds (`words_unusable`).

Known cause (2027-01-01): the Clip's service could not ask the pendant for its name while connecting, and filed recordings under `Unknown_Device`. Only words of `Clip_B1FB` are handed to a computer. The name is now learned from every status reply, and `Unknown_Device` counts as the pendant.
