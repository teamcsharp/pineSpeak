"""Back up every recording, transcript, capture and Quick Board file from Spark to a shared folder.

Spark keeps the working library. This copies it one way: nothing here ever
deletes from Spark or the Clip, and the backup loses only what someone deleted
for good in the Notebook, which Spark lists. If the folder is unreachable, new
items are kept on this PC and moved across when it returns.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

DB_NAME = "pinespeak.sqlite3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, session_id TEXT, source TEXT,
  saved_at REAL, saved_at_text TEXT, duration REAL, title TEXT, text TEXT,
  machine_text TEXT, edited_text TEXT, tags TEXT, in_trash INTEGER NOT NULL DEFAULT 0,
  device_deleted_at REAL, digest TEXT, audio_file TEXT, text_file TEXT,
  details TEXT NOT NULL, first_backed_up_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS entries_saved ON entries(saved_at DESC);
CREATE TABLE IF NOT EXISTS versions (
  entry_id TEXT NOT NULL, replaced_at REAL NOT NULL, digest TEXT, text TEXT, audio_file TEXT);
CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY, entry_id TEXT NOT NULL, sha256 TEXT NOT NULL, on_share INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS erased (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS erase_files (path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
"""


def safe_board_path(path: str) -> bool:
    parts = path.split("/")
    return len(parts) > 2 and parts[0] == "Quick Board" and all(re.fullmatch(r'[^<>:"\\|?*\x00-\x1f]+', p) and p.strip(". ") for p in parts)


