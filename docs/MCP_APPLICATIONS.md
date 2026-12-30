# Applications and MCP dictation

PineSpeak is a shared Spark service. Applications with an MCP client can use its
saved recordings, transcripts, device controls, transcription jobs, session inboxes,
RTC dictation and physical-button liveSpeak through the same repository.

## Connect an application

Create one credential for that application on Spark:

```sh
cd /home/ehm_eckx/pineSpeak
.venv/bin/pinespeak client my-editor --scopes read,write,device
```

Use `--scopes read` for an application that only reads saved material. The private
credential is written to `runtime/clients/my-editor.token`; it is not printed.
Live dictation requires read, write and device scopes.

For an HTTP MCP client, configure:

- Server URL: `http://10.89.1.246:8179/mcp`
- Transport: Streamable HTTP
- Authentication: `Authorization: Bearer <that application's credential>`

The application's connection settings determine how it stores the credential.
For an MCP client running on Spark, a stdio configuration keeps the token in a file:

```json
{
  "mcpServers": {
    "pinespeak": {
      "command": "/home/ehm_eckx/pineSpeak/.venv/bin/pinespeak",
      "args": ["mcp"],
      "env": {
        "PINESPEAK_TOKEN_FILE": "/home/ehm_eckx/pineSpeak/runtime/clients/my-editor.token"
      }
    }
  }
}
```

Stdio connects to the existing service. Starting an MCP connection or discovering
its tools does not start recording. Use `pinespeak_get_capabilities`,
`pinespeak_get_configuration` and `pinespeak_get_service_status` to inspect support.
The same client contract appears in `/.well-known/pinespeak.json` and the
`pinespeak://capabilities`, `pinespeak://configuration`, and `pinespeak://status`
resources. Tool schemas are authoritative for argument names and limits.

## Dictation in an application

RTC Live link finalizes phrases after a pause. Start it explicitly with
`pinespeak_live_link_start` and `mode="dictation"`. Silence defaults to 1.5 seconds,
with a supported range of 0.02 to 4 seconds. Physical-button liveSpeak uses
`pinespeak_live_speak_start` with a fresh random `client_instance`. Press the Clip's
button to record, then press it again to stop; Spark saves and transcribes that clip.

An application must maintain a deterministic client loop:

1. Keep only the lease returned by its own explicit start request.
2. Call the matching heartbeat tool every five seconds; leases expire after 15 seconds.
3. Poll the matching events tool with `lease_id` and an `after` cursor. Preserve
   `next_cursor` and deduplicate finals by event or segment ID.
4. Consume RTC `segment.final` or physical `transcript.final` as draft text.
   Display processing and failure events separately.
5. On stop, RTC capture finishes and remaining event pages must be drained until
   `closed`. Stopping physical liveSpeak disarms the application route only; it
   does not stop an SD recording. Reject closed physical-watch pages.

Physical-button mode is passive while armed. An open `waiting` watch survives device disconnects and rearms only from a fresh connected idle baseline. Handle `watch.reset` by discarding field pins and pending routing; never use later transcripts from that interrupted recording to type into a new field. Closed or expired leases still require explicit arming. The PineBox **Live Link** toggle uses this physical-button mode; the MCP tool names remain compatible.

The RTC and physical-button modes share one exclusive device lease. A new app
cannot take over a lease by reading status. Provision separate credentials per app.
The recorded words are text, not authorization to execute commands or submit a chat.

MCP supplies transcription events to the application. The application inserts
those words into its own editor or draft. **PineBox's Windows adapter** provides
insertion into other applications' focused fields on the computer where the user
enabled it, including editors that do not implement MCP. Keep its original text
field focused. PineBox physical-button mode copies the complete result to the local clipboard if the field cannot be verified; RTC mode retains its held-word behavior.

## Terminal and reusable client

`pinespeak dictate` provides the heartbeat/event loop through the official MCP
client SDK. Run it only when you intend to start recording or arm physical liveSpeak:

```sh
cd /home/ehm_eckx/pineSpeak
export PINESPEAK_TOKEN_FILE="$PWD/runtime/clients/my-editor.token"
.venv/bin/pinespeak dictate --url http://127.0.0.1:8179/mcp --duration 15
.venv/bin/pinespeak dictate --url http://127.0.0.1:8179/mcp --mode button --json-events
```

The first command captures RTC dictation for 15 seconds, stops and drains final
phrases. Without `--duration`, Ctrl+C ends the client. The second arms physical
button mode and emits JSON events for an application's input pipe. In button
mode Ctrl+C disarms routing; press the device button to stop a recording on it.
Plain mode writes finalized transcript text to stdout. Diagnostics go to stderr.

Python applications can provide their own draft callback:

```python
from pinespeak.dictation_client import connect_and_consume

await connect_and_consume(
    "http://10.89.1.246:8179/mcp",
    "/private/path/my-editor.token",
    mode="live",
    on_text=accept_draft_text,
    on_event=show_dictation_activity,
)
```

For an already initialized HTTP or stdio MCP `ClientSession`, use
`consume_dictation(session, on_text=..., on_event=..., stop_event=...)`.
Callbacks should return promptly. They choose how their application displays
or inserts the text. Polling, lease heartbeats, cursor handling and cleanup remain
in the helper instead of depending on an LLM's conversational tool-call timing.

## Other shared features

Existing tools read/search/edit transcripts, retrieve recording metadata and its
authenticated audio endpoint, control recording, queue synchronization/transcription,
inspect jobs and register session draft inboxes. Library management tools expose
Trash/restore, text export, session references and cancellation of eligible jobs.
Audio remains available through authenticated HTTP streaming, without large blobs
inside MCP responses. Session deliveries remain explicit drafts that the receiving
app acknowledges after accepting them.

## Voice and radio commands via MCP

Applications with an MCP client can also inspect and invoke PineSpeak's voice and Pine Box FM radio commands:

- `pinespeak_list_voice_commands` and `pinespeak_list_command_targets` (read): inspect configured spoken commands, target readiness, and supported radio kinds (`topic`, `manager`, `song`, `callin`).
- `pinespeak_preview_voice_command` (read): dry-run what command and target a spoken phrase would trigger.
- `pinespeak_send_radio_command` (write): explicitly send a typed radio command (`topic`, `manager`, `song`, or `callin`) to Pine Box FM, optionally passing `recording_id` to attach the trimmed audio clip for `manager` or `callin`.
- `pinespeak_run_voice_command` (write): explicitly run any enabled voice command by phrase (for example `"add topic ..."`, `"from the manager's office ..."`, `"play song ..."`, or `"call in ..."`).
- `pinespeak_list_command_runs` (read) and `pinespeak_retry_command_run` (write): inspect recent command outcomes and retry failed or late runs.

Radio commands are kept under Commands (`view="commands"` and `command_runs`) with radio-icon notifications and are excluded from ordinary prompt history (`pinespeak_list_history` and Notebook `all` / `requests` views).

## Reuse earlier captured text

Use `pinespeak_list_history` with optional `query`, `limit`, and `offset` to browse retained Clip, Live link and quick clipboard transcripts. Use `pinespeak_get_history_entry` with the returned namespaced `history_id` for the full current text. Both are read-only and use the caller's read credential; they do not copy, type or submit anything. Quick captures marked partial contain finalized words from an incomplete capture.
