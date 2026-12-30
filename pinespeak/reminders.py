"""Things to be reminded of: what was said, when it is due, and telling the PC in use."""
import re
import threading
import time
from datetime import date, datetime, timedelta

_SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_NUMBERS = {w: n for n, w in enumerate(_SMALL)} | {"a": 1, "an": 1, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90}
_N = r"(?:\d{1,4}(?:\.\d+)?|" + "|".join(sorted(map(re.escape, _NUMBERS), key=len, reverse=True)) + ")"
_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_MONTHS = "january february march april may june july august september october november december".split()
_UNITS = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400, "week": 604800}
_IN = re.compile(rf"\b(?:in|after)\s+(?:(?:about|another)\s+)?(?:(?P<half>half an hour)|(?P<n>{_N})(?P<and>\s+and a half)?\s+(?P<unit>second|sec|minute|min|hour|hr|day|week|month)s?(?P<late>\s+and a half)?)\b", re.I)
_AT = re.compile(rf"\b(?:(?:at|by|around)\s+)?(?:(?P<word>noon|midday|midnight)|(?P<h>\d{{1,2}}|{'|'.join(_SMALL[1:13])})(?::(?P<m>[0-5]\d)|\s+(?P<mw>fifteen|thirty|forty-five))?\s*(?P<half>[ap]\.?\s?m\b\.?|o'?clock)?)(?![\w:%])", re.I)
_DATE = re.compile(rf"\b(?:on\s+)?(?:(?P<mon>{'|'.join(m[:3] + '(?:' + m[3:] + ')?' for m in _MONTHS)})\.?\s+(?:the\s+)?(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y>20\d\d))?|the\s+(?P<only>\d{{1,2}})(?:st|nd|rd|th))\b", re.I)
_DAY = re.compile(rf"\b(?:(?P<tomorrow>tomorrow)|(?P<today>today|this (?=morning|afternoon|evening))|(?P<tonight>tonight)|(?P<week>next week)|(?P<month>next month)|(?:on|this|next)?\s*(?P<name>{'|'.join(_DAYS)}))\b", re.I)
_PART = re.compile(r"\b(?:in the |this )?(?P<part>morning|afternoon|evening|night)\b", re.I)
_PARTS = {"morning": 9, "afternoon": 14, "evening": 18, "night": 20}
_JOIN = re.compile(r"^(?:[\s,.:;-]|(?:to|that|about|and|please|me)\b)+", re.I)


def _number(word):
    try:
        return float(word)
    except ValueError:
        return float(_NUMBERS[word.lower()])


def _read(text, said_at):
    """When it is for, as a time, and which parts of the text said so."""
    now, spans = datetime.fromtimestamp(said_at), []
    m = _IN.search(text)
    if m:
        spans.append(m.span())
        if m["half"]:
            return said_at + 1800, spans
        n = _number(m["n"]) + (0.5 if m["and"] or m["late"] else 0)
        if m["unit"].lower() == "month":
            at = now + timedelta(days=30 * n)
        else:
            at = now + timedelta(seconds=n * _UNITS[m["unit"].lower()])
        clock = _clock(text, spans) if m["unit"].lower() in ("day", "week", "month") else None
        if clock:
            at = at.replace(hour=clock[0], minute=clock[1], second=0, microsecond=0)
        return at.timestamp(), spans
    day = None
    m = _DATE.search(text)
    if m:
        try:
            if m["only"]:
                day = now.date().replace(day=int(m["only"]))
                if day < now.date():
                    day = (day.replace(day=1) + timedelta(days=32)).replace(day=int(m["only"]))
            else:
                month = next(i for i, name in enumerate(_MONTHS, 1) if name.startswith(m["mon"].lower()[:3]))
                day = date(int(m["y"] or now.year), month, int(m["d"]))
                if day < now.date() and not m["y"]:
                    day = day.replace(year=day.year + 1)
            spans.append(m.span())
        except ValueError:
            day = None
    hour, near = None, False
    m = _DAY.search(text) if day is None else None
    if m:
        spans.append(m.span())
        if m["tomorrow"]:
            day = now.date() + timedelta(days=1)
        elif m["week"]:
            day = now.date() + timedelta(days=7)
        elif m["month"]:
            day = now.date() + timedelta(days=30)
        elif m["name"]:
            day = now.date() + timedelta(days=(_DAYS.index(m["name"].lower()) - now.weekday() - 1) % 7 + 1)
        else:
            day, near = now.date(), True
            hour = 20 if m["tonight"] else None
    m = _PART.search(text)
    # "Good morning" is not a time, "in the morning" and "tomorrow morning" are.
    part = m["part"].lower() if m and (day or m[0].lower() != m["part"].lower()) else None
    if part:
        spans.append(m.span())
        hour = _PARTS[part]
    clock = _clock(text, spans, bare=day is not None)
    if clock:
        h, minute, sure = clock
        if not sure and h <= 12:
            evening = part in ("afternoon", "evening", "night") or hour == 20
            h = h % 12 + (12 if evening or (h == 12 or h < 7) and part != "morning" else 0)
        if day is None:
            base = now.replace(hour=h, minute=minute, second=0, microsecond=0)
            tries = [base, base + timedelta(days=1)]
            if not sure and part is None:  # "at 5" is the next 5 o'clock while people are up
                tries = sorted(t for d in (0, 1) for x in (h % 12, h % 12 + 12) if 7 <= x <= 22
                               for t in [now.replace(hour=x, minute=minute, second=0, microsecond=0) + timedelta(days=d)])
            return next(t for t in tries if t > now).timestamp(), spans
        at = datetime.combine(day, datetime.min.time()).replace(hour=h, minute=minute)
        if near and at <= now and not sure and h < 12:
            at += timedelta(hours=12)
        return at.timestamp(), spans
    if day is None and hour is None:
        return None, []
    at = datetime.combine(day or now.date(), datetime.min.time()).replace(hour=hour or (18 if near else 9))
    if at <= now:
        at = now + timedelta(hours=1) if near else at + timedelta(days=1)
    return at.timestamp(), spans


