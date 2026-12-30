# Radio commands: what PineSpeak sends to Pine Box

Written for whoever builds the Pine Box side. PineSpeak hears the words (pendant, Nabu, Notebook), decides that they are a
command, cuts the launching words out of the recording, and hands the message over. Pine Box puts it on the air.

PineSpeak calls two routes on the station (the same base address and bearer key it uses for `/api/dj/topics`),
implemented on Pine Box in `spark-agent/radio_voice_commands.py`. If an older Pine Box build does not answer the first
route, PineSpeak falls back to the older routes listed at the end.

## `GET /api/radio/voice-command`

Answers what the station can take, for example `{"kinds": ["manager", "callin", "song", "topic"]}`.
Leave out a kind that is not built yet: PineSpeak then goes on using the older route for it.

## `POST /api/radio/voice-command`

`multipart/form-data`:

| Field | What it is |
|---|---|
| `id` | Unique for each command. The same `id` may be sent again when an answer was lost: do not air it twice. |
| `kind` | `manager`, `callin`, `song` or `topic` |
| `text` | What was said, without the launching words |
| `said_at` | When it was said, in Unix seconds |
| `source` | `pendant` or `nabu` |
| `audio` | MP3, mono, 44.1 kHz, about -16 LUFS, launching words and the silence at the end cut off. Sent with `manager` and `callin`. Missing when there is no recording, or when the launching words could not be cut out cleanly: then speak `text` with a station voice. |

Answer with any 2xx and `{"reply": "..."}`: one short sentence that PineSpeak shows, such as
`"On the air now; the DJs are answering it"`. Answer 4xx with `{"detail": "..."}` when it cannot be done; PineSpeak shows that and
does not try again. While the station does not answer at all, or answers 502, 503 or 504, PineSpeak tries again for a day.

## What each one is for

- **manager** ("From the manager's office, ..."): play the recording itself, made to sound as if it comes from upstairs. The DJs,
  guests and callers react to it. Keep the words and the recording with the manager's other pages for later use.
- **callin** ("Call in, ..."): a caller who says this one thing. Each host answers, and the guest when one is in the studio. Then the
  call ends in a way the wheel picks: hung up on, lost, and so on.
- **song** ("Play song, ..."): find the song, also from a vague hint ("X and Y" is the one by Coldplay), or else the nearest track.
  The DJs talk about the request and how hard it was to place.
- **topic** ("Add topic, ..." or "Topic, ..."): add it to the topics that the System 3 topic wheel draws from.

## What PineSpeak does until then

| Kind | Older route |
|---|---|
| manager | `/api/dj/upstairs`: the words are read by the manager's station voice, and the DJs answer |
| callin | `/api/dj/topics`, as "A caller said: ..." |
| song | `/api/music/search`, then `/api/dj/request` and a page from upstairs |
| topic | `/api/dj/topics`, next in line |