def safe_page_path(path: str, entry_id: str) -> bool:
    """A portable page, never a path chosen outside the backup's Pages folder."""
    if not re.fullmatch(r"(?:note|recording|capture):[A-Za-z0-9_-]{1,80}", entry_id):
        return False
    parts = path.split("/")
    return (len(parts) >= 3 and parts[:2] == ["Pages", entry_id.replace(":", "_")]
            and (len(parts) == 3 and parts[2] in ("page.md", "page.json", "history.json") or len(parts) >= 4 and parts[2] in ("media", "assets"))
            and all(re.fullmatch(r'[^<>:"\\|?*\x00-\x1f\x7f]+', part) and part == part.strip(". ")
                    and part not in (".", "..") and not re.match(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", part, re.I) for part in parts))


def long_path(path: Path) -> Path:
    """Dropped folders can be deeper than the 260 characters Windows allows in a plain path."""
    text = str(path)
    if os.name != "nt" or text.startswith("\\\\?\\"):
        return path
    text = os.path.abspath(text)
    return Path("\\\\?\\UNC" + text[1:] if text.startswith("\\\\") else "\\\\?\\" + text)


class LibraryBackup:
    POLL_SECONDS = 60
    FULL_SECONDS = 3600
    PAGE = 100

    def __init__(self, spark: Any, destination: str, local_dir: Path, log: Any):
        self.spark, self.share, self.local, self.log = spark, Path(destination), Path(local_dir), log
        self._lock = threading.Lock()
        self.wake = threading.Event()  # set when something new is worth copying straight away
        self._next_full = 0.0
        self._status: dict[str, Any] = {"state": "starting", "destination": str(self.share), "error": None,
                                        "last_success_at": None, "entries": 0, "waiting_for_folder": 0}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _set(self, **values: Any) -> None:
        with self._lock:
            self._status.update(values)

    def run(self, stop: threading.Event) -> None:
        stop.wait(10)
        while not stop.is_set():
            try:
                self.run_once()
            except Exception as exc:
                self.log.warning("Library backup failed; will retry: %s", exc)
                self._set(state="error", error=str(exc)[:240])
            due = time.monotonic() + self.POLL_SECONDS
            while time.monotonic() < due and not self.wake.is_set() and not stop.wait(1):
                pass
            self.wake.clear()

    # -- one pass -----------------------------------------------------------
    def run_once(self) -> dict[str, Any]:
        self.local.mkdir(parents=True, exist_ok=True)
        full = time.monotonic() >= self._next_full
        fetch_error = None
        db = sqlite3.connect(self.local / DB_NAME)
        db.row_factory = sqlite3.Row
        try:
            db.executescript(SCHEMA)
            db.execute("PRAGMA secure_delete=ON")
            try:
                self._forget_erased(db)
                complete = True
                for row in self._fetch(full):
                    complete = self._save(db, row) and complete
                    db.commit()
                self._board(db)
                self._page_folders(db)
                if full and complete:
                    self._next_full = time.monotonic() + self.FULL_SECONDS
            except (RuntimeError, OSError) as exc:
                fetch_error = str(exc)[:240]
            share_error = None
            try:
                self._publish(db)
            except OSError as exc:
                share_error = "Backup folder is unavailable: " + str(exc)[:180]
            waiting = db.execute("SELECT count(*) FROM files WHERE on_share=0").fetchone()[0]
            entries = db.execute("SELECT count(*) FROM entries").fetchone()[0]
        finally:
            db.close()
        before = self.status()["state"]
        state = "saved_locally" if share_error else "spark_unavailable" if fetch_error else "ok"
        self._set(state=state, error=share_error or fetch_error, entries=entries, waiting_for_folder=waiting)
        if state == "ok":
            self._set(last_success_at=time.time())
        if state != before:
            self.log.info("Library backup: %s (%s entries, %s files waiting)%s", state, entries, waiting,
                          " - " + (share_error or fetch_error) if state != "ok" else "")
        return self.status()

    def _pages(self, route: str, full: bool):
        offset = 0
        while True:
            st, page = self.spark.get(f"{route}limit={self.PAGE}&offset={offset}", timeout=20.0)
            if st != 200 or not isinstance(page.get("items"), list):
                raise RuntimeError(f"Spark history is unavailable (HTTP {st})")
            yield from page["items"]
            offset += self.PAGE
            if not full or offset >= int(page.get("total") or 0):
                return

    def _fetch(self, full: bool):
        for row in self._pages("/entries?", full):
            yield {**row, "kind": "recording"}
        for row in self._pages("/entries?trash=only&", full):
            yield {**row, "kind": "recording"}
        for row in self._pages("/history?", full):
            if row.get("kind") == "capture":
                yield row

    def _forget_erased(self, db: sqlite3.Connection) -> None:
        """Drop what was deleted for good. Its files on the share go when the share can be reached."""
        while True:
            last = db.execute("SELECT value FROM state WHERE key='erased'").fetchone()
            st, got = self.spark.get("/notebook/erased?after=" + (last[0] if last else "0"), timeout=20.0)
            if st == 404:  # an older Spark
                return
            if st != 200 or not isinstance(got.get("items"), list):
                raise RuntimeError(f"Spark's deleted list is unavailable (HTTP {st})")
            for item in got["items"]:
                entry_id, file = str(item["id"]), item.get("file") or {}
                paths = {r[0] for r in db.execute("SELECT path FROM files WHERE entry_id=? UNION SELECT audio_file FROM versions WHERE entry_id=? "
                                                  "UNION SELECT audio_file FROM entries WHERE id=? UNION SELECT text_file FROM entries WHERE id=?", (entry_id,) * 4)}
                if file.get("kind") in ("Recordings", "Captures") and file.get("key"):
                    stamp = time.localtime(float(file["saved"]))
                    name = file["kind"] + time.strftime("/%Y-%m/%Y-%m-%d_%H%M%S_", stamp) + re.sub(r"[^A-Za-z0-9_-]", "_", str(file["key"]))
                    paths |= {name + ".ogg", name + ".txt"}
                for path in filter(None, paths):
                    long_path(self.local / path).unlink(missing_ok=True)
                    db.execute("INSERT OR IGNORE INTO erase_files VALUES(?)", (path,))
                for table, column in (("files", "entry_id"), ("versions", "entry_id"), ("entries", "id")):
                    db.execute(f"DELETE FROM {table} WHERE {column}=?", (entry_id,))
                db.execute("INSERT OR IGNORE INTO erased VALUES(?)", (entry_id,))
                db.execute("INSERT OR REPLACE INTO state VALUES('erased',?)", (str(int(item["seq"])),))
                db.execute("INSERT OR REPLACE INTO state VALUES('dirty','1')")
            db.commit()
            if len(got["items"]) < 500:
                return

    def _board(self, db: sqlite3.Connection) -> None:
        """Fetch what was put on the Quick Board. Each file goes straight to disk: films can be large."""
        st, got = self.spark.get("/notebook/board/shared", timeout=20.0)
        if st == 404:  # an older Spark
            return
        if st != 200 or not isinstance(got.get("items"), list):
            raise RuntimeError(f"Spark's Quick Board is unavailable (HTTP {st})")
        for item in got["items"]:
            entry_id, path, digest = str(item["id"]), str(item["path"]), str(item["sha256"])
            if not (re.fullmatch(r"(?:file|note|recording|capture):[A-Za-z0-9_-]{1,80}", entry_id)
                    and safe_board_path(path)):
                continue
            old = {r["path"]: r["sha256"] for r in db.execute("SELECT path,sha256 FROM files WHERE entry_id=? AND path LIKE 'Quick Board/%'", (entry_id,))}
            if old == {path: digest} or db.execute("SELECT 1 FROM erased WHERE id=?", (entry_id,)).fetchone():
                continue
            if old.get(path) != digest:
                kind, key = entry_id.split(":", 1)
                staged = long_path(self.local / path)
                staged.parent.mkdir(parents=True, exist_ok=True)
                partial = staged.with_name(staged.name + ".partial")
                try:
                    st = self.spark.download("/notebook/files/" + key if kind == "file" else "/notebook/board/words/" + urllib.parse.quote(entry_id), partial)
                    if st != 200 or self._sha256(partial) != digest:
                        self.log.warning("Library backup: a Quick Board file did not arrive whole; will retry (HTTP %s)", st)
                        continue
                    os.replace(partial, staged)
                finally:
                    partial.unlink(missing_ok=True)
                db.execute("INSERT OR REPLACE INTO files(path,entry_id,sha256,on_share) VALUES(?,?,?,0)", (path, entry_id, digest))
                db.execute("DELETE FROM erase_files WHERE path=?", (path,))
            for gone in set(old) - {path}:  # renamed, or a note that became a link
                long_path(self.local / gone).unlink(missing_ok=True)
                db.execute("DELETE FROM files WHERE path=?", (gone,))
                db.execute("INSERT OR IGNORE INTO erase_files VALUES(?)", (gone,))
            db.commit()

    @staticmethod
    def _sha256(path: Path) -> str:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else LibraryBackup._digest(file)

    def _page_folders(self, db: sqlite3.Connection) -> None:
        """Mirror each Markdown page and its media/assets, including saved model views."""
        st, got = self.spark.get("/notebook/folders/shared?history=true", timeout=60.0)
        if st == 404:  # safe to keep running against a Spark that predates page folders
            return
        if st != 200 or not isinstance(got.get("items"), list) or not isinstance(got.get("pages"), list):
            raise RuntimeError(f"Spark's page folders are unavailable (HTTP {st})")
        wanted = {}
        for item in got["items"]:
            entry_id, path, digest = str(item.get("id", "")), str(item.get("path", "")), str(item.get("sha256", ""))
            if not safe_page_path(path, entry_id) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise RuntimeError("Spark returned an invalid page folder manifest")
            if entry_id not in got["pages"] or path in wanted:
                raise RuntimeError("Spark returned an inconsistent page folder manifest")
            wanted[path] = item
        old = {r["path"]: r for r in db.execute("SELECT * FROM files WHERE path LIKE 'Pages/%'")}
        complete = True
        for path, item in wanted.items():
            prior = old.get(path)
            staged = long_path(self.local / path)
            if prior and prior["sha256"] == item["sha256"] and (prior["on_share"] or staged.is_file()):
                continue
            relative = "/".join(path.split("/")[2:])
            route = "/notebook/folders/" + urllib.parse.quote(item["id"], safe="") + "/files/" + urllib.parse.quote(relative, safe="/")
            staged.parent.mkdir(parents=True, exist_ok=True)
            partial = staged.with_name(staged.name + ".partial")
            try:
                status = self.spark.download(route, partial)
                if status != 200 or self._sha256(partial) != item["sha256"]:
                    complete = False
                    self.log.warning("Library backup: a page file did not arrive whole; will retry (HTTP %s)", status)
                    continue
                os.replace(partial, staged)
            finally:
                partial.unlink(missing_ok=True)
            db.execute("INSERT OR REPLACE INTO files(path,entry_id,sha256,on_share) VALUES(?,?,?,0)", (path, item["id"], item["sha256"]))
            db.execute("DELETE FROM erase_files WHERE path=?", (path,))
            db.execute("INSERT OR REPLACE INTO state VALUES('dirty','1')")
            db.commit()
        if not complete:
            raise RuntimeError("Some page files are incomplete; the existing backup is kept and will retry")
        for path in set(old) - set(wanted):
            # Only files tracked by this backup can be removed; extra user files stay.
            long_path(self.local / path).unlink(missing_ok=True)
            db.execute("DELETE FROM files WHERE path=?", (path,))
            db.execute("INSERT OR IGNORE INTO erase_files VALUES(?)", (path,))
            db.execute("INSERT OR REPLACE INTO state VALUES('dirty','1')")
        db.commit()

    @staticmethod
    def _digest(file: Any) -> str:
        total = hashlib.sha256()
        while part := file.read(1 << 20):
            total.update(part)
        return total.hexdigest()

    def _save(self, db: sqlite3.Connection, row: dict[str, Any]) -> bool:
        """Store one entry locally. False means its audio still has to be fetched."""
        recording = row["kind"] == "recording"
        raw_id = str(row["id"]) if recording else str(row["capture_id"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", raw_id):
            return True
        entry_id = ("recording:" if recording else "capture:") + raw_id
        if db.execute("SELECT 1 FROM erased WHERE id=?", (entry_id,)).fetchone():
            return True
        saved = float(row.get("synced_at" if recording else "saved_at") or 0)
        digest = str(row.get("digest") or "") if recording else ""
        text = str(row.get("text") or "")
        details = json.dumps(row, ensure_ascii=False, sort_keys=True)
        old = db.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
        stamp = time.localtime(saved)
        folder = ("Recordings" if recording else "Captures") + time.strftime("/%Y-%m/", stamp)
        name = time.strftime("%Y-%m-%d_%H%M%S_", stamp) + (str(row.get("session_id") or raw_id[:14]) if recording else raw_id[:12])
        name = re.sub(r"[^A-Za-z0-9_-]", "_", name) + ("_" + digest[:8] if digest else "")

        audio_file, complete = (old["audio_file"] if old and old["digest"] == digest else None), True
        if recording and digest and not audio_file:
            if row.get("audio_available"):
                st, raw, _ = self.spark.get_bytes("/recordings/" + urllib.parse.quote(raw_id) + "/audio", timeout=60.0)
                if st == 200 and hashlib.sha256(raw).hexdigest() == digest:
                    audio_file = folder + name + ".ogg"
                    self._stage(db, entry_id, audio_file, raw)
                else:
                    complete = False
                    self.log.warning("Library backup: audio for %s was not verified (HTTP %s)", raw_id, st)
            elif not row.get("trashed"):
                complete = False
        text_file = old["text_file"] if old and old["digest"] == digest else None
        if text.strip() and (not text_file or not old or old["text"] != text):
            text_file = text_file or folder + name + ".txt"
            self._stage(db, entry_id, text_file, (text.strip() + "\n").encode("utf-8"))
        if old and old["details"] == details and old["audio_file"] == audio_file:
            return complete
        now = time.time()
        if old and (old["text"] != text or old["digest"] != digest) and (old["text"] or old["audio_file"]):
            db.execute("INSERT INTO versions VALUES(?,?,?,?,?)", (entry_id, now, old["digest"], old["text"], old["audio_file"]))
        values = {
            "id": entry_id, "kind": row["kind"], "session_id": row.get("session_id"), "source": row.get("source") or "clip",
            "saved_at": saved, "saved_at_text": time.strftime("%Y-%m-%d %H:%M:%S", stamp), "duration": row.get("duration"),
            "title": row.get("title"), "text": text, "machine_text": row.get("machine_text"), "edited_text": row.get("edited_text"),
            "tags": json.dumps(row.get("tags") or [], ensure_ascii=False), "in_trash": int(bool(row.get("trashed"))),
            "device_deleted_at": row.get("device_deleted_at"), "digest": digest, "audio_file": audio_file, "text_file": text_file,
            "details": details, "first_backed_up_at": old["first_backed_up_at"] if old else now, "updated_at": now}
        db.execute(f"INSERT OR REPLACE INTO entries({','.join(values)}) VALUES({','.join('?' * len(values))})", list(values.values()))
        db.execute("INSERT OR REPLACE INTO state VALUES('dirty','1')")
        return complete

    def _stage(self, db: sqlite3.Connection, entry_id: str, relative: str, raw: bytes) -> None:
        self._write(self.local / relative, raw)
        db.execute("INSERT OR REPLACE INTO files(path,entry_id,sha256,on_share) VALUES(?,?,?,0)",
                   (relative, entry_id, hashlib.sha256(raw).hexdigest()))

    @staticmethod
    def _write(path: Path, raw: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".partial")
        tmp.write_bytes(raw)
        os.replace(tmp, path)

    def _remove_shared(self, path: str) -> None:
        """Take a file out of the share, and the folder it was dropped in once that is empty."""
        file = long_path(self.share / path)
        file.unlink(missing_ok=True)
        if path.startswith("Quick Board/Folders/"):
            for up in list(file.parents)[:path.count("/") - 2]:
                try:
                    up.rmdir()
                except OSError:
                    break

    def _publish(self, db: sqlite3.Connection) -> None:
        # Creates only the last folder, so a missing share is an error, not a new tree.
        self.share.mkdir(exist_ok=True)
        for (path,) in db.execute("SELECT path FROM erase_files").fetchall():
            self._remove_shared(path)
            db.execute("DELETE FROM erase_files WHERE path=?", (path,))
            db.commit()
        for item in db.execute("SELECT * FROM files WHERE on_share=0").fetchall():
            staged, target = long_path(self.local / item["path"]), long_path(self.share / item["path"])
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".partial")
            shutil.copyfile(staged, tmp)
            os.replace(tmp, target)
            if self._sha256(target) != item["sha256"]:
                raise OSError("a copied file did not match its original")
            db.execute("UPDATE files SET on_share=1 WHERE path=?", (item["path"],))
            db.commit()
            staged.unlink(missing_ok=True)
        dirty = db.execute("SELECT value FROM state WHERE key='dirty'").fetchone()
        if dirty and dirty[0] == "1" or not (self.share / DB_NAME).is_file():
            # SQLite is never opened over the network: snapshot here, then swap in.
            snapshot = self.local / (DB_NAME + ".snapshot")
            snapshot.unlink(missing_ok=True)
            copy = sqlite3.connect(snapshot)
            try:
                db.backup(copy)
                copy.execute("DELETE FROM state")
                copy.commit()
                copy.execute("VACUUM")  # leaves nothing of deleted entries in unused space
            finally:
                copy.close()
            tmp = self.share / (DB_NAME + ".partial")
            shutil.copyfile(snapshot, tmp)
            os.replace(tmp, self.share / DB_NAME)
            snapshot.unlink(missing_ok=True)
            db.execute("INSERT OR REPLACE INTO state VALUES('dirty','0')")
            db.commit()
