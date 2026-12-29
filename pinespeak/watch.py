"""Watch mode: the pendant streams what it hears, and nothing is kept until one of the watched words is said.

Speech without a watched word stays in memory only and is dropped as soon as it was checked: it is never
saved, logged or shown. From a watched word on, the words and their audio are kept until a pause.
"""
import asyncio
import json
import logging
import re
import time
import unicodedata
import uuid
import wave
from collections import Counter
from pathlib import Path

from . import archive, commands
from .live_link import LiveError
from .pendant_screen import NotNow

log = logging.getLogger("pinespeak.devices")
DEFAULTS = {"ideas": True, "products": True, "commands": True, "words": [], "pause": 4}
_KEY = "watch_mode"
TICKER = 190  # characters the pendant takes


def find(text, chosen, items):
    """Where the first watched word starts, and every one said: (position, [(kind, name)]), or None."""
    hits = []
    if chosen["ideas"]:
        # Same length, so that positions still fit: "no idea" is not an idea.
        plain = archive._NOT_IDEA.sub(lambda m: " " * len(m[0]), text)
        hits += [(m.start(), "idea", "idea") for m in archive._IDEA.finditer(plain)]
    if chosen["products"]:
        hits += [(m.start(), "product", p["name"]) for p in archive.projects() if p["match"] for m in p["match"].finditer(text)]
    for word in chosen["words"]:
        hits += [(m.start(), "word", word) for m in archive._matcher(archive.words(word)).finditer(text)]
    if chosen["commands"]:
        # Only at the start of a sentence, where a command to the pendant would be.
        for m in re.finditer(r"(?:^|(?<=[.!?])\s+)(?=\S)", text):
            got = commands.match(items, text[m.end():])
            if got:
                hits.append((m.end(), "command", got[0]["name"]))
    if not hits:
        return None
    said = list(dict.fromkeys((k, n) for _, k, n in sorted(hits)))
    # "Pine Box, play ..." is one thing said, not a product and a command.
    return min(h[0] for h in hits), [h for h in said if h[0] != "command"] or said


