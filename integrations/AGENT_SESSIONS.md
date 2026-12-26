# Agent session drafts

PineSpeak can deliver a reviewed transcript to a named coding or agent session.
The destination receives a draft. Delivery does not submit a prompt, run a
command, or press Enter.

Each receiving client needs its own PineSpeak credential with `read,write`
scopes. It registers a destination and keeps that destination online by
heartbeating every 60 seconds. An inactive destination stays listed and can
receive queued text.

## CLI example

Use the dependency-free example in this directory from the receiving system.
Set its private token file path; the client never prints the token.

```sh
export PINESPEAK_URL=http://10.89.1.246:8179
export PINESPEAK_TOKEN_FILE=/private/path/coding-session.token
python3 integrations/agent_session.py watch --id my-project-session --name "My project session"
```

The watch command registers an agent destination, maintains its heartbeat,
reconnects after temporary outages, and prints newly received drafts as JSON
lines. It pages the inbox so a large queue does not hide later drafts.
Terminal control characters in transcripts are JSON-escaped.

The PinePiP destination picker can now select **My project session**. Sending
a transcript queues it for that destination. The receiving client still
decides how to present it to the user.

For separate read and review steps:

```sh
python3 integrations/agent_session.py register --id my-project-session --name "My project session"
python3 integrations/agent_session.py pending --id my-project-session --limit 100 --offset 0
python3 integrations/agent_session.py claim DELIVERY_ID
python3 integrations/agent_session.py acknowledge DELIVERY_ID
```

Claiming marks a draft as being reviewed. Acknowledging explicitly marks it
received. Neither command submits it to a model or shell. The watch command
does neither automatically.

## REST and MCP contract

The authenticated REST prefix is `/api/v1/pinespeak`:

- `POST /destinations`: register or heartbeat `{id,name,kind:"agent"}`.
- `GET /destinations`: list targets with online status and pagination.
- `POST /deliveries`: queue `{destination_id,text,recording_id?}`.
- `GET /deliveries/{id}`: read the delivery receipt.
- `GET /destinations/{id}/deliveries`: read the receiving client's inbox.
- `POST /deliveries/{id}/claim`: mark review in progress.
- `POST /deliveries/{id}/acknowledge`: mark received.

MCP exposes the matching `register_destination`, `list_destinations`,
`send_delivery`, `get_delivery`, `list_inbox`, `claim_delivery`, and
`acknowledge_delivery` tools. Inbox reads and acknowledgements are restricted
to the registered destination's client. A delivery always has `mode:"draft"`
and `untrusted_text:true`.

Connecting an existing coding application requires that application or its
agent to consume this inbox through REST, MCP, or the example client. PineSpeak
does not attach to arbitrary terminals or inject keystrokes through this inbox.

## Pine Box conversation

The local **Pine Box conversation** destination opens an editable review
dialog. **Send to Pine Box** is a separate explicit action and uses the
existing PineTalkDot.act(text) conversation interface when available. When that direct interface is unavailable, desktop
PiP uses its authenticated native pineDesktop.post bridge to the existing
/v1/chat/completions route and displays Pine's reply in the dialog. Follow-up
messages keep the dialog's conversation context until the application reloads.
It does not use the desktop's Speak textarea, which is a text-to-speech control.
