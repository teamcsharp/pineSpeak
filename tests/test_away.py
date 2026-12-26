"""Reconnect provenance uses synthetic metadata, never device clocks or speech."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pinespeak import away
from pinespeak.api import BASE,create_app
from pinespeak.store import Store
from pinespeak.worker import Worker
from test_service import config,auth
from test_return_processing import setup


def items(*ids):
    return [{"id":sid,"files":1,"size":8} for sid in ids]


def inventory(store,*ids,at=10):
    for item in items(*ids):
        store.session(item["id"],item)
    with store.connection() as db:
        return away.inventory(db,"Clip_B1FB",items(*ids),at)


def gap(store,at=20,returned=30,seen=19):
    with store.connection() as db:
        away.disconnected(db,"Clip_B1FB",seen,at)
        if returned is not None:
            away.connected(db,"Clip_B1FB",returned)


def add(store,sid,text="Synthetic words",digest=None,verified=True):
    data={"id":"r_"+sid,"device_id":"Clip_B1FB","session_id":sid,
          "path":"/synthetic/"+sid+".ogg","digest":digest or "digest_"+sid,
          "size":8,"duration":1,"metadata":{"device_inventory_verified":verified}}
    store.index(data,{"text":text} if text is not None else None)
    return store.get(data["id"])


def test_initial_inventory_and_startup_absence_never_mark_old_library(tmp_path):
    store=Store(tmp_path/"db")
    gap(store,seen=None)
    inventory(store,"old","older")
    add(store,"old");add(store,"older")
    assert store.list_entries(away=True)["total"]==0
    gap(store,seen=None)
    inventory(store,"old","older","new",at=40)
    add(store,"new")
    assert store.list_entries(away=True)["total"]==0


def test_first_return_new_ids_only_and_short_gap_has_no_duration_cutoff(tmp_path):
    store=Store(tmp_path/"db")
    inventory(store,"old")
    add(store,"old")
    gap(store,at=20,returned=20.1)
    batch=inventory(store,"old","new",at=21)
    row=add(store,"new")
    assert row["away"]=={"batch_id":batch,"away_started_at":20,"returned_at":20.1,
                        "discovered_at":21,"basis":"collected_after_reconnect"}
    inventory(store,"old","new","later",at=22)
    assert add(store,"later")["away"] is None
    assert store.list_entries(away=True)["total"]==1


def test_no_new_ids_consumes_return_instead_of_tagging_later_online_capture(tmp_path):
    store=Store(tmp_path/"db")
    inventory(store,"old");gap(store)
    assert inventory(store,"old",at=31) is None
    inventory(store,"old","later",at=40)
    assert add(store,"later")["away"] is None


def test_restart_preserves_pending_return_but_does_not_invent_departure(tmp_path):
    path=tmp_path/"db";store=Store(path)
    inventory(store,"old")
    gap(store,returned=None)
    store=Store(path)
    with store.connection() as db:away.connected(db,"Clip_B1FB",30)
    inventory(store,"old","new",at=31)
    assert add(store,"new")["away"]
    identity=store.list_entries()["library_id"]
    store=Store(path)
    with store.connection() as db:away.connected(db,"Clip_B1FB",40)
    inventory(store,"old","new","online",at=41)
    assert add(store,"online")["away"] is None
    assert store.list_entries()["library_id"]==identity


def test_existing_recording_and_queued_backlog_excluded(tmp_path):
    store=Store(tmp_path/"db")
    inventory(store,"old")
    add(store,"existing")
    store.session("queued",items("queued")[0])
    store.enqueue("sync","pre_gap_job",session_id="queued")
    with store.connection() as db:
        db.execute("UPDATE jobs SET created_at=15")
        db.execute("UPDATE sessions SET updated_at=15")
    gap(store)
    inventory(store,"old","existing","queued","new",at=31)
    assert add(store,"queued")["away"] is None
    assert add(store,"new")["away"]
    assert store.get("r_existing")["away"] is None


def test_provenance_binds_only_verified_first_digest_and_preserves_user_edits(tmp_path):
    store=Store(tmp_path/"db")
    inventory(store,"old");gap(store);inventory(store,"old","new",at=31)
    add(store,"new",verified=False)
    assert store.get("r_new")["away"] is None
    store.verification("new")
    assert store.get("r_new")["away"]
    store.edit("r_new",{"edited_text":"User correction"},"test")
    sequence=store.get("r_new")["import_sequence"]
    add(store,"new",digest="changed")
    row=store.get("r_new")
    assert row["away"] is None and row["text"]=="User correction"
    assert row["import_sequence"]==sequence
    assert store.list_entries(away=True)["total"]==0


def test_pagination_search_trash_metadata_and_high_water_are_global(tmp_path):
    store=Store(tmp_path/"db")
    add(store,"old","old words");inventory(store,"old");gap(store)
    batch=inventory(store,"old","a","b","c",at=31)
    for sid in ("a","b","c"):add(store,sid,"common "+sid)
    inventory(store,"old","a","b","c","later",at=40)
    later=add(store,"later","online")
    store.trash("r_c","test")
    data=store.list_entries(limit=1,offset=1,q="common",away=True)
    assert data["total"]==2 and len(data["items"])==1 and data["away_total"]==2
    assert data["away_filter_supported"] and data["away_filter_applied"]
    assert data["latest_away_batch_id"]==batch and data["latest_away_batch"]["count"]==2
    assert data["library_import_sequence"]==later["import_sequence"]
    assert store.list_entries(away=True,trash="only")["total"]==1
    assert store.list_entries(q="online",away=True)["total"]==0
    assert not store.list_entries()["away_filter_applied"]
    store.trash("r_c","test",restore=True)
    assert store.list_entries(away=True)["total"]==3


def test_import_between_rows_and_metadata_cannot_be_lost_by_new_baseline(tmp_path,monkeypatch):
    store=Store(tmp_path/"db");add(store,"old")
    original=away.metadata;done=False
    def concurrent(db):
        nonlocal done
        if not done:
            done=True
            add(store,"concurrent")
        return original(db)
    monkeypatch.setattr(away,"metadata",concurrent)
    snapshot=store.list_entries()
    assert snapshot["total"]==1
    assert snapshot["library_import_sequence"]==snapshot["items"][0]["import_sequence"]
    next_page=store.list_entries()
    assert next_page["total"]==2
    assert next_page["items"][0]["import_sequence"]>snapshot["library_import_sequence"]


def test_private_api_validates_filter_and_returns_provenance(config):
    app=create_app(config,start_worker=False,mount_mcp=False)
    store=app.state.store
    inventory(store,"old");gap(store);inventory(store,"old","new",at=31)
    add(store,"new")
    with TestClient(app) as client:
        assert client.get(BASE+"/entries?away=true").status_code==401
        assert client.get(BASE+"/entries?away=invalid",headers=auth()).status_code==422
        data=client.get(BASE+"/entries?away=true&limit=1",headers=auth()).json()
        assert data["away_filter_applied"] and data["total"]==1
        assert data["items"][0]["away"] and "path" not in data["items"][0]
        assert client.get(BASE+"/entries/r_new",headers=auth()).json()["away"]


def test_worker_waits_for_complete_idle_receipt_after_busy_failed_inventory_and_restart(setup):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        status={"state":"IDLE"}
        snapshot={"connected":True,"state":"IDLE","boot_id":"boot","connection_epoch":1,"cursor":1,"errors":0}
        current=items("old")
        calls=0
        failed=False
        async def get_status():return dict(status)
        async def journal():return dict(snapshot)
        async def sessions():
            nonlocal calls
            calls+=1
            if failed:raise RuntimeError("Synthetic inventory failure")
            return current
        def attach(w):
            w.clip.status=get_status;w.clip.sessions=sessions
            w.button_link=SimpleNamespace(journal=journal)
        attach(worker)
        try:
            await worker.discover()
            worker.note_unavailable(RuntimeError("away"))
            await worker.close()
            worker=Worker(config,Store(store.path));attach(worker)
            current[:]=items("old","new")
            status["state"]="RECORDING";snapshot["state"]="RECORDING"
            assert await worker.discover() is False and calls==1
            status["state"]="IDLE";snapshot["state"]="IDLE"
            failed=True
            with pytest.raises(RuntimeError):await worker.discover()
            assert add(store,"not_on_clip")["away"] is None
            failed=False
            await worker.discover()
            assert add(store,"new")["away"]
            current[:]=items("old","new","later")
            await worker.discover()
            assert add(store,"later")["away"] is None
        finally:await worker.close()
    asyncio.run(scenario())


def test_unstable_observer_inventory_does_not_consume_gap(setup):
    async def scenario():
        config,store=setup;worker=Worker(config,store)
        inventory(store,"old")
        worker.note_status({"state":"IDLE"})
        worker.note_unavailable("away")
        current=items("old","new")
        async def status():return {"state":"IDLE"}
        async def sessions():return current
        snapshots=iter([
            {"connected":True,"state":"IDLE","boot_id":"boot","connection_epoch":1,"cursor":1},
            {"connected":True,"state":"IDLE","boot_id":"boot","connection_epoch":2,"cursor":1}])
        async def journal():return next(snapshots)
        worker.clip.status=status;worker.clip.sessions=sessions;worker.button_link=SimpleNamespace(journal=journal)
        try:
            await worker.discover()
            with store.connection() as db:
                assert db.execute("SELECT disconnected_at FROM away_devices").fetchone()[0] is not None
            stable={"connected":True,"state":"IDLE","boot_id":"boot","connection_epoch":2,"cursor":1}
            async def fresh():return stable
            worker.button_link.journal=fresh
            await worker.discover()
            assert add(store,"new")["away"]
        finally:await worker.close()
    asyncio.run(scenario())


def legacy_cohort(tmp_path,count=3):
    store=Store(tmp_path/"db")
    add(store,"old")
    with store.connection() as db:
        db.execute("UPDATE recordings SET synced_at=5")
        db.execute("INSERT INTO events(event,payload,created_at) VALUES(?,?,?)",
                   ("device.disconnected",json.dumps({"device_id":"Clip_B1FB","last_seen":19}),20))
        disconnected=db.execute("SELECT last_insert_rowid()").fetchone()[0]
        db.execute("INSERT INTO events(event,payload,created_at) VALUES(?,?,?)",
                   ("device.connected",json.dumps({"device_id":"Clip_B1FB","last_seen":30}),30))
        connected=db.execute("SELECT last_insert_rowid()").fetchone()[0]
    for index in range(count):
        sid="new"+str(index)
        job=store.enqueue("sync","job"+sid,session_id=sid)
        add(store,sid)
        with store.connection() as db:
            db.execute("UPDATE jobs SET state='completed',created_at=?,updated_at=40 WHERE id=?",
                       (32+index*.1,job["id"]))
            db.execute("UPDATE recordings SET synced_at=40 WHERE session_id=?",(sid,))
            db.execute("""UPDATE events SET created_at=40 WHERE event='recording.available'
                          AND json_extract(payload,'$.recording_id')=?""",("r_"+sid,))
    return store,disconnected,connected


def test_known_cohort_backfill_is_explicit_idempotent_and_does_not_change_recordings(tmp_path):
    store,disconnected,connected=legacy_cohort(tmp_path)
    with store.connection() as db:
        before=[tuple(row) for row in db.execute("SELECT * FROM recordings ORDER BY id")]
        plan=away.plan_backfill(db,disconnected,connected,3)
        away.apply_backfill(db,plan);away.apply_backfill(db,plan)
        after=[tuple(row) for row in db.execute("SELECT * FROM recordings ORDER BY id")]
    assert before==after and store.list_entries(away=True)["total"]==3
    assert store.get("r_old")["away"] is None


@pytest.mark.parametrize("problem",["count","initial_absence","device","prior_job","changed_digest","unverified","nearby"])
def test_backfill_rejects_ambiguous_or_changed_evidence(tmp_path,problem):
    store,disconnected,connected=legacy_cohort(tmp_path)
    with store.connection() as db:
        if problem=="initial_absence":
            db.execute("UPDATE events SET payload=? WHERE id=?",
                       (json.dumps({"device_id":"Clip_B1FB","last_seen":None}),disconnected))
        if problem=="device":
            db.execute("UPDATE events SET payload=? WHERE id=?",
                       (json.dumps({"device_id":"other"}),connected))
        if problem=="prior_job":
            db.execute("""INSERT INTO jobs VALUES('older','sync',NULL,'new0','old','{}','completed',0,0,NULL,10,10,10)""")
        if problem=="changed_digest":
            store.event(db,"recording.changed",{"recording_id":"r_new0"})
        if problem=="unverified":
            db.execute("UPDATE recordings SET metadata='{}' WHERE id='r_new0'")
        if problem=="nearby":
            db.execute("""INSERT INTO jobs VALUES('nearby','sync',NULL,'other','other','{}','completed',0,0,NULL,35,35,35)""")
        with pytest.raises(ValueError):
            away.plan_backfill(db,disconnected,connected,2 if problem=="count" else 3)


def test_second_departure_before_idle_preserves_baseline_and_updates_actual_return(tmp_path):
    store=Store(tmp_path/"db")
    inventory(store,"old")
    gap(store,at=20,returned=30)
    gap(store,at=40,returned=None,seen=39)
    with store.connection() as db:
        candidate=dict(db.execute("SELECT * FROM away_devices").fetchone())
        assert candidate["disconnected_at"]==20 and candidate["returned_at"] is None
        away.connected(db,"Clip_B1FB",50)
    inventory(store,"old","new",at=51)
    assert add(store,"new")["away"]["returned_at"]==50
    assert store.get("r_new")["away"]["away_started_at"]==20


def test_pending_session_metadata_replacement_cannot_inherit_away_provenance(tmp_path):
    store=Store(tmp_path/"db")
    inventory(store,"old");gap(store);inventory(store,"old","new",at=31)
    store.session("new",{"id":"new","files":2,"size":90})
    assert add(store,"new")["away"] is None