def length(seconds):
    minutes = int(seconds // 60)
    return f"{int(seconds)}s" if minutes < 1 else f"{minutes}m" if minutes < 60 else f"{minutes // 60}h {minutes % 60}m"


def ticker(result):
    """The line that scrolls over the pendant. {c} and the like are its pictures."""
    clips = result["clips"]
    out = f"{{e}} Watch over  {{c}} {length(result['seconds'])}  {{m}} {clips} clip{'' if clips == 1 else 's'}"
    left = len(result["found"])
    for item in result["found"]:
        name = unicodedata.normalize("NFKD", item["name"]).encode("ascii", "ignore").decode()
        name = re.sub(r"[^ -z]", "", name)[:24].strip() or "word"
        part = f"  {'{i}' if item['kind'] == 'idea' else '{k}'} {name} {item['count']}"
        if len(out) + len(part) > TICKER - 10:
            return out + f"  +{left} more"
        out, left = out + part, left - 1
    return out


class WatchMode:
    MAX_CLIP, WAIT_FOR_WORDS, TELL_FOR = 180, 12, 600

    def __init__(self, store, live, worker, screen, folder):
        self.store, self.live, self.worker, self.screen, self.folder = store, live, worker, screen, Path(folder)
        self.lock, self.session, self.clip, self.telling, self.tasks = asyncio.Lock(), None, None, None, set()
        self.since, self.clips, self.found, self.problem = 0, 0, Counter(), None

    # --- settings
    def _state(self, **change):
        with self.store.connection() as db:
            if change:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM library_metadata WHERE key=?", (_KEY,)).fetchone()
            state = {**DEFAULTS, "last": None, **(json.loads(row["value"]) if row else {}), **change}
            if change:
                db.execute("INSERT INTO library_metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_KEY, json.dumps(state)))
        return state

    def save(self, chosen):
        words = list(dict.fromkeys(" ".join(w.split()) for w in chosen["words"]))
        words = [w for w in words if len(re.sub(r"\W", "", w)) >= 3]
        if not (words or chosen["ideas"] or chosen["products"] or chosen["commands"]):
            raise ValueError("Choose at least one thing to listen for")
        self._state(**{**chosen, "words": words})
        return self.view()

    def _found(self):
        return [{"kind": k, "name": n, "count": c} for (k, n), c in self.found.most_common()]

    def view(self):
        on = self.active
        return {**self._state(), "active": on, "problem": self.problem,
                "now": {"seconds": time.time() - self.since, "clips": self.clips, "found": self._found()} if on else None}

    # --- on and off
    @property
    def active(self):
        return bool(self.session and not self.session["closed"])

    def toggle(self):
        """From the pendant. Never raises."""
        task = asyncio.get_running_loop().create_task(self._toggle())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _toggle(self):
        try:
            await (self.stop() if self.active else self.start())
        except LiveError as exc:
            log.warning("Watch mode: %s", exc)
        except Exception:
            log.exception("Watch mode failed")

    async def start(self):
        async with self.lock:
            if self.active:
                return
            if self.telling:
                self.telling.cancel()
            self.problem = None
            for attempt in range(6):
                try:
                    view = await self.live.start("watch", "watch", .8, preempt_button=True, listener=self)
                    break
                except LiveError as exc:
                    # The button press itself often sets off a short status check.
                    if attempt == 5 or self.live.active:
                        self.problem = str(exc)
                        raise
                    await asyncio.sleep(1.5)
            self.session = self.live.sessions[view["id"]]
            self.since, self.clips, self.found, self.clip = time.time(), 0, Counter(), None
            try:
                await self.live.sdk("POST", f"/{view['id']}/glyphy/watch", {})
            except Exception as exc:
                self.since = None  # it never began, so there is no result
                self.problem = str(exc) or "The pendant did not start watch mode"
                await self.live.request_stop(self.session, "stopped")
                raise LiveError(self.problem) from exc
            log.info("Watch mode on")

    async def stop(self):
        if self.active:
            await self.live.request_stop(self.session, "stopped")

    # --- called by the live stream, on the service's loop
    async def heard(self, phrase, pcm, text):
        """One finished stretch of speech. Only what belongs to a clip is kept."""
        text = self.store.apply_saved_vocabulary(text) if text else ""
        if not text:
            return
        chosen = self._state()
        with self.store.connection() as db:
            items = commands.listing(db) if chosen["commands"] else []
        got = find(text, chosen, items)
        if self.clip is None:
            if got is None:
                return
            text = text[got[0]:]
            self.clip = {"id": uuid.uuid4().hex, "at": phrase["started_at"], "texts": [], "pcm": [], "said": [], "command": commands.match(items, text) is not None}
            self._spawn(self._acknowledge())
        clip = self.clip
        clip["texts"].append(text)
        clip["pcm"].append(pcm)
        clip["said"] += [s for s in (got[1] if got else []) if s not in clip["said"]]
        clip["last"] = phrase["flushed_at"]

    def _only_word(self, clip):
        """Just "idea" or a product's name so far: what it is about is still to come."""
        said = re.findall(r"\w+", " ".join(clip["texts"]))
        return not (clip["command"] and not any(k == "idea" for k, _ in clip["said"])) and len(said) <= 4 and len(clip["texts"]) == 1

    def _said_more(self, clip):
        """False for a watched word that nothing followed."""
        text = clip["texts"][0]
        with self.store.connection() as db:
            lead = commands.idea_lead(db, text)
        if lead is not None:
            return bool(lead)
        for kind, name in clip["said"]:
            if kind == "product":
                text = next(p for p in archive.projects() if p["name"] == name)["match"].sub(" ", text)
            else:
                text = (archive._IDEA if kind == "idea" else archive._matcher(archive.words(name))).sub(" ", text)
        return bool(re.search(r"\w", text))

    async def tick(self, speaking):
        """Close the clip after a pause."""
        clip = self.clip
        if clip is None:
            return
        now, pause = time.time(), self._pause()
        if self._only_word(clip):
            pause = max(pause, self.WAIT_FOR_WORDS)
        if (not speaking and now - clip["last"] >= pause) or now - clip["at"] >= self.MAX_CLIP:
            await self._keep()

    def _pause(self):
        return self._state()["pause"]

    async def _keep(self):
        clip, self.clip = self.clip, None
        if clip is None:
            return
        try:
            if self._only_word(clip) and not self._said_more(clip):
                return
            text, pid = " ".join(clip["texts"]), "capture:" + clip["id"]
            run = await self.worker.commands.consider(pid, text, time.time()) if self._state()["commands"] else None
            seconds = await asyncio.to_thread(self._write, clip)
            await asyncio.to_thread(self.store.save_capture, clip["id"], "watch", [(clip["id"], text)], started_at=clip["at"])
            with self.store.connection() as db:
                db.execute("INSERT OR REPLACE INTO watch_clips(id,seconds) VALUES(?,?)", (clip["id"], seconds))
            self.worker.commands.start(run)
            self.clips += 1
            self.found.update(clip["said"])
        except Exception:
            log.exception("Watch mode could not keep a clip")

    def _write(self, clip):
        self.folder.mkdir(parents=True, exist_ok=True)
        pcm = b"".join(clip["pcm"])
        with wave.open(str(self.folder / (clip["id"] + ".wav")), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(pcm)
        return round(len(pcm) / 32000, 2)

    async def ended(self, session):
        await self._keep()
        if self.since is None:
            return
        result = {"at": time.time(), "seconds": time.time() - self.since, "clips": self.clips, "found": self._found()}
        if session["failure"]:
            self.problem = {"disconnected": "The pendant went out of range", "provider_error": "Speech recognition stopped answering",
                            "service_shutdown": "Spark was restarting"}.get(session["failure"], "The live sound from the pendant stopped")
            log.warning("Watch mode ended by itself: %s", self.problem)
        self._state(last={**result, "problem": self.problem})
        log.info("Watch mode off after %s: %s clip%s%s", length(result["seconds"]), self.clips, "" if self.clips == 1 else "s",
                 "".join(f", {f['name']} {f['count']}" for f in result["found"]))
        self.telling = self._spawn(self._tell(ticker(result)))

    async def _tell(self, line):
        """Show the results on the pendant, also when it only comes back into range later."""
        until = time.monotonic() + self.TELL_FOR
        while True:
            try:
                return await self.screen.tell(line)
            except NotNow as exc:
                if time.monotonic() > until:
                    return log.info("Watch mode: the pendant could not show the results (%s)", exc)
            await asyncio.sleep(3)

    async def _acknowledge(self):
        try:
            await self.live.sdk("POST", f"/{self.session['id']}/glyphy/heard", {})
        except Exception:
            pass  # Decoration only.

    def _spawn(self, work):
        task = asyncio.get_running_loop().create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def audio(self, cid):
        path = self.folder / (cid + ".wav")
        if not path.is_file():
            raise KeyError(cid)
        return path

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
