# Returning recordings and session references

When the Clip comes back into range, Spark checks for it every 10 seconds,
refreshes its recording list, and resumes incomplete downloads from verified
local chunks. Device extraction runs separately from transcription, so a long
rant already being processed does not stop the next recording from downloading.
Verified local recordings can finish transcribing while the Clip is away.

This runs in the PineSpeak service without a Pine Box window open. PinePiP
shows waiting, checking, syncing, and transcription activity with queue counts.
Your recordings remain on the Clip unless you explicitly delete their device
copies. Live link remains a separate, explicitly enabled mode.

Transfers that lose the connection keep their progress. A transport failure
that exhausts its current retry budget can resume after a confirmed return.
Cancelled, trashed, or invalid audio is not silently requeued. Recordings that
were saved before a restart but not yet queued for transcription are recovered
at startup and during the periodic check.

Start a recording with an explicit session name, then continue speaking:

> Session Garden plan. Move the tomatoes to the sunnier bed.

Also accepted: "Session Garden plan:", "Session: Garden plan.",
"For session Garden plan.", and "This is for session Garden plan."
Use a period or colon after the session name. A name can be up to 160
characters; the opening must be on one line. References later in the
recording are ordinary transcript content.

PineSpeak keeps the entire original machine transcript and every saved
text correction. `session_reference` is a separate label; `body_text` is
a derived view without the recognized opening. Neither rewrites the audio
or the transcript. New transcription completion events carry the label.

A label is matched against registered session names or IDs after Unicode,
case and whitespace normalization. It must match exactly one destination.
Similar names are not guessed. Duplicate names or name/ID collisions stay
ambiguous until you choose or edit the label. Offline registered sessions
can still match. Matching is refreshed when entries are read, so a session
registered later becomes discoverable without retranscribing the recording.

Labels prepare the recording for review and selection. They never create
a delivery, submit a message, execute instructions, or start Live link.
The existing Send action still creates an explicit draft for the chosen
session.

## Service interface

Every entry includes:

```json
{
  "session_reference": {
    "label": "Garden plan",
    "source": "spoken",
    "match_status": "matched",
    "destination_id": "garden-plan",
    "destination_name": "Garden plan",
    "kind": "agent"
  },
  "body_text": "Move the tomatoes to the sunnier bed."
}
```

`source` is `spoken`, `manual`, or `none`. `match_status` is `matched`,
`unmatched`, `ambiguous`, or `none`; destination fields occur only for one
exact match. These fields are available through the ordinary REST and MCP
entry/list/search results.

With write access, PATCH `/api/v1/pinespeak/entries/{id}`:

- `{"session_reference":"Other session"}` saves a manual label.
- `{"session_reference":null}` returns to spoken-opening detection.
- `{"session_reference":""}` suppresses the label and leaves `body_text`
  equal to the full transcript.

Manual labels survive retranscription, audio revisions and service
restarts. Control characters and values over 160 characters are rejected.

GET `/api/v1/pinespeak/entries?session_reference=Garden%20plan` filters by
the exact normalized label, with the usual pagination. The same parameter
works with `/recordings`, `/transcripts`, and `/search`.

Schema version 4 adds a nullable manual-reference column. Existing audio,
text, edits, trash state, device deletion state, and inbox deliveries are
preserved.
