"""Make one entry of StageFright's earlier recordings that belong to one moment, once. Shows what would change; --keep makes a
copy of the database and then changes it. Run on Spark, in the project folder: .venv/bin/python scripts/join_moments.py [--keep]"""
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pinespeak import stagefright  # noqa: E402
from pinespeak.store import Store  # noqa: E402

path = ROOT / "data/pinespeak.sqlite3"
if not path.is_file():
    sys.exit("No library here")
if "--keep" in sys.argv:
    copy = path.with_name(f"pinespeak.before-moments-{int(time.time())}.sqlite3")
    copy.touch(mode=0o600)
    with sqlite3.connect(path) as old, sqlite3.connect(copy) as new:
        old.backup(new)
        assert new.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    print("Copy:", copy.name)
print(stagefright.join_earlier(Store(path), "--keep" in sys.argv))
