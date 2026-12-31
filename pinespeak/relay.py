"""Programs on the computers of the house that take commands (DocBox, vidBox, fBox), reached through PineLink.

Their MCP servers run where the program runs and answer only there. PineLink on that computer asks here for work, runs it
and brings the answer back, so no computer has to be open to the network. Two computers may offer the same program: the
one that was used last gets the command.
"""
import asyncio
import re
import time
import uuid
from contextlib import asynccontextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_relays (id TEXT NOT NULL, pc TEXT NOT NULL, pc_name TEXT NOT NULL, name TEXT NOT NULL, seen_at REAL NOT NULL, PRIMARY KEY(id,pc));
"""
ID = r"^[a-z][a-z0-9-]{0,30}$"
WAIT = 4.0  # how long a computer waits here for work; short, so that a restart is not held up
GONE = 25.0  # silent for this long: not connected
PICKED_UP = 12.0


class Relay:
    def __init__(self, store, trouble):
        self.store, self.trouble = store, trouble  # trouble: the error that is safe to show
        self.known, self.pcs, self.jobs = (None if store else {}), {}, {}
        self.wake = asyncio.Event()

    # --- what there is
    def rows(self):
        if self.known is None:
            with self.store.connection() as db:
                db.executescript(SCHEMA)
                self.known = {(r["id"], r["pc"]): dict(r) for r in db.execute("SELECT * FROM mcp_relays")}
        return self.known.values()

    def targets(self):
        newest = {r["id"]: r for r in sorted(self.rows(), key=lambda r: r["seen_at"])}
        return {i: {"id": i, "name": r["name"], "kind": "mcp", "relay": i, "timeout": 600} for i, r in newest.items()}

    def where(self, target_id):
        """The computer to ask: connected, offering it, and used last."""
        now = time.monotonic()
        able = [(p["idle"], i) for i, p in self.pcs.items() if target_id in p["programs"] and now - p["at"] < GONE]
        return min(able)[1] if able else None

    def missing(self, target_id):
        """Why it cannot be reached now, or None."""
        if self.where(target_id):
            return None
        names = sorted({r["pc_name"] for r in self.rows() if r["id"] == target_id})
        return (" and ".join(names) or "Its computer") + (" are" if len(names) > 1 else " is") + " not connected"

    # --- the computer's side
    def offers(self, pc, pc_name, boot, idle, programs):
        """Remember what this computer offers. Returns the programs that are new here."""
        before = self.pcs.get(pc)
        if before and before["boot"] != boot:  # PineLink was started anew: what it was doing is lost
            for job in [j for j in self.jobs.values() if j["pc"] == pc and j["taken"]]:
                if not job["done"].done():
                    job["done"].set_exception(ConnectionResetError("PineLink was restarted"))
        self.pcs[pc] = {"at": time.monotonic(), "boot": boot, "idle": idle, "programs": set(programs)}
        self.rows()
        fresh = [i for i, name in programs.items() if (i, pc) not in self.known or self.known[i, pc]["name"] != name or self.known[i, pc]["pc_name"] != pc_name]
        left = [i for i, p in self.known if p == pc and i not in programs]
        if fresh or left:
            now = time.time()
            with self.store.connection() as db:
                for i in fresh:
                    db.execute("INSERT OR REPLACE INTO mcp_relays VALUES(?,?,?,?,?)", (i, pc, pc_name, programs[i], now))
                    self.known[i, pc] = {"id": i, "pc": pc, "pc_name": pc_name, "name": programs[i], "seen_at": now}
                for i in left:
                    db.execute("DELETE FROM mcp_relays WHERE id=? AND pc=?", (i, pc))
                    self.known.pop((i, pc))
        return fresh

    async def poll(self, pc):
        """The next piece of work for this computer, or nothing after a few seconds."""
        until = time.monotonic() + WAIT
        while True:
            self.wake.clear()
            for job in self.jobs.values():
                if job["pc"] == pc and not job["taken"]:
                    job["taken"] = True
                    job["got"].set()
                    return {"job": job["id"], "program": job["program"], "method": job["method"], "params": job["params"], "timeout": job["timeout"]}
            left = until - time.monotonic()
            if left <= 0:
                return {"job": None}
            try:
                await asyncio.wait_for(self.wake.wait(), min(left, 1.0))
            except TimeoutError:
                pass

    def answer(self, pc, job_id, result, error):
        job = self.jobs.get(job_id)
        if not job or job["pc"] != pc or job["done"].done():
            return False
        if error is None:
            job["done"].set_result(result or {})
        else:
            job["done"].set_exception(self.trouble(error))
        return True

    # --- the command's side
    async def ask(self, target, method, params, timeout):
        pc = self.where(target["relay"])
        if pc is None:
            raise self.trouble(f"{target['name']} cannot be reached: {self.missing(target['relay'])}")
        key, loop = uuid.uuid4().hex, asyncio.get_running_loop()
        job = self.jobs[key] = {"id": key, "pc": pc, "program": target["relay"], "method": method, "params": params, "timeout": timeout,
                                "taken": False, "got": asyncio.Event(), "done": loop.create_future()}
        self.wake.set()
        try:
            try:
                await asyncio.wait_for(job["got"].wait(), PICKED_UP)
            except TimeoutError:
                raise self.trouble(f"{target['name']} cannot be reached: its computer stopped answering") from None
            return await asyncio.wait_for(job["done"], timeout + 10)
        finally:
            self.jobs.pop(key, None)
            if job["done"].done() and not job["done"].cancelled():
                job["done"].exception()

    @asynccontextmanager
    async def session(self, target):
        """Looks like a client session of the mcp package, as far as it is used here."""
        from mcp import types
        relay, timeout = self, float(target.get("timeout", 600))
        if self.where(target["relay"]) is None:
            raise self.trouble(f"{target['name']} cannot be reached: {self.missing(target['relay'])}")

        class Session:
            async def list_tools(self):
                return types.ListToolsResult.model_validate(await relay.ask(target, "tools/list", {}, timeout))

            async def call_tool(self, tool, arguments):
                return types.CallToolResult.model_validate(await relay.ask(target, "tools/call", {"name": tool, "arguments": arguments}, timeout))
        yield Session()


def programs(listed):
    """{id: name} of what a computer says it has."""
    return {p.id: p.name.strip() for p in listed if re.match(ID, p.id) and p.name.strip()}


