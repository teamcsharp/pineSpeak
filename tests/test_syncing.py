"""What the sign at the top of the Notebook says while recordings come off the pendant."""
import time

from pinespeak import devices
from pinespeak.store import Store


def test_a_batch_brought_home(tmp_path):
    store, now = Store(tmp_path / "p.sqlite3"), time.time()

    def job(name, kind, state, session, start, end, recording=None, at=None):
        with store.connection() as db:
            db.execute("INSERT OR REPLACE INTO jobs(id,kind,session_id,recording_id,dedupe,state,created_at,updated_at,available_at) VALUES(?,?,?,?,?,?,?,?,?)",
                       (name, kind, session, recording, name, state, now + start, now + end, now + (at if at is not None else end)))

    def told():
        got = devices.syncing(store, now)
        return got["stage"], got["done"], got["total"]
    assert told() == ("", 0, 0)
    # Something from this morning is another batch, and says when it ended.
    job("old", "sync", "completed", "s-old", -4000, -3990)
    assert told() == ("done", 1, 1) and devices.syncing(store, now)["ago"] == 3990
    job("look", "discover", "synchronizing", None, -3, -1)
    assert told()[0] == "looking"
    job("look", "discover", "completed", None, -3, -1)
    for n in range(3):
        job(f"copy{n}", "sync", "queued", f"s{n}", -60, -60)
    assert told() == ("copying", 0, 3)
    # Copied and being written down is one recording, not two.
    with store.connection() as db:
        db.execute("INSERT INTO recordings(id,device_id,session_id,path,digest,size,synced_at) VALUES('r0','d','s0','p','x',1,?)", (now,))
        db.execute("INSERT INTO prompts(id,source,original,text,spoken_at,logged_at,updated_at) VALUES('recording:r0','pendant','hello','hello',?,?,?)", (now, now, now))
    job("copy0", "sync", "completed", "s0", -60, -30)
    job("write0", "transcribe", "transcribing", None, -30, -29, "r0")
    assert told() == ("copying", 0, 3)
    job("write0", "transcribe", "completed", None, -30, -25, "r0")
    job("copy1", "sync", "completed", "s1", -60, -10)
    job("copy2", "sync", "failed", "s2", -60, -2)
    got = devices.syncing(store, now)
    assert (got["stage"], got["done"], got["failed"], got["total"], got["pages"]) == ("done", 2, 1, 3, ["recording:r0"])
    # Walking out of range again: nothing is going on, so nothing turns.
    job("copy2", "sync", "waiting_for_device", "s2", -60, -2)
    got = devices.syncing(store, now)
    assert (got["stage"], got["waiting"], got["total"]) == ("done", 1, 2)
    # A try that is far off is not going on either.
    job("copy2", "sync", "awaiting_retry", "s2", -60, -2, at=600)
    assert told()[0] == "done"
