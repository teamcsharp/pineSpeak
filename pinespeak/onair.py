"""What was said into the pendant, as an MP3 for the radio: without the words that launched it, and at a steady level."""
import asyncio
import re
import tempfile
from pathlib import Path

HEAD = 15  # seconds in which the launching words are looked for
WAIT = 60  # a recording reaches Spark a little after its words do


def _letters(text):
    return re.sub(r"[\W_]+", "", str(text).lower())


def after_launch(words, triggers):
    """(second at which the message starts, its first words), given (word, start, end) in order. None when no trigger is heard near the start."""
    said = [(_letters(w), start, end) for w, start, end in words]
    said = [w for w in said if w[0]]
    best = None
    for first in range(min(5, len(said))):  # "hey", "okay so"
        for trigger in map(_letters, triggers):
            got = ""
            for at in range(first, len(said)):
                got += said[at][0]
                if not trigger.startswith(got):
                    break
                if got == trigger:
                    if at + 1 < len(said) and (best is None or at > best):
                        best = at
                    break
        if best is not None:
            return max(said[best][2], said[best + 1][1] - .12), [w[0] for w in said[best + 1:best + 4]]
    return None


async def exactly(listen, start, first):
    """Word times are off by up to a second, so the cut is listened to and moved until the message's first words come first.

    listen(second) gives the words heard from there on."""
    early, late = None, None
    for _ in range(10):
        heard = [w for w in map(_letters, (await listen(start)).split()) if w][:7]
        if heard[:len(first)][:2] == first[:2]:
            return start
        if first[0] in heard:  # words from before it are still there
            early = start
            start = (early + late) / 2 if late is not None else start + .2
        else:  # its first word is gone, or cut in half
            late = start
            start = (early + late) / 2 if early is not None else max(0, start - .2)
        if early is not None and late is not None and late - early < .03:
            break
    return early if early is not None else max(0, start)


async def _ffmpeg(*arguments):
    process = await asyncio.create_subprocess_exec("ffmpeg", "-nostdin", "-loglevel", "error", "-y", *map(str, arguments),
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, problem = await asyncio.wait_for(process.communicate(), 120)
    except BaseException:
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode:
        raise RuntimeError("ffmpeg: " + problem.decode(errors="replace")[-200:])
    return out


def stored(store, prompt_id):
    kind, key = prompt_id.split(":", 1)
    with store.connection() as db:
        row = db.execute("SELECT path FROM recordings WHERE trashed_at IS NULL AND path IS NOT NULL AND " + ("id=?" if kind == "recording" else "session_id=?"), (key,)).fetchone()
    return Path(row["path"]) if row and Path(row["path"]).is_file() else None


async def clip(store, whisper, prompt_id, triggers, wait=WAIT):
    """The MP3, or None when there is no recording or the launching words cannot be told apart from the message."""
    for _ in range(int(wait) + 1):
        path = stored(store, prompt_id)
        if path or not wait:
            break
        await asyncio.sleep(1)
    if not path:
        return None
    head = await _ffmpeg("-i", path, "-t", HEAD, "-ar", 16000, "-ac", 1, "-f", "wav", "pipe:1")
    found = after_launch(await whisper.word_times(head), triggers)
    if found is None:
        return None

    async def listen(second):
        return " ".join(w for w, _, _ in await whisper.word_times(await _ffmpeg("-ss", f"{second:.3f}", "-i", path, "-t", 5, "-ar", 16000, "-ac", 1, "-f", "wav", "pipe:1")))
    start = await exactly(listen, *found)
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "message.mp3"
        # Rumble out, silence off the end, and as loud as speech on the radio is.
        await _ffmpeg("-ss", f"{start:.3f}", "-i", path, "-ac", 1, "-ar", 44100, "-af",
                      "highpass=f=70,areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.25,areverse,loudnorm=I=-16:TP=-1.5:LRA=9,aresample=44100",
                      "-c:a", "libmp3lame", "-b:a", "128k", out)
        return out.read_bytes()
