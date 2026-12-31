"""A recording is never forgotten when listening moves to another computer or Spark restarts."""
import time
from types import SimpleNamespace

from test_management import app  # noqa: F401

LOST = "20261231162024"


def begun(app, sid=LOST, ago=30, **more):
    worker, now = app.state.worker, time.time()
    app.state.store.trace_upsert(sid, recording_started_at=now - ago, status="recording", **more)
    worker.button_link = SimpleNamespace(last_snapshot={"state": "IDLE"}, last_snapshot_at=now, current=None)
    return worker, now


def syncs(app, sid=LOST):
    with app.state.store.connection() as db:
        return db.execute("SELECT count(*) FROM jobs WHERE kind='sync' AND session_id=?", (sid,)).fetchone()[0]


def test_it_is_fetched_by_its_own_name(app):
    worker, now = begun(app)
    assert worker.fetch_unfinished(now) == [LOST] and syncs(app) == 1
    assert worker.fetch_unfinished(now + 4) == []  # it is on its way


def test_not_while_one_is_being_recorded(app):
    worker, now = begun(app)
    worker.button_link.last_snapshot = {"state": "RECORDING"}
    assert worker.fetch_unfinished(now) == [] and syncs(app) == 0


def test_a_computer_that_listens_does_it_itself(app):
    worker, now = begun(app)
    worker.button_link.current = {"closed": False, "pending": {LOST: {}}}
    assert worker.fetch_unfinished(now) == []
    worker.button_link.current["closed"] = True
    assert worker.fetch_unfinished(now + 4) == [LOST]


def test_it_gives_up_after_a_few_tries(app):
    worker, now = begun(app)
    asked = 0
    for n in range(20):
        asked += len(worker.fetch_unfinished(now + n * 4000))
        with app.state.store.connection() as db:
            db.execute("UPDATE jobs SET state='failed'")
        worker.button_link.last_snapshot_at = now + (n + 1) * 4000
    assert asked == len(worker.UNFINISHED_WAITS)


def test_what_arrived_or_is_old_is_left_alone(app):
    worker, now = begun(app, recording_id="there")
    begun(app, "20261201120000", 30 * 86400)
    assert worker.fetch_unfinished(now) == []
