"""Take out what nobody said: the "Thank you." or "Okay." that Whisper writes for the silence at the end of a recording, and the
sounds it describes, such as "*sad music*"."""
import array
import io
import re
import sys
import wave

_PHRASE = r"(?:thank you(?: (?:so|very) much)?(?: for (?:watching|listening))?|thanks(?: for (?:watching|listening))?|bye(?:[ -]bye)?|you|ok(?:ay)?|yeah|oh)"
_SENTENCE = re.compile(r"[.!?\u2026\n]\s*(?:" + _PHRASE + r"[.!?\s]*)+$", re.I)
FRAME = 480  # 30 ms
KEEP = 4000  # a quarter of a second after the last word
LISTEN = 12 * 16000  # enough of the end to tell, and quick


# Nobody can speak an asterisk or a square bracket: what stands between them describes a sound. Round brackets are used
# for words as well, so there the sound has to be named.
_HEARD = (r"music|laugh\w*|chuckl\w*|giggl\w*|sigh\w*|cough\w*|sneez\w*|sniff\w*|gasp\w*|groan\w*|applau\w*|clapping|cheer\w*|silence|noises?|static|"
          r"beep\w*|buzz\w*|ding|click\w*|knock\w*|footsteps|crickets|bark\w*|meow\w*|inaudible|unintelligible|indistinct|speaking|blank[_ ]audio|singing|humming|whistl\w*|breath\w*")
_SOUND = re.compile(r"(?<![\w*])\*{1,2}(?! )[^*\n]{1,80}(?<! )\*{1,2}(?![\w*])|\[[^\]\n]{1,80}\]|[\u2669-\u266c][^\u2669-\u266c\n]{0,200}[\u2669-\u266c]|[\u2669-\u266c]"
                    r"|\((?=[^()\n]*\b(?:" + _HEARD + r")\b)[^()\n]{1,50}\)", re.I)


# "Things like *sad music*" was said, and only marked as if it were a sound.
_NAMED = re.compile(r"(\b(?:like|as|say|says|said|saying|words?|called|the|an?|of|for|and|or)\s+)\*{1,2}(?! )([^*\n]{1,80})(?<! )\*{1,2}(?![\w*])", re.I)


def words_only(text):
    """The spoken words, without descriptions of sounds. Empty when there was nothing else."""
    plain = _NAMED.sub(r"\1\2", text)
    left, found = _SOUND.subn(" ", plain)
    if not found:
        return plain
    left = re.sub(r"[ \t]{2,}", " ", re.sub(r"(?m)^[\s.,;:!?\u2026-]+", "", left)).strip()
    left = re.sub(r"([.!?\u2026,;:])\s+[.,;:](?=\s|$)", r"\1", left)
    return left if re.search(r"\w", left) else ""


def ending(text):
    """Where a last sentence starts that Whisper is known to make up, or None. Never the whole text."""
    text = text.rstrip()
    found = _SENTENCE.search(text)
    return found.start() + 1 if found and text[:found.start()].strip() else None


def spoken_part(wav):
    """The last seconds of the recording, up to the last thing louder than the room, or None when there is no quiet end to leave out."""
    with wave.open(io.BytesIO(wav)) as r:
        if (r.getnchannels(), r.getsampwidth(), r.getframerate()) != (1, 2, 16000):
            return None
        raw = r.readframes(r.getnframes())
    pcm = array.array("h", raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        pcm.byteswap()
    level = [(sum(x * x for x in pcm[i:i + FRAME]) / FRAME) ** .5 for i in range(0, len(pcm) - FRAME + 1, FRAME)]
    if len(level) < 20:
        return None
    ranked = sorted(level)
    enough = max(ranked[len(ranked) // 10] * 5, ranked[int(len(ranked) * .95)] * .1)
    if enough > ranked[int(len(ranked) * .95)] * .5:  # a loud room: speech cannot be told from it by loudness
        enough = ranked[int(len(ranked) * .95)] * .5
    for last in range(len(level) - 1, 3, -1):
        if level[last] > enough and sum(x > enough for x in level[last - 4:last + 1]) >= 3:
            break
    else:
        return None
    end = (last + 1) * FRAME + KEEP
    if end >= len(pcm) - FRAME:
        return None
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(raw[max(0, end - LISTEN) * 2:end * 2])
    return out.getvalue()
