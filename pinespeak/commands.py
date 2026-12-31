"""Voice commands: how a request starts decides what Spark does with it.

Commands live in the database and are edited in the notebook. A command only reaches a target
named in runtime/targets.json (server-owned: address, key file, MCP tool), and only words said
recently are acted on. Each thing said runs at most once.
"""
import asyncio
import base64
import json
import logging
import os
import re
import time
import uuid
from collections import OrderedDict
from pathlib import Path

import httpx

from . import relay

log = logging.getLogger("pinespeak.commands")
SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_commands (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, triggers TEXT NOT NULL, target TEXT NOT NULL,
 template TEXT NOT NULL DEFAULT '{all}', tool TEXT, arguments TEXT, by_name INTEGER NOT NULL DEFAULT 0,
 station_check TEXT, max_age REAL NOT NULL DEFAULT 86400, enabled INTEGER NOT NULL DEFAULT 1,
 created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS command_runs (
 id TEXT PRIMARY KEY, prompt_id TEXT NOT NULL UNIQUE, command_id TEXT NOT NULL, command_name TEXT NOT NULL,
 target TEXT NOT NULL, sent TEXT NOT NULL, state TEXT NOT NULL, reply TEXT,
 created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS command_runs_created ON command_runs(created_at DESC);
CREATE TABLE IF NOT EXISTS mcp_tools (
 target TEXT NOT NULL, name TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, schema TEXT NOT NULL, place INTEGER NOT NULL,
 PRIMARY KEY(target,name));
CREATE TABLE IF NOT EXISTS mcp_targets (target TEXT PRIMARY KEY, seen_at REAL, asked_at REAL NOT NULL, error TEXT);
"""
HOURS = 3600
KEEP_TRYING = 24 * HOURS  # both for words that reach Spark late and for systems that are down
RETRY = (2, 3, 5, 10, 15, 30)
TOPICS = ["topic", "add topic", "add a topic", "add to topics", "add to the topic wheel", "add to radio topics",
          "new topic", "radio topic", "topic for the radio", "add a topic to the radio"]
# Said to the station: kept under Commands, and left out of the other lists.
ON_AIR = ("radio", "djs", "manager", "callin", "repair")
# What the station calls them on its own route for these, see docs/RADIO_COMMANDS.md.
VOICE = {"radio": "topic", "djs": "song", "manager": "manager", "callin": "callin"}
# Reverse lookup from radio kind ("topic", "manager", "song", "callin") to (command_id, command_name, target).
RADIO_KINDS = {
    "topic": ("radio", "Give the DJs a topic", "radio"),
    "manager": ("manager", "From the manager", "manager"),
    "song": ("song", "Play a song", "djs"),
    "callin": ("callin", "Call in", "callin"),
}
# {all} is everything said, {rest} is what followed the trigger.
STARTERS = (
    dict(id="idea-board", name="Add to idea board", target="ideas", template="{rest}", max_age=0,
         triggers=["add to idea board", "add to the idea board", "add to my idea board", "add this to the idea board", "new idea"]),
    dict(id="radio", name="Give the DJs a topic", target="radio", template="{rest}",
         triggers=["to the radio", "to the radio station", "tell the radio", *TOPICS]),
    dict(id="manager", name="From the manager", target="manager", template="{rest}",
         triggers=["from the manager", "from the managers office", "managers office", "from the office",
                   "this is the manager", "message from the manager", "from the man upstairs"]),
    dict(id="callin", name="Call in", target="callin", template="{rest}",
         triggers=["call in", "callin", "call-in", "call into the radio", "call the radio", "call the station"]),
    dict(id="song", name="Play a song", target="djs", template="Play {rest}",
         triggers=["play song", "play the song", "play a song", "request song", "song request", "request a song"]),
    dict(id="djs", name="To the DJs", target="djs", template="{rest}",
         triggers=["to the DJs", "to the DJ", "tell the DJs", "tell the DJ", "message to the DJs"]),
    dict(id="reminder", name="Reminder", target="reminders", template="{rest}", max_age=0,
         triggers=["reminder", "remind me", "tell me later", "for later", "set a reminder", "set reminder"]),
    dict(id="command", name="Command, ...", target="pinebox", template="{rest}", by_name=1, triggers=["command"]),
    dict(id="export", name="Export from Pine Box", target="pinebox", template="{all}", station_check="parse_export_command",
         triggers=["export"]),
    dict(id="repair", name="Repair the station", target="repair", template="fix the show",
         triggers=["pine box get the station back up", "pine box bring the station back", "pine box fix the station",
                   "pine box repair the station", "get the station back up"]),
    dict(id="thor", name="Build for the Thor", target="gbox", template="For my AYN Thor handheld: {all}",
         triggers=["prepare a build for the thor", "make a build for the thor", "send a build to the thor"]),
    dict(id="pinebox", name="Pine Box, ...", target="pinebox", template="{rest}", by_name=1, triggers=["pine box"]),
    dict(id="gbox", name="gBox, ...", target="gbox", template="{rest}", by_name=1, triggers=["g box"]),
)
# Opens on the computer that was used last. PineLink there does it.
REPORT = dict(id="report", name="Computer report", target="pinelink", tool="computer_report", arguments="{}", template="{all}", max_age=600,
              triggers=["btok show me a report", "b tok show me a report", "be tok show me a report", "b talk show me a report", "show me a report of my computer", "show me a report on my computer", "computer report"])
BUILT_IN = {"ideas": "Idea board", "reminders": "Reminders", "djs": "Pine Box radio: the DJs", "radio": "Pine Box radio: next topic", "manager": "Pine Box radio: the manager upstairs", "callin": "Pine Box radio: a caller", "pinebox": "Pine Box: spoken command",
            "repair": "Pine Box: repair the station"}
_ASKED = re.compile(r"^\W*(?:(?:so|alright|all right|well|also|and|hey|ok|okay|um|uh|please|(?:can|could|would|will) you|i (?:need|want) you to)\b\W*)+(?=remind me\b)", re.I)
_CALL = r"^\W*(?:(?P<hey>hey|ok|okay)\b\W*|(?:um|uh|please)\b\W*)*"
_ORDERS = frozenset("add ask bring broadcast build change check clear close connect copy create cut delete download export find fix get "
                    "give go help install launch list load make mute open pause play prepare print put queue read rebuild record "
                    "refresh reload remove repair restart restore resume run save search send set show skip start stop switch sync "
                    "take tell turn unmute unpause update upload".split())
_STATEMENT = frozenset("a an and are as at but by can could did does for from had has have i if in is it it's its may might must "
                       "need needs of on or should so that the then there these this those to was we were when where which will "
                       "with would you".split())
MAX_NAMED_WORDS = 60
KEPT = ("ideas", "reminders")  # nothing is sent for these: the words are filed
_DJS = re.compile(r"\b(?:d\.?\s?j\.?|deejay)['\u2019]?s\b", re.I)  # "the DJ's", "D.J.s"
_SONG = re.compile(r"^\W*(?:(?:hey|please|guys|can you|could you|would you|go ahead and|i want you to)\b\W*)*"
                   r"(?P<verb>play|put on|throw on|spin|cue up|queue up|queue|request|cut to|let'?s hear)\s+(?:(?:me|us)\s+)?"
                   r"(?:the (?:song|track|tune)\s+)?(?P<song>.+?)(?:(?<!\bmr)(?<!\bdr)(?<!\bst)(?<!\bvs)(?<!\bft)[.!?](?=\s|$)|$)", re.I | re.S)
_CONTROL = re.compile(r"^\W*(?:please\W+)?(?:skip|pause|stop|resume|unpause|turn|mute|unmute|start|next|play (?:the next|something|another))\b", re.I)
_ANY_MUSIC = re.compile(r"(?:some |the |more )?(?:music|radio|station|songs?|tunes?)", re.I)


def song_in(text):
    """(title, right away) when these words ask for a song. The title is empty for just any music."""
    got = None if _CONTROL.match(text) else _SONG.match(text)
    if not got:
        return None
    song, later = got["song"].strip(" ,\"\u201c\u201d'"), got["verb"].lower().startswith(("queue", "cue"))
    while (cut := re.sub(r"[\s,]*\b(?:(?P<next>next)|right now|now|please|for (?:me|us)|on the (?:radio|station))$", "", song, flags=re.I)) != song:
        later, song = later or bool(re.search(r"next$", song, re.I)), cut
    return ("" if _ANY_MUSIC.fullmatch(song) else song), not later


def _seed(db, items):
    now = time.time()
    for item in items:
        row = {"by_name": 0, "station_check": None, "max_age": KEEP_TRYING, **item, "triggers": json.dumps(item["triggers"])}
        db.execute("INSERT OR IGNORE INTO voice_commands(" + ",".join(row) + ",created_at,updated_at) VALUES(" + "?," * len(row) + "?,?)",
                   [*row.values(), now, now])


def initialize(db):
    db.executescript(SCHEMA)
    if "reads" not in {r["name"] for r in db.execute("PRAGMA table_info(mcp_tools)")}:  # the system says that it only looks, or that it changes something
        db.execute("ALTER TABLE mcp_tools ADD COLUMN reads INTEGER")
    if not db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_launch_words'").fetchone():
        _seed(db, [s for s in STARTERS if s["id"] in ("djs", "reminder", "command")])
        for row in db.execute("SELECT id,triggers FROM voice_commands WHERE target='radio'").fetchall():  # these have a command of their own now
            had = json.loads(row["triggers"])
            left = [t for t in had if not re.search(r"\bdjs?$", t, re.I)]
            if left and left != had:
                db.execute("UPDATE voice_commands SET triggers=? WHERE id=?", (json.dumps(left), row["id"]))
        db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_launch_words','1')")
    if not db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_manager'").fetchone():
        _seed(db, [s for s in STARTERS if s["id"] in ("manager", "callin", "song")])
        for row in db.execute("SELECT id,triggers FROM voice_commands WHERE id='radio'").fetchall():
            db.execute("UPDATE voice_commands SET triggers=? WHERE id=?", (json.dumps(list(dict.fromkeys([*json.loads(row["triggers"]), *TOPICS]))), row["id"]))
        db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_manager','1')")
    if not db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_wait'").fetchone():
        # They used to be dropped after 5 minutes (12 hours for topics).
        db.execute("UPDATE voice_commands SET max_age=? WHERE max_age IN (300,43200)", (KEEP_TRYING,))
        db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_wait','1')")
    if not db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_radio_v2'").fetchone():
        extras = {
            "radio": ["add to topics", "add to the topic wheel", "add to radio topics"],
            "manager": ["managers office", "from the office"],
            "callin": ["callin", "call-in"],
        }
        for cid, more in extras.items():
            row = db.execute("SELECT triggers FROM voice_commands WHERE id=?", (cid,)).fetchone()
            if row:
                merged = list(dict.fromkeys([*json.loads(row["triggers"]), *more]))
                db.execute("UPDATE voice_commands SET triggers=? WHERE id=?", (json.dumps(merged), cid))
        db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_radio_v2','1')")
    if not db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_report'").fetchone():
        _seed(db, [REPORT])
        db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_report','1')")
    if db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_seeded'").fetchone():
        return
    _seed(db, STARTERS)
    db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_seeded','1')")


def view(row):
    item = dict(row)
    item["triggers"] = json.loads(item["triggers"])
    item["arguments"] = json.loads(item["arguments"]) if item["arguments"] is not None else None
    item["by_name"], item["enabled"] = bool(item["by_name"]), bool(item["enabled"])
    return item


def listing(db):
    return [view(r) for r in db.execute("SELECT v.*,(SELECT count(*) FROM command_runs r WHERE r.command_id=v.id) AS uses "
                                        "FROM voice_commands v ORDER BY v.created_at,v.rowid")]


def _after(text, trigger, by_name):
    """What follows the trigger at the start of the text, or None when it does not start that way."""
    words = re.findall(r"\w+", trigger)
    if not words:
        return None
    # A keyword such as 4926 is also written "49 26" or "4,926".
    parts = [r"[\s,.-]*".join(w) if w.isdecimal() else re.escape(w) for w in words]
    got = re.match(_CALL + r"[\s,-]*".join(parts) + r"(?![\w'\u2019])(?P<gap>\W*)", text, re.I)
    if not got:
        return None
    rest = text[got.end():].strip()
    if by_name:  # "Pine Box, play ..." is an order; "Pine Box needs ..." is talk about it
        first = (re.findall(r"[\w']+", rest.lower()) or [""])[0]
        called = got.group("hey") or re.search(r"[,.:!;\u2014-]", got.group("gap"))
        if len(rest.split()) > MAX_NAMED_WORDS or not (first in _ORDERS or (called and first and first not in _STATEMENT)):
            return None
    return rest


def match(items, text):
    """The enabled command with the longest matching trigger, and the words after it."""
    text = _ASKED.sub("", _DJS.sub("DJs", re.sub(r"\bmanager['\u2019]s\b", "managers", str(text or ""), flags=re.I)))
    spoken = next((i for i in items if i["id"] == "command" and i["enabled"]), None)
    if spoken:  # "Command, ..." goes to whichever command the rest starts, or else to Pine Box
        rest = next((r for t in spoken["triggers"] if (r := _after(text, t, False))), None)
        inner = rest and match([i for i in items if i["id"] != "command"], rest)
        if inner:
            return inner
    best = None
    for item in items:
        if not item["enabled"]:
            continue
        for trigger in item["triggers"]:
            rest = _after(text, trigger, item["by_name"])
            if rest is not None and (best is None or len(trigger) > best[2]):
                best = (item, rest, len(trigger))
    return best and best[:2]


def filed(db, text):
    """("ideas" or "reminders", what followed) for words that start that way, or None."""
    found = match([i for i in listing(db) if i["target"] in KEPT], text)
    return found and (found[0]["target"], found[1])


def own_words(db, text):
    """The words of an entry, without the opening that says where it goes."""
    from .reminders import words
    found = filed(db, text)
    return (words(found[1]) if found[0] == "reminders" else found[1]) or text if found else text


def fill(value, rest, everything):
    if isinstance(value, str):
        return re.sub(r"\{(rest|all)\}", lambda m: rest if m.group(1) == "rest" else everything, value)
    if isinstance(value, dict):
        return {k: fill(v, rest, everything) for k, v in value.items()}
    return [fill(v, rest, everything) for v in value] if isinstance(value, list) else value


_ONES = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


def number_in(text):
    """The first number said in these words, or None: "the last two minutes" is 2, "forty-five" is 45."""
    got = re.search(r"-?\d+(?:[.,]\d+)*", text)
    if got:
        digits = re.sub(r",(?=\d{3}(?!\d))", "", got[0]).replace(",", ".")
        try:
            return float(digits) if "." in digits else int(digits)
        except ValueError:
            return None
    total = None
    for word in re.findall(r"[a-z]+", text.lower()):
        if word in _TENS:
            total = (total or 0) + _TENS[word]
        elif word in _ONES:
            total = (total or 0) + _ONES[word]
        elif word == "hundred" and total:
            total *= 100
        elif total is not None and word != "and":
            break
    return total


def picture_kind(data):
    """What picture this is by its first bytes, or None. Nothing else is shown."""
    return ("image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/gif" if data[:4] == b"GIF8"
            else "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None)


_PICTURE_PATH = re.compile(r"(?<![\w:/.])/[^\s\"'<>|`]+\.(?:png|jpe?g|webp|gif)\b", re.I)


def pictures_of(result, words, here):
    """[(kind, bytes)] of what a command answered. Its own computer's files count too, where it only told their path."""
    found, most = [], 8_000_000
    for c in result.content:
        coded = getattr(c, "data", None) or getattr(getattr(c, "resource", None), "blob", None)
        if isinstance(coded, str) and len(coded) < most * 1.4:
            try:
                found.append(base64.b64decode(coded))
            except ValueError:
                pass
    if not found and here:
        for path in dict.fromkeys(_PICTURE_PATH.findall(words)):
            try:
                if Path(path).is_file() and Path(path).stat().st_size <= most:
                    found.append(Path(path).read_bytes())
            except OSError:
                pass
            if len(found) == 4:
                break
    return [(picture_kind(d), d) for d in found if picture_kind(d)][:4]


def shaped(arguments, schema):
    """Spoken values as the tool wants them: a number, yes or no, or one of its choices. Raises CommandError when they are not."""
    out, known = {}, schema.get("properties") or {}
    for name, value in arguments.items():
        what = known.get(name) or {}
        kinds = [k.get("type") for k in what.get("anyOf") or [what]]
        if isinstance(value, str):
            value = value.strip()
            said = value.rstrip(" .!?,")
            if not value and name not in (schema.get("required") or []):
                continue
            choices = [c for k in [what, *(what.get("anyOf") or [])] for c in k.get("enum") or []]
            if choices:
                plain = lambda x: re.sub(r"[\W_]", "", str(x)).lower()  # noqa: E731
                value = next((c for c in choices if plain(c) == plain(said)), None) or next((c for c in choices if re.search(r"(?<!\w)" + re.escape(str(c)) + r"(?!\w)", said, re.I)), None)
                if value is None:
                    raise CommandError(f"\u201c{said}\u201d is none of the choices for {name}: " + ", ".join(map(str, choices)))
            elif "string" not in kinds and ("integer" in kinds or "number" in kinds):
                value = number_in(said)
                if value is None:
                    raise CommandError(f"There is no number for {name} in \u201c{said}\u201d")
                value = int(value) if "integer" in kinds else value
            elif "string" not in kinds and "boolean" in kinds:
                value = not re.search(r"\b(?:no|not|off|false|don'?t|stop|disable)\b", said, re.I)
            elif "string" not in kinds and "array" in kinds:
                value = [v.strip() for v in re.split(r",\s*(?:and\s+)?|\s+and\s+", said) if v.strip()]
        out[name] = value
    missing = [n for n in schema.get("required") or [] if n not in out or out[n] == ""]
    if missing:
        raise CommandError("It also needs: " + ", ".join(missing))
    return out


def save(db, data, cid=None):
    now = time.time()
    triggers = [re.sub(r"\s+", " ", t).strip()[:120] for t in data["triggers"]]
    triggers = list(dict.fromkeys(t for t in triggers if len(re.sub(r"\W", "", t)) >= 3))
    name = data["name"].strip()
    if not triggers or not name:
        raise ValueError("A command needs a name and at least one starting phrase of three letters or more")
    arguments = data.get("arguments")
    row = {"name": name, "triggers": json.dumps(triggers), "target": data["target"], "template": data.get("template") or "{all}",
           "tool": data.get("tool") or None, "arguments": json.dumps(arguments) if arguments is not None else None,
           "by_name": int(data.get("by_name", False)), "max_age": data.get("max_age", KEEP_TRYING), "enabled": int(data.get("enabled", True)),
           "updated_at": now}
    if cid is None:
        cid = uuid.uuid4().hex[:12]
        db.execute("INSERT INTO voice_commands(id,created_at," + ",".join(row) + ") VALUES(?,?" + ",?" * len(row) + ")", [cid, now, *row.values()])
    elif not db.execute("UPDATE voice_commands SET " + ",".join(k + "=?" for k in row) + " WHERE id=?", [*row.values(), cid]).rowcount:
        raise KeyError(cid)
    return view(db.execute("SELECT *,0 AS uses FROM voice_commands WHERE id=?", (cid,)).fetchone())


class CommandError(Exception):
    """A message that is safe to show."""


class NotDelivered(CommandError):
    """It certainly did not arrive, so it is safe to send again."""


class Uncertain(CommandError):
    """It was sent, but no answer came back. Sending it again could do it twice."""


# "Export ..." can also be ordinary dictation. With Pine Box down it cannot be asked, so only these are held for it.
_FOR_STATION = re.compile(r"\b(?:pine|radio|station|broadcast|show|pip|last\s+(?:\S+\s+){0,3}(?:seconds?|minutes?|hours?))", re.I)


def _status(exc):
    """The HTTP status inside an error, also when it is wrapped in a group."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    return next((s for e in getattr(exc, "exceptions", ()) if (s := _status(e))), None)


class CommandCenter:
    def __init__(self, store, targets_file):
        self.recorded = None  # makes the MP3 of what was said, see onair.py
        self.store, self.targets_file = store, Path(targets_file)
        self._targets, self._stamp, self.tasks, self.down = {}, None, set(), {}
        self.pictures = OrderedDict()
        self.relay = relay.Relay(store, CommandError)  # programs on the computers of the house

    # --- where commands may go
    def targets(self):
        try:
            stamp = self.targets_file.stat().st_mtime_ns
        except OSError:
            return self.relay.targets()
        if stamp != self._stamp:
            try:
                self._targets = {str(t["id"]): t for t in json.loads(self.targets_file.read_text(encoding="utf-8"))["targets"]}
                self._stamp = stamp
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("targets_file_invalid")
        return {**self.relay.targets(), **self._targets}

    def describe(self):
        """Every place a command can go, without addresses or keys."""
        known = self.targets()
        out = [{"id": i, "name": n, "kind": "built-in", "ready": i in KEPT or "pinebox" in known} for i, n in BUILT_IN.items()]
        return out + [{"id": i, "name": t.get("name", i), "kind": "mcp", "ready": True, "tool": t.get("tool")}
                      for i, t in known.items() if t.get("kind") == "mcp"]

    def ready(self, target):
        return any(t["id"] == target and t["ready"] for t in self.describe())

    @staticmethod
    def _headers(target):
        if not target.get("token_file"):
            return {}
        try:
            return {"Authorization": "Bearer " + Path(target["token_file"]).expanduser().read_text().strip()}
        except OSError as exc:
            raise CommandError("The key for " + str(target.get("name", target["id"])) + " could not be read") from exc

    # --- deciding
    async def station_claims(self, text, parser):
        target = self.targets()["pinebox"]
        async with httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
            answer = await client.post(target["url"].rstrip("/") + "/api/llm-commands/try", json={"text": text[:600]}, headers=self._headers(target))
        answer.raise_for_status()
        return answer.json().get("builtin") == parser

    async def preview(self, text):
        """What these words would do. Nothing is sent."""
        text = " ".join(str(text or "").split())
        with self.store.connection() as db:
            found = match(listing(db), text)
        if not found:
            return None
        item, rest = found
        if not self.ready(item["target"]) or (not rest and item["target"] not in KEPT and "{rest}" in item["template"]):
            return None
        if item["arguments"] is not None and "{rest}" not in str(item["arguments"]) and "{all}" not in str(item["arguments"]) and len(rest.split()) > 4:
            return None  # it takes nothing more: this only happens to begin with its words
        if item["station_check"]:
            try:
                if not await self.station_claims(text, item["station_check"]):
                    return None
            except (httpx.HTTPError, ValueError, CommandError):
                if not _FOR_STATION.search(text):
                    return None
        sent = fill(item["template"], rest, text)
        if item["arguments"] is not None:
            sent = json.dumps(fill(item["arguments"], rest, text), ensure_ascii=False)
        if item["target"] == "djs" and song_in(sent) is None:
            if _CONTROL.match(sent):  # "skip this song" is for the station itself
                item = {**item, "target": "pinebox"}
            else:
                item, sent = {**item, "target": "radio"}, "Message from upstairs: " + sent
        return {"command": item, "sent": sent}

    async def consider(self, prompt_id, text, ended_at):
        """Claim words that are a command. The caller then keeps them out of text boxes.

        Returns the run, or None for ordinary dictation. Never raises: dictation comes first."""
        try:
            with self.store.connection() as db:
                old = db.execute("SELECT * FROM command_runs WHERE prompt_id=?", (prompt_id,)).fetchone()
            if old:
                return None if old["state"] == "late" else dict(old)
            now = time.time()
            found = await self.preview(text)
            if found is None:
                from .archive import follows
                with self.store.connection() as db:
                    after = follows(db, ended_at) if ended_at is not None else None
                    if not after:
                        return None
                    found = {"command": next((i for i in listing(db) if i["target"] == after and i["enabled"]), None), "sent": text}
                if found["command"] is None:
                    return None
            item = found["command"]
            idea = item["target"] in KEPT
            if item["target"] == "reminders":
                from . import reminders
                due = reminders.when(text, ended_at or now)
                kept = ("Reminder set for " + reminders.spoken(due) if due else "Kept under Reminders, with no time set") if found["sent"] else "Listening for the reminder"
            else:
                kept = "Added to the idea board" if found["sent"] else "Listening for the idea"
            late = not idea and (ended_at is None or now - ended_at > item["max_age"])
            run = {"id": uuid.uuid4().hex, "prompt_id": prompt_id, "command_id": item["id"], "command_name": item["name"],
                   "target": item["target"], "sent": found["sent"], "state": "done" if idea else "late" if late else "queued",
                   "reply": kept if idea
                   else "Not run: this reached Spark too long after it was said" if late else None,
                   "created_at": now, "updated_at": now}
            with self.store.connection() as db:
                db.execute("INSERT INTO command_runs(" + ",".join(run) + ") VALUES(" + ",".join("?" * len(run)) + ")", list(run.values()))
            return None if late else run
        except Exception:
            log.exception("command_check_failed")
            return None

    async def order(self, text, key):
        """Run a saved command without anything being said, such as from a button. At most once for each key."""
        found = await self.preview(text)
        if found is None or found["command"]["target"] in KEPT:
            raise CommandError("\u201c" + text + "\u201d is not a command that can run right now")
        item, now = found["command"], time.time()
        run = {"id": uuid.uuid4().hex, "prompt_id": key, "command_id": item["id"], "command_name": item["name"], "target": item["target"],
               "sent": found["sent"], "state": "queued", "reply": None, "created_at": now, "updated_at": now}
        with self.store.connection() as db:
            new = db.execute("INSERT OR IGNORE INTO command_runs(" + ",".join(run) + ") VALUES(" + ",".join("?" * len(run)) + ")", list(run.values())).rowcount
        if new:
            self.start(run)
        return run

    def get_run(self, run_id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM command_runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    async def _finish_or_start(self, run, *, wait=True, timeout=30.0):
        if not wait:
            self.start(run)
            return self.get_run(run["id"]) or run
        task = asyncio.create_task(self.perform(run))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except asyncio.TimeoutError:
            pass
        return self.get_run(run["id"]) or run

    async def run_now(self, text, *, recording_id=None, source="mcp", wait=True, timeout=30.0):
        """Explicitly run a saved voice command (e.g. from MCP or REST) without adding it to prompt history."""
        found = await self.preview(text)
        if found is None:
            raise CommandError("\u201c" + str(text) + "\u201d did not match any enabled voice command")
        item, now = found["command"], time.time()
        if item["target"] in KEPT:
            raise CommandError(f"Command \u201c{item['name']}\u201d files spoken notes locally and cannot be dispatched here")
        key = "mcp:" + uuid.uuid4().hex[:16]
        run = {"id": uuid.uuid4().hex, "prompt_id": key, "command_id": item["id"], "command_name": item["name"],
               "target": item["target"], "sent": found["sent"], "state": "queued", "reply": None,
               "created_at": now, "updated_at": now}
        with self.store.connection() as db:
            db.execute("INSERT INTO command_runs(" + ",".join(run) + ") VALUES(" + ",".join("?" * len(run)) + ")", list(run.values()))
        run_ctx = {**run, "source": source}
        if recording_id:
            rid_val = str(recording_id)
            run_ctx["audio_prompt_id"] = rid_val if rid_val.startswith("recording:") else "recording:" + rid_val
        result = await self._finish_or_start(run_ctx, wait=wait, timeout=timeout)
        return {**result, "icon": "radio" if result.get("target") in ON_AIR else "command"}

    async def send_radio(self, kind, text, *, recording_id=None, source="mcp", wait=True, timeout=30.0):
        """Explicitly send a typed radio command (topic, manager, song, callin) to Pine Box Radio."""
        kind = str(kind or "").strip().lower()
        if kind not in RADIO_KINDS:
            raise CommandError("Unknown radio command kind: " + kind)
        clean = " ".join(str(text or "").split()).strip()
        if not clean:
            raise CommandError("Say or provide text for the radio command")
        if not self.ready("pinebox"):
            raise CommandError("Pine Box is not set up as a command target")
        cmd_id, cmd_name, target = RADIO_KINDS[kind]
        sent = ("Play " + clean) if kind == "song" and not re.match(r"^play\b", clean, re.I) else clean
        now = time.time()
        key = "mcp:" + uuid.uuid4().hex[:16]
        run = {"id": uuid.uuid4().hex, "prompt_id": key, "command_id": cmd_id, "command_name": cmd_name,
               "target": target, "sent": sent, "state": "queued", "reply": None,
               "created_at": now, "updated_at": now}
        with self.store.connection() as db:
            db.execute("INSERT INTO command_runs(" + ",".join(run) + ") VALUES(" + ",".join("?" * len(run)) + ")", list(run.values()))
        run_ctx = {**run, "source": source}
        if recording_id:
            rid_val = str(recording_id)
            run_ctx["audio_prompt_id"] = rid_val if rid_val.startswith("recording:") else "recording:" + rid_val
        result = await self._finish_or_start(run_ctx, wait=wait, timeout=timeout)
        return {**result, "kind": kind, "icon": "radio"}

    def held(self, prompt_id):
        """The command these words were claimed by, for the PC's activity pill."""
        with self.store.connection() as db:
            row = db.execute("SELECT command_name AS name,target FROM command_runs WHERE prompt_id=? AND state!='late'", (prompt_id,)).fetchone()
        return dict(row) if row else None

    # --- doing
    def start(self, run):
        if run and run["state"] in ("queued", "waiting"):
            task = asyncio.create_task(self.perform(run))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    def _set(self, run, state, reply=None):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("UPDATE command_runs SET state=?,reply=?,updated_at=? WHERE id=? AND state IN ('queued','running','waiting')",
                                 (state, reply, time.time(), run["id"])).rowcount
            if changed and state not in ("running", "waiting"):
                self.store.event(db, "command.finished", {"run_id": run["id"], "prompt_id": run["prompt_id"], "state": state,
                                                          "command": run["command_name"], "target": run["target"],
                                                          **({"why": " ".join(str(reply).split())[:300]} if state == "failed" and reply else {})})
        return bool(changed)

    async def perform(self, run):
        """Send it, and keep trying for a day while the system it is for cannot be reached."""
        place = "pinebox" if run["target"] in ("pinebox", *ON_AIR) else run["target"]
        line, since, unsure, tries = self.down.setdefault(place, []), time.time(), run.get("unsure", False), 0
        if unsure:
            since = run["created_at"]
        try:
            while True:
                # In the order they were said, once the system is back.
                while line and run["id"] in line and line[0] != run["id"]:
                    await asyncio.sleep(1)
                if not self._set(run, "running"):
                    return
                try:
                    with self.store.connection() as db:
                        item = db.execute("SELECT * FROM voice_commands WHERE id=?", (run["command_id"],)).fetchone()
                    item = view({**dict(item), "uses": 0}) if item else None
                    if unsure and await self._topic_arrived(run["sent"], since):
                        reply = "On the radio: queued as the DJs' next topic"
                    else:
                        if item and item["station_check"]:
                            await self._ask_station(run["sent"], item["station_check"])
                        reply = await self.on_air(run, item) or await self.send(run["target"], run["sent"], item)
                    self._set(run, "done", str(reply or "Done")[:4000])
                    return
                except (NotDelivered, Uncertain) as exc:
                    if isinstance(exc, Uncertain):
                        if run["target"] != "radio":  # a topic can be looked up, anything else cannot
                            raise
                        unsure = True
                    if time.time() - run["created_at"] > KEEP_TRYING:
                        raise CommandError(str(exc) + ". It was tried for 24 hours") from exc
                    if run["id"] not in line:
                        line.append(run["id"])
                    if not tries:
                        log.warning("Command \"%s\" is waiting: %s", run["command_name"], exc)
                    self._set(run, "waiting", str(exc) + ". It is tried again until it works")
                    await asyncio.sleep(RETRY[min(tries, len(RETRY) - 1)])
                    tries += 1
        except CommandError as exc:
            self._set(run, "failed", str(exc)[:500])
        except asyncio.CancelledError:
            raise  # recover() goes on with it after the restart
        except Exception as exc:
            log.warning("command_failed target=%s error=%s", run["target"], type(exc).__name__)
            self._set(run, "failed", "No usable answer from " + run["target"] + " (" + type(exc).__name__ + ")")
        finally:
            if run["id"] in line:
                line.remove(run["id"])

    async def _ask_station(self, text, parser):
        try:
            claimed = await self.station_claims(text, parser)
        except httpx.HTTPStatusError as exc:
            self._ok(exc.response, "Pine Box")
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise NotDelivered("Pine Box is not answering") from exc
        if not claimed:
            raise CommandError("Pine Box did not recognise this as something to export")

    async def radio(self):
        """What the station plays right now, as an endless mp3. It ends when the listener goes."""
        target = self.targets().get("pinebox")
        if not target:
            raise CommandError("Pine Box is not set up")
        client = httpx.AsyncClient(timeout=httpx.Timeout(15, connect=4), trust_env=False)
        try:
            answer = await client.send(client.build_request("GET", target["url"].rstrip("/") + "/stream.mp3", headers={**self._headers(target), "User-Agent": "PineSpeak"}), stream=True)
            if answer.status_code != 200:
                await answer.aclose()
                raise CommandError("Pine Box radio is not on the air")
        except (httpx.HTTPError, CommandError) as exc:
            await client.aclose()
            raise CommandError(str(exc) if isinstance(exc, CommandError) else "Pine Box is not answering") from exc

        async def parts():
            try:
                async for part in answer.aiter_raw():
                    yield part
            except httpx.HTTPError:
                return
            finally:
                await answer.aclose()
                await client.aclose()
        return parts()

    async def _topic_arrived(self, text, since):
        """Whether an earlier try did reach the DJs, although its answer was lost."""
        target = self.targets().get("pinebox") or {}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), trust_env=False) as client:
                answer = await client.get(target["url"].rstrip("/") + "/api/dj/topics", headers={**self._headers(target), "User-Agent": "PineSpeak"})
            self._ok(answer, "Pine Box")
            rows = answer.json()["topics"]
        except CommandError:
            raise
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise Uncertain("Pine Box is not answering") from exc
        text = " ".join(text[:400].split())
        return any(r.get("added", 0) >= int(since) and " ".join(str(r.get("text", "")).split()) == text for r in rows)

    async def again(self, run_id):
        """Run one that failed or was not run, because the person asked for it."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("UPDATE command_runs SET state='queued',reply=NULL,created_at=?,updated_at=? WHERE id=? AND state IN ('failed','late') RETURNING *",
                             (time.time(), time.time(), run_id)).fetchone()
        if row is None:
            raise KeyError(run_id)
        self.start(dict(row))

    async def send(self, target_id, sent, item=None):
        targets = self.targets()
        if target_id == "djs":
            return await self._to_the_djs(sent)
        if target_id == "callin":
            return await self.send("radio", "A caller said this and then was cut off: " + sent)
        if target_id == "manager":
            return await self._the_manager(sent)
        if target_id in ("pinebox", "radio", "repair"):
            target = targets.get("pinebox")
            if not target:
                raise CommandError("Pine Box is not set up as a command target")
            base, headers = target["url"].rstrip("/"), {**self._headers(target), "User-Agent": "PineSpeak"}
            async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5), trust_env=False) as client:
                if target_id == "radio":
                    answer = await self._post(client, "Pine Box", base + "/api/dj/topics", headers=headers, json={"text": sent[:400], "kind": "topic", "next": True})
                    self._ok(answer, "Pine Box")
                    return "On the radio: queued as the DJs' next topic" + (" (first 400 characters)" if len(sent) > 400 else "")
                try:
                    answer = await self._post(client, "Pine Box", base + "/v1/chat/completions", headers=headers,
                                               json={"stream": False, "messages": [{"role": "user", "content": sent}]})
                except NotDelivered:
                    if target_id != "repair" or not target.get("lifeboat_url"):
                        raise
                    # The station's own program is down: its lifeboat restarts it.
                    key = headers["Authorization"].removeprefix("Bearer ")
                    answer = await self._post(client, "The Pine Box lifeboat", target["lifeboat_url"].rstrip("/") + "/restart/spark-agent", headers={"X-Lifeboat-Key": key})
                    self._ok(answer, "The Pine Box lifeboat")
                    return "Pine Box was down; its lifeboat is restarting it"
                self._ok(answer, "Pine Box")
                return answer.json()["choices"][0]["message"]["content"]
        target = targets.get(target_id)
        if not target or target.get("kind") != "mcp":
            raise CommandError(target_id + " is not set up as a command target")
        tool = (item or {}).get("tool") or target.get("tool")
        if not tool:
            raise CommandError("Choose which tool this command uses")
        arguments = shaped(json.loads(sent), self.schema(target_id, tool)) if (item or {}).get("arguments") is not None else fill(target.get("arguments") or {"text": "{all}"}, sent, sent)
        name, sent_it, result = target.get("name", target_id), False, None
        try:
            async with self.mcp(target) as session:
                sent_it = True
                result = await session.call_tool(tool, arguments)
        except CommandError:
            raise
        except Exception as exc:
            if result is None:  # otherwise only the goodbye failed
                refused = _status(exc)
                if refused in (400, 401, 403, 404) and not sent_it:
                    raise CommandError(f"{name} refused it (HTTP {refused})") from exc
                raise (Uncertain(f"{name} stopped answering. It may have worked; run it again if not") if sent_it
                       else NotDelivered(f"{name} is not answering")) from exc
        words = "\n".join(c.text for c in result.content if getattr(c, "text", None))
        key = self._headers(target).get("Authorization", "").removeprefix("Bearer ")
        if key:  # some tools answer with addresses that hold it
            words = words.replace(key, "\u2022\u2022\u2022")
        if (item or {}).get("pictures"):
            own = bool(target.get("command")) or re.match(r"https?://(?:127\.0\.0\.1|localhost|\[::1\])[:/]", target.get("url") or "") is not None
            item["pictures"](await asyncio.to_thread(pictures_of, result, words, own and not target.get("relay")))
        if result.isError:
            raise CommandError(words or "The tool reported an error")
        try:
            data = json.loads(words)
            if isinstance(data, dict):
                if data.get("errors") and not data.get("answer"):
                    raise CommandError("; ".join(map(str, data["errors"])))
                words = str(data.get("answer") or words)
        except ValueError:
            pass
        return words

    async def _to_the_djs(self, sent):
        """Put the station on air, play the song that was asked for, and page the DJs about it from upstairs."""
        target = self.targets().get("pinebox")
        if not target:
            raise CommandError("Pine Box is not set up as a command target")
        base, headers = target["url"].rstrip("/"), {**self._headers(target), "User-Agent": "PineSpeak"}
        song, at_once = song_in(sent)
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5), trust_env=False, headers=headers) as client:
            async def ask(way, path, **what):
                """A step that may be done twice without harm."""
                try:
                    answer = await client.request(way, base + path, **what)
                except httpx.HTTPError as exc:
                    raise NotDelivered("Pine Box is not answering") from exc
                self._ok(answer, "Pine Box")
                return answer.json()
            track = None
            if song:
                asked = set(re.findall(r"\w{2,}", song.lower()))
                asked = asked - {"the", "and", "by", "of", "to", "in", "on", "me", "my", "it", "is", "that", "one", "song"} or asked
                bare = re.sub(r"\s+by\s+.*$", "", song, flags=re.I)
                near = sorted((w for w in asked if len(w) > 3), key=len, reverse=True)[:3]
                best = 0
                for q in dict.fromkeys([song, bare, *near]):  # the nearest track, when nothing is called just that
                    for h in (await ask("GET", "/api/music/search", params={"q": q, "limit": 5})).get("results") or []:
                        score = len(asked & set(re.findall(r"\w{2,}", (str(h.get("title")) + " " + str(h.get("artist"))).lower())))
                        if score > best:
                            track, best = h, score
                    if track:
                        break
                if track is None:
                    raise CommandError("Pine Box has no song like \u201c" + song + "\u201d")
            if (await ask("GET", "/api/radio/pause")).get("paused"):
                await ask("POST", "/api/radio/pause", json={"paused": False})
            now = await ask("GET", "/api/radio/music")
            if not now.get("fm") or now.get("music_muted"):
                await ask("POST", "/api/radio/music", json={"on": True})
            if track is None:
                return "The music is on"
            name = str(track["title"]) + (" by " + str(track["artist"]) if track.get("artist") else "")
            answer = await self._post(client, "Pine Box", base + "/api/dj/request", json={"q": song, "id": track["id"], "now": at_once})
            self._ok(answer, "Pine Box")
            said = "Playing " + name if at_once else name + " is next"
            told = await self._from_upstairs(client, base, "Message from upstairs. " + sent.rstrip(" .!?") + ". That is " + name
                                             + (", and it is on now." if at_once else ", and it is up next.") + " Tell everyone what you make of it.")
            return said + (". The DJs have the message from upstairs" if told else ". The message from upstairs could not be sent")

    async def on_air(self, run, item):
        """Hand it to the station's own route for voice commands, with the recording. None when the station has no such route yet."""
        kind, target = VOICE.get(run["target"]), self.targets().get("pinebox")
        if not kind or not target:
            return None
        url = target["url"].rstrip("/") + "/api/radio/voice-command"
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5), trust_env=False, headers={**self._headers(target), "User-Agent": "PineSpeak"}) as client:
            try:
                can = await client.get(url)
                if can.status_code != 200 or kind not in can.json()["kinds"]:
                    return None
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                return None  # the older routes tell what is wrong
            audio = None
            audio_prompt = run.get("audio_prompt_id") or run["prompt_id"]
            if kind in ("manager", "callin") and self.recorded and str(audio_prompt).startswith("recording:"):
                try:
                    audio = await self.recorded(audio_prompt, (item or {}).get("triggers") or [])
                except Exception as exc:
                    log.warning("The recording for the radio could not be made: %s", type(exc).__name__)
            with self.store.connection() as db:
                row = db.execute("SELECT source,spoken_at FROM prompts WHERE id=?", (run["prompt_id"],)).fetchone()
            text = re.sub(r"^Play (?=.)", "", run["sent"]) if kind == "song" else run["sent"]
            src = run.get("source") or ("nabu" if row and row["source"] == "nabu" else "pendant")
            answer = await self._post(client, "Pine Box", url, files={
                **{k: (None, str(v)) for k, v in {"id": run["id"], "kind": kind, "text": text, "said_at": row["spoken_at"] if row else run["created_at"],
                                                  "source": src}.items()},
                **({"audio": ("message.mp3", audio, "audio/mpeg")} if audio else {})})
            if answer.status_code in (400, 404, 409, 422):
                try:
                    raise CommandError(str(answer.json()["detail"])[:300])
                except (ValueError, KeyError, TypeError):
                    pass
            self._ok(answer, "Pine Box")
            try:
                return "On the radio: " + str(answer.json()["reply"])[:400]
            except (ValueError, KeyError, TypeError):
                return "On the radio"

    async def _the_manager(self, sent):
        """Say it over the station's intercom as the manager upstairs. The DJs answer it on air, and the station keeps it with the manager's other pages."""
        target = self.targets().get("pinebox")
        if not target:
            raise CommandError("Pine Box is not set up as a command target")
        base = target["url"].rstrip("/")
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5), trust_env=False, headers={**self._headers(target), "User-Agent": "PineSpeak"}) as client:
            try:
                paused = await client.get(base + "/api/radio/pause")
                self._ok(paused, "Pine Box")
                if paused.json().get("paused"):
                    self._ok(await client.post(base + "/api/radio/pause", json={"paused": False}), "Pine Box")
            except httpx.HTTPError as exc:
                raise NotDelivered("Pine Box is not answering") from exc
            told = await self._from_upstairs(client, base, sent[:1].upper() + sent[1:], "what the manager just told them")
        if not told:
            raise CommandError("The radio did not take the manager's message")
        return "On the radio: the manager's message is read out and the DJs answer it" if told == "page" else "On the radio: the intercom is not working, so this is the DJs' next topic"

    async def _from_upstairs(self, client, base, words, about="the song they were just told to play"):
        """Page the booth over the intercom with these words; the DJs answer on air. Otherwise it is their next topic.
        The station writes a page of its own first, which then gets these words."""
        page = None
        try:
            made = await client.post(base + "/api/dj/upstairs", json={})
            made.raise_for_status()
            page = made.json()["id"]
            (await client.post(base + "/api/dj/upstairs", json={"id": page, "text": words, "gripe": about})).raise_for_status()
            (await client.post(base + "/api/dj/upstairs/" + page + "/recut", json={"text": words, "air": True})).raise_for_status()
            return "page"
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("upstairs_page_failed")
        try:
            if page:
                await client.delete(base + "/api/dj/upstairs/" + page)
            return (await client.post(base + "/api/dj/topics", json={"text": words[:400], "kind": "topic", "next": True})).is_success and "topic"
        except httpx.HTTPError:
            return False

    @staticmethod
    async def _post(client, name, url, **what):
        try:
            return await client.post(url, **what)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise NotDelivered(name + " is not answering") from exc
        except httpx.HTTPError as exc:
            raise Uncertain(name + " stopped answering. It may have worked; run it again if not") from exc

    @staticmethod
    def _ok(answer, name):
        if answer.status_code in (408, 425, 429, 503):  # busy or still starting: nothing was done
            raise NotDelivered(f"{name} is not ready yet")
        if answer.is_error:
            raise CommandError(f"{name} refused it (HTTP {answer.status_code})")

    def mcp(self, target):
        if target.get("relay"):
            return self.relay.session(target)
        from contextlib import asynccontextmanager
        from datetime import timedelta
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        @asynccontextmanager
        async def session():
            wait = float(target.get("timeout", 600))
            if target.get("command"):  # a server that is started for the call
                from mcp import StdioServerParameters
                from mcp.client.stdio import stdio_client
                start = StdioServerParameters(command=target["command"][0], args=target["command"][1:])
                with open(os.devnull, "w") as quiet:
                    async with stdio_client(start, errlog=quiet) as (read, write), ClientSession(read, write, read_timeout_seconds=timedelta(seconds=wait)) as client:
                        await client.initialize()
                        yield client
                return
            async with streamablehttp_client(target["url"], headers=self._headers(target), timeout=15, sse_read_timeout=wait) as (read, write, _):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=wait)) as client:
                    await client.initialize()
                    yield client
        return session()

    async def tools(self, target_id):
        target = self.targets().get(target_id)
        if not target or target.get("kind") != "mcp":
            raise KeyError(target_id)
        async with self.mcp({**target, "timeout": 20}) as session:
            return [{"name": t.name, "description": (t.description or "")[:300], "arguments": list((t.inputSchema.get("properties") or {}))}
                    for t in (await session.list_tools()).tools]

    # --- the directory: every command of every connected system, kept for when one of them is down
    def schema(self, target_id, tool):
        with self.store.connection() as db:
            row = db.execute("SELECT schema FROM mcp_tools WHERE target=? AND name=?", (target_id, tool)).fetchone()
        return json.loads(row["schema"]) if row else {}

    async def refresh(self):
        """Ask every system for its commands. One that does not answer keeps those it had."""
        await asyncio.gather(*(self._ask(t) for t in self.targets().values() if t.get("kind") == "mcp"))

    def offered(self, pc, pc_name, boot, idle, programs):
        """What a computer says it has. Commands of a program that is new here are asked for at once."""
        fresh = self.relay.offers(pc, pc_name, boot, idle, programs)
        for target in [t for i, t in self.targets().items() if i in fresh and t.get("relay")]:
            task = asyncio.create_task(self._ask(target))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _ask(self, target):
        now, error, tools = time.time(), None, None
        try:
            async with asyncio.timeout(25):
                async with self.mcp({**target, "timeout": 20}) as session:
                    tools = (await session.list_tools()).tools
        except CommandError as exc:
            error = str(exc)
        except Exception as exc:
            if tools is None:
                log.warning("mcp_list_failed target=%s error=%s", target["id"], type(exc).__name__)
                error = f"It refused the key (HTTP {_status(exc)})" if _status(exc) in (401, 403) else "It does not answer"
        with self.store.connection() as db:
            if tools is not None:
                db.execute("DELETE FROM mcp_tools WHERE target=?", (target["id"],))
                db.executemany("INSERT OR REPLACE INTO mcp_tools(target,name,title,description,schema,place,reads) VALUES(?,?,?,?,?,?,?)", [
                    (target["id"], t.name, t.title or "", t.description or "", json.dumps(t.inputSchema or {}), n, getattr(t.annotations, "readOnlyHint", None)) for n, t in enumerate(tools)])
            db.execute("INSERT INTO mcp_targets VALUES(?,?,?,?) ON CONFLICT(target) DO UPDATE SET seen_at=coalesce(excluded.seen_at,seen_at),asked_at=excluded.asked_at,error=excluded.error",
                       (target["id"], now if tools is not None else None, now, error))

    def directory(self):
        def field(name, what, needed):
            parts = [what, *(what.get("anyOf") or [])]
            return {"name": name, "type": next((p["type"] for p in parts if isinstance(p.get("type"), str) and p["type"] != "null"), "string"),
                    "choices": next((p["enum"] for p in parts if p.get("enum")), None), "about": what.get("description") or "", "needed": name in needed, "default": what.get("default")}
        with self.store.connection() as db:
            seen = {r["target"]: dict(r) for r in db.execute("SELECT * FROM mcp_targets")}
            rows = db.execute("SELECT * FROM mcp_tools ORDER BY target,place").fetchall()
            mine = [c for c in listing(db) if c["tool"]]
        known, tools = {i: t for i, t in self.targets().items() if t.get("kind") == "mcp"}, []
        for r in rows:
            if r["target"] in known:
                schema = json.loads(r["schema"])
                tools.append({"target": r["target"], "name": r["name"], "title": r["title"], "about": r["description"], "reads": None if r["reads"] is None else bool(r["reads"]),
                              "fields": [field(n, w if isinstance(w, dict) else {}, schema.get("required") or []) for n, w in (schema.get("properties") or {}).items()]})
        return {"targets": [{"id": i, "name": t.get("name", i), "seen_at": seen.get(i, {}).get("seen_at"), "asked_at": seen.get(i, {}).get("asked_at"),
                             "error": self.relay.missing(i) if t.get("relay") else seen.get(i, {}).get("error")} for i, t in known.items()], "tools": tools, "commands": mine}

    def run_tool(self, target_id, tool, arguments):
        """Run one command of the directory now. Returns the run; its answer comes later."""
        target = self.targets().get(target_id)
        if not target or target.get("kind") != "mcp":
            raise KeyError(target_id)
        shaped(arguments, self.schema(target_id, tool))
        now, key = time.time(), uuid.uuid4().hex
        run = {"id": key, "prompt_id": "tool:" + key, "command_id": "", "command_name": f"{target.get('name', target_id)}: {tool}", "target": target_id,
               "sent": json.dumps(arguments, ensure_ascii=False), "state": "running", "reply": None, "created_at": now, "updated_at": now}
        with self.store.connection() as db:
            db.execute("INSERT INTO command_runs(" + ",".join(run) + ") VALUES(" + ",".join("?" * len(run)) + ")", list(run.values()))

        async def go():
            try:
                self._set(run, "done", str(await self.send(target_id, run["sent"], {"tool": tool, "arguments": arguments, "pictures": lambda found: self._show(key, found)}) or "Done")[:40000])
            except CommandError as exc:
                self._set(run, "failed", str(exc)[:500])
            except Exception as exc:
                self._set(run, "failed", "No usable answer (" + type(exc).__name__ + ")")
        task = asyncio.create_task(go())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return run

    def _show(self, key, found):
        """Pictures an answer brought. They are looked at, not kept: only those of the last commands are here."""
        if found:
            self.pictures[key] = found
        while len(self.pictures) > 12:
            self.pictures.popitem(last=False)

    def one_run(self, key):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM command_runs WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError(key)
        return {**dict(row), "pictures": [kind for kind, _ in self.pictures.get(key, ())]}

    def runs(self, limit=100):
        with self.store.connection() as db:
            return [dict(r) for r in db.execute("SELECT r.id,r.prompt_id,r.command_id,r.command_name,r.target,r.sent,r.state,substr(r.reply,1,4000) AS reply,r.created_at,r.updated_at,p.text AS said FROM command_runs r LEFT JOIN prompts p ON p.id=r.prompt_id "
                                                "ORDER BY r.created_at DESC LIMIT ?", (limit,))]

    def recover(self):
        """After a restart: the runs to go on with. One that was already sent is not repeated, unless it can be looked up."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE command_runs SET state='failed',reply='PineSpeak restarted before an answer came back. It may have worked; run it again if not',updated_at=? "
                       "WHERE state='running' AND target!='radio'", (time.time(),))
            rows = [dict(r) for r in db.execute("SELECT * FROM command_runs WHERE state IN ('queued','waiting','running') ORDER BY created_at,rowid")]
            db.execute("UPDATE command_runs SET state='waiting' WHERE state='running'")
        return [{**r, "state": "waiting", "unsure": r["target"] == "radio" and r["state"] != "queued"} for r in rows]

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
