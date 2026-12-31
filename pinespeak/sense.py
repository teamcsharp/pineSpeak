"""Tell real words from what Whisper makes up. Over noise it gets stuck and writes one sentence over and over, or a stray word a minute."""
import array
import io
import re
import sys
import wave

from . import phantom

RATE = 16000
PIECE, EASY = 28 * RATE, 8 * RATE  # Whisper hears 30 seconds at a time; a piece ends where it is quietest in its last 8
FRAME = RATE // 20
SURE = -0.7  # mean log probability of the words. Speech lies between 0 and -0.5, words made up from noise at -0.8 and below
DENSE, RATE_OF_TALK = 25, 20  # words in one piece, or a minute over all of it: somebody was dictating
LONG, STRAY = 120, 8  # seconds, and words a minute
_QUIET = re.compile(r"silence|blank|quiet", re.I)
_WORD = re.compile(r"[^\W_]+(?:['\u2019-][^\W_]+)*")


def _runs(said):
    """Where the same words, up to 25 of them, come again and again: (from, to, how many words are repeated)."""
    out, i = [], 0
    while i < len(said):
        best = None
        for n in range(1, min(25, (len(said) - i) // 4) + 1):
            end = i + n
            while end < len(said) and said[end] == said[end - n]:
                end += 1
            if end - i >= max(4 * n, 12) and (best is None or end > best[1]):
                best = (i, end, n)
        if best:
            out.append(best)
            i = best[1]
        else:
            i += 1
    return out


def stuck(text):
    """How much of a text, from 0 to 1, is the same words again and again."""
    said = [w.lower() for w in _WORD.findall(text or "")]
    return sum(b - a - n for a, b, n in _runs(said)) / len(said) if said else 0.0


def doubtful(text, seconds):
    """Whether it is worth listening again: words in a loop, or hardly any for the time."""
    said = len(_WORD.findall(text))
    return stuck(text) > 0 or 0 < said < 0.6 * (seconds - 4)


def pieces(wav):
    """The recording in parts of at most 28 seconds, cut where it is quiet."""
    with wave.open(io.BytesIO(wav)) as r:
        if (r.getnchannels(), r.getsampwidth(), r.getframerate()) != (1, 2, RATE):
            return []
        raw = r.readframes(r.getnframes())
    pcm = array.array("h", raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        pcm.byteswap()
    out, at = [], 0
    while at < len(pcm):
        end = at + PIECE
        if end < len(pcm):
            end = min(range(end - EASY, end, FRAME), key=lambda k: sum(x * x for x in pcm[k:k + FRAME:4])) + FRAME // 2
        else:
            end = len(pcm)
        if end - at >= RATE // 2 or not out:
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
                w.writeframes(raw[at * 2:end * 2])
            out.append(buffer.getvalue())
        at = end
    return out


def length(wav):
    with wave.open(io.BytesIO(wav)) as r:
        return r.getnframes() / r.getframerate()


def heard(segments):
    """The words of one piece that were clearly heard."""
    kept = []
    for s in segments:
        text = phantom.words_only(s.get("text") or "").strip()
        if _WORD.search(text) and float(s.get("avg_logprob", 0)) >= SURE and stuck(text) < 0.5:
            kept.append(text)
    text = " ".join(kept)
    return "" if stuck(text) >= 0.5 else text


def noisy(segments):
    """Whether a piece holds sounds or guesses instead of words. A quiet room is no noise."""
    for s in segments:
        said, clear = s.get("text") or "", phantom.words_only(s.get("text") or "").strip()
        if _QUIET.search(said):
            continue
        if _WORD.search(said) and not _WORD.search(clear) or _WORD.search(clear) and float(s.get("avg_logprob", 0)) < SURE:
            return True
    return False


def judge(text, parts, seconds, loud=0):
    """The words to keep of a doubtful text, and whether it is mostly noise, given what was clearly heard in each piece."""
    clear = " ".join(p for p in parts if p)
    many = [len(_WORD.findall(p)) for p in parts]
    if stuck(text) == 0:  # minutes of noise with a stray word now and then, or nothing clear at all
        return text, not clear or seconds >= LONG and max(many) < DENSE and sum(many) * 60 < STRAY * seconds and loud * 2 >= len(parts)
    return clear, max(many, default=0) < DENSE and sum(many) * 60 < RATE_OF_TALK * seconds
