"""Voice commands: how a request starts decides what Spark does with it.

Commands live in the database and are edited in the notebook. A command only reaches a target
named in runtime/targets.json (server-owned: address, key file, MCP tool), and only words said
recently are acted on. Each thing said runs at most once.
"""
import asyncio
import json
import logging
import re
import time
import uuid
from pathlib import Path

import httpx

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
"""
HOURS = 3600
KEEP_TRYING = 24 * HOURS  # both for words that reach Spark late and for systems that are down
RETRY = (2, 3, 5, 10, 15, 30)
# {all} is everything said, {rest} is what followed the trigger.
STARTERS = (
    dict(id="idea-board", name="Add to idea board", target="ideas", template="{rest}", max_age=0,
         triggers=["add to idea board", "add to the idea board", "add to my idea board", "add this to the idea board", "new idea"]),
    dict(id="radio", name="Give the DJs a topic", target="radio", template="{rest}",
         triggers=["to the radio", "to the radio station", "to the DJs", "tell the DJs", "tell the radio"]),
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
BUILT_IN = {"ideas": "Idea board", "radio": "Pine Box radio: next topic", "pinebox": "Pine Box: spoken command",
            "repair": "Pine Box: repair the station"}
_CALL = r"^\W*(?:(?P<hey>hey|ok|okay)\b\W*|(?:um|uh|please)\b\W*)*"
_ORDERS = frozenset("add ask bring broadcast build change check clear close connect copy create cut delete download export find fix get "
                    "give go help install launch list load make mute open pause play prepare print put queue read rebuild record "
                    "refresh reload remove repair restart restore resume run save search send set show skip start stop switch sync "
                    "take tell turn unmute unpause update upload".split())
_STATEMENT = frozenset("a an and are as at but by can could did does for from had has have i if in is it it's its may might must "
                       "need needs of on or should so that the then there these this those to was we were when where which will "
                       "with would you".split())
MAX_NAMED_WORDS = 60


def initialize(db):
    db.executescript(SCHEMA)
    if not db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_wait'").fetchone():
        # They used to be dropped after 5 minutes (12 hours for topics).
        db.execute("UPDATE voice_commands SET max_age=? WHERE max_age IN (300,43200)", (KEEP_TRYING,))
        db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_wait','1')")
    if db.execute("SELECT 1 FROM library_metadata WHERE key='voice_commands_seeded'").fetchone():
        return
    now = time.time()
    for item in STARTERS:
        row = {"by_name": 0, "station_check": None, "max_age": KEEP_TRYING, **item, "triggers": json.dumps(item["triggers"])}
        db.execute("INSERT OR IGNORE INTO voice_commands(" + ",".join(row) + ",created_at,updated_at) VALUES(" + "?," * len(row) + "?,?)",
                   [*row.values(), now, now])
    db.execute("INSERT INTO library_metadata(key,value) VALUES('voice_commands_seeded','1')")


def view(row):
    item = dict(row)
    item["triggers"] = json.loads(item["triggers"])
    item["arguments"] = json.loads(item["arguments"]) if item["arguments"] else None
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
    got = re.match(_CALL + r"[\s,-]*".join(map(re.escape, words)) + r"(?![\w'\u2019])(?P<gap>\W*)", text, re.I)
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
    best = None
    for item in items:
        if not item["enabled"]:
            continue
        for trigger in item["triggers"]:
            rest = _after(str(text or ""), trigger, item["by_name"])
            if rest is not None and (best is None or len(trigger) > best[2]):
                best = (item, rest, len(trigger))
    return best and best[:2]


def idea_lead(db, text):
    found = match([i for i in listing(db) if i["target"] == "ideas"], text)
    return found and found[1]


def fill(value, rest, everything):
    if isinstance(value, str):
        return re.sub(r"\{(rest|all)\}", lambda m: rest if m.group(1) == "rest" else everything, value)
    if isinstance(value, dict):
        return {k: fill(v, rest, everything) for k, v in value.items()}
    return [fill(v, rest, everything) for v in value] if isinstance(value, list) else value


def save(db, data, cid=None):
    now = time.time()
    triggers = [re.sub(r"\s+", " ", t).strip()[:120] for t in data["triggers"]]
    triggers = list(dict.fromkeys(t for t in triggers if len(re.sub(r"\W", "", t)) >= 3))
    name = data["name"].strip()
    if not triggers or not name:
        raise ValueError("A command needs a name and at least one starting phrase of three letters or more")
    arguments = data.get("arguments")
    row = {"name": name, "triggers": json.dumps(triggers), "target": data["target"], "template": data.get("template") or "{all}",
           "tool": data.get("tool") or None, "arguments": json.dumps(arguments) if arguments else None,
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
        self.store, self.targets_file = store, Path(targets_file)
        self._targets, self._stamp, self.tasks, self.down = {}, None, set(), {}

    # --- where commands may go
    def targets(self):
        try:
            stamp = self.targets_file.stat().st_mtime_ns
        except OSError:
            return {}
        if stamp != self._stamp:
            try:
                self._targets = {str(t["id"]): t for t in json.loads(self.targets_file.read_text(encoding="utf-8"))["targets"]}
                self._stamp = stamp
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("targets_file_invalid")
        return self._targets

    def describe(self):
        """Every place a command can go, without addresses or keys."""
        known = self.targets()
        out = [{"id": i, "name": n, "kind": "built-in", "ready": i == "ideas" or "pinebox" in known} for i, n in BUILT_IN.items()]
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
        if not self.ready(item["target"]) or (not rest and item["target"] != "ideas" and "{rest}" in item["template"]):
            return None
        if item["station_check"]:
            try:
                if not await self.station_claims(text, item["station_check"]):
                    return None
            except (httpx.HTTPError, ValueError, CommandError):
                if not _FOR_STATION.search(text):
                    return None
        sent = fill(item["template"], rest, text)
        if item["arguments"]:
            sent = json.dumps(fill(item["arguments"], rest, text), ensure_ascii=False)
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
                from .archive import follows_idea
                with self.store.connection() as db:
                    if ended_at is None or not follows_idea(db, ended_at):
                        return None
                    found = {"command": next((i for i in listing(db) if i["target"] == "ideas" and i["enabled"]), None), "sent": text}
                if found["command"] is None:
                    return None
            item = found["command"]
            idea = item["target"] == "ideas"
            late = not idea and (ended_at is None or now - ended_at > item["max_age"])
            run = {"id": uuid.uuid4().hex, "prompt_id": prompt_id, "command_id": item["id"], "command_name": item["name"],
                   "target": item["target"], "sent": found["sent"], "state": "done" if idea else "late" if late else "queued",
                   "reply": "Added to the idea board" if idea and found["sent"] else "Listening for the idea" if idea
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
        if found is None or found["command"]["target"] == "ideas":
            raise CommandError("\u201c" + text + "\u201d is not a command that can run right now")
        item, now = found["command"], time.time()
        run = {"id": uuid.uuid4().hex, "prompt_id": key, "command_id": item["id"], "command_name": item["name"], "target": item["target"],
               "sent": found["sent"], "state": "queued", "reply": None, "created_at": now, "updated_at": now}
        with self.store.connection() as db:
            new = db.execute("INSERT OR IGNORE INTO command_runs(" + ",".join(run) + ") VALUES(" + ",".join("?" * len(run)) + ")", list(run.values())).rowcount
        if new:
            self.start(run)
        return run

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
                                                          "command": run["command_name"], "target": run["target"]})
        return bool(changed)

    async def perform(self, run):
        """Send it, and keep trying for a day while the system it is for cannot be reached."""
        place = "pinebox" if run["target"] in ("pinebox", "radio", "repair") else run["target"]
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
                        reply = "Queued as the DJs' next topic"
                    else:
                        if item and item["station_check"]:
                            await self._ask_station(run["sent"], item["station_check"])
                        reply = await self.send(run["target"], run["sent"], item)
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
        if target_id in ("pinebox", "radio", "repair"):
            target = targets.get("pinebox")
            if not target:
                raise CommandError("Pine Box is not set up as a command target")
            base, headers = target["url"].rstrip("/"), {**self._headers(target), "User-Agent": "PineSpeak"}
            async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5), trust_env=False) as client:
                if target_id == "radio":
                    answer = await self._post(client, "Pine Box", base + "/api/dj/topics", headers=headers, json={"text": sent[:400], "kind": "topic", "next": True})
                    self._ok(answer, "Pine Box")
                    return "Queued as the DJs' next topic" + (" (first 400 characters)" if len(sent) > 400 else "")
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
        arguments = json.loads(sent) if (item or {}).get("arguments") else fill(target.get("arguments") or {"text": "{all}"}, sent, sent)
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
        from contextlib import asynccontextmanager
        from datetime import timedelta
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        @asynccontextmanager
        async def session():
            wait = float(target.get("timeout", 600))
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

    def runs(self, limit=100):
        with self.store.connection() as db:
            return [dict(r) for r in db.execute("SELECT r.*,p.text AS said FROM command_runs r LEFT JOIN prompts p ON p.id=r.prompt_id "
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
