"""Captures that are probably not anything someone meant to say: silence, noises, a stray word."""
import re
from functools import lru_cache

from . import sense

KINDS = ("silence", "sound", "one", "two", "cut", "repeat", "noise")
NOISE = "EXISTS(SELECT 1 FROM mostly_noise z WHERE z.id=prompts.id)"  # found out from the sound, not from the words
LONGEST = 400  # letters; anything longer was said on purpose, unless it is the same words all along
_MARKED = re.compile(r"\*[^*]{1,60}\*|\[[^\]]{1,60}\]|\([^)]{1,60}\)")
_WORD = re.compile(r"[^\W_]+(?:['\u2019-][^\W_]+)*")
_NO_SPACES = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")  # words are not set apart in these


# Sounds that are written down like words, but say nothing. Parts of one, as in "h-hum", count each.
_SOUND = re.compile(r"(?:h|m+|h+u+m+|h+m+|u+h+|u+m+|m+h+m*|a+h+|o+h+|e+h+|e+r+m*|h+u+h+|h+a+h?|u+g+h+|a+r+g+h+|p?s+h+|t+s+k+|p+f+t*)")


def hums(said):
    """Whether there is no word among these at all."""
    return all(_SOUND.fullmatch(part) for word in said for part in re.split(r"['\u2019-]", word))


def _loops(text):
    """A transcriber that got stuck over noise writes one sentence over and over. Fewer than 60 words besides that are strays."""
    said = [w.lower() for w in _WORD.findall(text)]
    if len(said) < 60 or len(set(said)) > min(85, len(said) / 2):  # quick, as nearly every text ends here
        return False
    share = sense.stuck(text)
    return share >= .6 and len(said) * (1 - share) < 60


@lru_cache(maxsize=20000)
def kind(text):
    """Which kind of failed capture this is, or None for something that was said."""
    text = (text or "").strip()
    if len(text) > LONGEST and _loops(text):
        return "repeat"
    if len(text) > LONGEST or _NO_SPACES.search(text) or "://" in text:
        return None
    said = [w.lower() for w in _WORD.findall(_MARKED.sub(" ", text))]
    if not said:
        return "sound" if _WORD.search(text) else "silence"
    if hums(said):
        return "sound"
    if len(said) <= 2:
        return "one" if len(set(said)) == 1 and len(said) == 1 else "two"
    if len(set(said)) == 1 or len(set(said)) == 2 and len(said) >= 6:
        return "repeat"
    if len(said) <= 6 and re.search(r"(?:\.\.+|\u2026|-|\u2014)$", text):
        return "cut"
    return None


# What the transcriber writes when nobody spoke.
_NOBODY = {"you", "thank you", "thanks", "thank you very much", "thank you so much", "thanks for watching", "thank you for watching", "bye", "bye bye"}


@lru_cache(maxsize=20000)
def sure(text):
    """Clearly nothing anyone meant to say: these leave the other lists without being asked.
    Two words or a cut-off line can be meant ("buy bread"), so they stay until reviewed."""
    return kind(text) in ("silence", "sound", "repeat") or " ".join(_WORD.findall((text or "").lower())) in _NOBODY


FEWEST = 6  # words. A recording of StageFright with fewer says nothing worth a line in its list


@lru_cache(maxsize=20000)
def words(text):
    """How many words a very short text has, or None if it is long enough to be listed."""
    text = (text or "").strip()
    if len(text) > LONGEST:
        return None
    said = [w.lower() for w in _WORD.findall(_MARKED.sub(" ", text))]
    n = 0 if hums(said) else len(said)
    if _NO_SPACES.search(text):  # about two letters to a word
        n = max(n, len(_NO_SPACES.findall(text)) // 2)
    return n if n < FEWEST else None


# Never one that was kept, changed or filed by hand. One without any word is kept by the tick only.
SHORT = "(short_words(prompts.text) IS NOT NULL AND whole<2 AND (short_words(prompts.text)=0 OR page IS NULL AND title IS NULL AND tags='[]' AND projects_set=0 AND parent IS NULL AND filed_day IS NULL AND NOT EXISTS(SELECT 1 FROM prompt_files f WHERE f.page=prompts.id) AND NOT EXISTS(SELECT 1 FROM prompt_book_pages b WHERE b.prompt_id=prompts.id)))"


def use(db):
    db.create_function("short_words", 1, words, deterministic=True)
    db.create_function("failed_sure", 1, lambda text: int(sure(text)), deterministic=True)
    db.create_function("failed_kind", 1, kind, deterministic=True)


# Never what someone wrote, changed, tagged, filed or kept, nor an idea or a command.
WHERE = ["(failed_kind(text) IS NOT NULL OR " + NOISE + ")", "whole=0", "board=0", "source!='note'", "page IS NULL", "title IS NULL", "tags='[]'",
         "idea=0", "reminder=0", "awaiting_idea=0", "projects_set=0", "parent IS NULL", "filed_day IS NULL", "place IS NULL", "run.id IS NULL", "NOT EXISTS(SELECT 1 FROM prompt_files f WHERE f.page=prompts.id)",
         "NOT EXISTS(SELECT 1 FROM prompt_book_pages b WHERE b.prompt_id=prompts.id)", "NOT EXISTS(SELECT 1 FROM prompts c WHERE c.parent=prompts.id AND c.removed_at IS NULL)"]