def _clock(text, spans, bare=False):
    """(hour, minute, certain) from "at 5", "5:30", "3 pm" or "noon". A loose number is not a time."""
    for m in _AT.finditer(text):
        if any(a < m.end() and m.start() < b for a, b in spans):
            continue
        half = re.sub(r"[^a-z]", "", (m["half"] or "").lower())
        if m["word"]:
            spans.append(m.span())
            return (0 if m["word"].lower() == "midnight" else 12), 0, True
        introduced = re.match(r"(?:at|by|around)\s", m[0], re.I)
        # "at 5 items" and "by 3 people" go on; "at 5 to call" and "at 5 tomorrow" do not.
        after = re.match(r"\s*(?:$|[.,;!?]|(?:to|that|about|on|in|today|tonight|tomorrow|this|next|and|for|please|" + "|".join(_DAYS) + r")\b)", text[m.end():], re.I)
        if not (half or m["m"] or introduced and after):
            continue
        h, minute = int(_number(m["h"])), int(m["m"] or _NUMBERS.get((m["mw"] or "").lower(), 0))
        if h > 23:
            continue
        spans.append(m.span())
        if half in ("am", "pm") and 1 <= h <= 12:
            return h % 12 + (12 if half == "pm" else 0), minute, True
        return h, minute, h > 12 or h == 0
    return None


def when(text, said_at):
    """The time a reminder asks for, or None when it names none."""
    try:
        return _read(" ".join(str(text or "").split()), said_at)[0]
    except (ValueError, OverflowError, StopIteration):
        return None


def words(rest, said_at=0):
    """What to be reminded of, without "to" and a time in front of it."""
    text = " ".join(rest.split())
    for _ in range(4):
        text = _JOIN.sub("", text)
        try:
            lead = next((b for a, b in _read(text, said_at or time.time())[1] if a == 0), 0)
        except (ValueError, OverflowError, StopIteration):
            lead = 0
        after = _JOIN.sub("", text[lead:])
        if not lead or not after:
            break
        text = after
    return text[:1].upper() + text[1:]


def spoken(at):
    """A time in words, such as "Tue, Dec 30 at 5:00 PM"."""
    t = datetime.fromtimestamp(at)
    return f"{t:%a, %b} {t.day} at {t.hour % 12 or 12}:{t:%M %p}"


class Due:
    """Hands each due reminder to the PC in use. One nobody answered is shown again after an hour."""
    EVERY, AGAIN, AWAY = 3.0, 3600.0, 300.0

    def __init__(self, store):
        self.store, self._lock, self._looked = store, threading.Lock(), 0.0

    def claim(self, idle_seconds=None):
        if idle_seconds is not None and idle_seconds > self.AWAY:
            return []  # it waits until someone is at the computer
        now = time.time()
        with self._lock:
            if now - self._looked < self.EVERY:
                return []
            self._looked = now
        with self.store.connection() as db:
            due = "reminder=1 AND done_at IS NULL AND removed_at IS NULL AND due_at<=? AND (reminded_at IS NULL OR reminded_at<=?)"
            if not db.execute("SELECT 1 FROM prompts WHERE " + due, (now, now - self.AGAIN)).fetchone():
                return []
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id,coalesce(title,'') AS title,text,due_at FROM prompts WHERE " + due + " ORDER BY due_at LIMIT 5", (now, now - self.AGAIN)).fetchall()
            for r in rows:
                db.execute("UPDATE prompts SET reminded_at=? WHERE id=?", (now, r["id"]))
        return [{"id": r["id"], "title": r["title"], "text": r["text"][:600], "due": spoken(r["due_at"]), "due_at": r["due_at"]} for r in rows]
