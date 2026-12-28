"""The shared-folder backup, against a fake Spark and temporary folders."""
import hashlib
import importlib.util
import logging
import sqlite3
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("library_backup", Path(__file__).resolve().parents[1] / "pinelink/library_backup.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class Spark:
    def __init__(self):
        self.up, self.audio, self.entries, self.captures = True, {}, [], []

    def add(self, rid, text="hello", audio=b"ogg"):
        self.audio[rid] = audio
        self.entries = [e for e in self.entries if e["id"] != rid] + [{
            "id": rid, "session_id": "0" * 13 + rid[-1], "synced_at": 1766800000.0, "digest": hashlib.sha256(audio).hexdigest(),
            "text": text, "machine_text": text, "tags": ["t"], "audio_available": True, "trashed": False}]

    def get(self, route, timeout=8):
        if not self.up: return 503, {}
        rows = [] if "trash=only" in route else self.captures if route.startswith("/history") else self.entries
        offset = int(route.rsplit("offset=", 1)[1])
        return 200, {"items": rows[offset:offset + 100], "total": len(rows)}

    def get_bytes(self, route, timeout=8):
        return (200, self.audio[route.split("/")[2]], "audio/ogg") if self.up else (503, b"", "")


@pytest.fixture
def setup(tmp_path):
    spark = Spark()
    (tmp_path / "share").mkdir()
    return spark, mod.LibraryBackup(spark, str(tmp_path / "share/PineSpeak"), tmp_path / "local", logging.getLogger("t")), tmp_path


def rows(path, sql):
    db = sqlite3.connect(path)
    try: return db.execute(sql).fetchall()
    finally: db.close()


def test_everything_reaches_the_folder_with_a_database(setup):
    spark, backup, tmp = setup
    for n in range(230): spark.add(f"r{n:03}", f"words {n}", b"ogg%d" % n)
    spark.captures = [{"id": "capture:c1", "capture_id": "c1", "kind": "capture", "source": "rtc", "text": "live words", "saved_at": 1766800000.0}]
    status = backup.run_once()
    share = tmp / "share/PineSpeak"
    assert status["state"] == "ok" and status["entries"] == 231 and status["waiting_for_folder"] == 0
    found = rows(share / "pinespeak.sqlite3", "SELECT text,audio_file,text_file,digest FROM entries")
    assert len(found) == 231 and ("live words" in {r[0] for r in found})
    for text, audio, words, digest in found:
        assert (share / words).read_text(encoding="utf-8").strip() == text
        assert not audio or hashlib.sha256((share / audio).read_bytes()).hexdigest() == digest
    assert not list(share.rglob("*.partial")) and not list((tmp / "local").rglob("*.ogg"))


def test_missing_folder_keeps_items_locally_then_moves_them(setup):
    spark, backup, tmp = setup
    (tmp / "share").rmdir()
    spark.add("r1")
    status = backup.run_once()
    assert status["state"] == "saved_locally" and status["waiting_for_folder"] == 2
    assert len(list((tmp / "local").rglob("*.ogg"))) == 1 and not (tmp / "share").exists()
    (tmp / "share").mkdir()
    spark.up = False  # moving across must not need Spark
    assert backup.run_once()["waiting_for_folder"] == 0
    assert len(list((tmp / "share").rglob("*.ogg"))) == 1 and not list((tmp / "local").rglob("*.ogg"))


def test_edits_and_reused_ids_keep_the_old_copy_and_removals_stay(setup):
    spark, backup, tmp = setup
    spark.add("r1", "first")
    backup.run_once()
    spark.add("r1", "second", b"different recording")
    backup.run_once()
    share = tmp / "share/PineSpeak"
    assert len(list(share.rglob("*.ogg"))) == 2
    assert rows(share / "pinespeak.sqlite3", "SELECT text FROM versions") == [("first",)]
    spark.entries = []
    backup._next_full = 0
    backup.run_once()
    assert rows(share / "pinespeak.sqlite3", "SELECT text FROM entries") == [("second",)]


def test_damaged_audio_is_retried_not_stored(setup):
    spark, backup, tmp = setup
    spark.add("r1")
    spark.audio["r1"] = b"cut short"
    backup.run_once()
    assert not list(tmp.rglob("*.ogg")) and backup._next_full == 0
    spark.audio["r1"] = b"ogg"
    backup.run_once()
    assert len(list((tmp / "share").rglob("*.ogg"))) == 1
