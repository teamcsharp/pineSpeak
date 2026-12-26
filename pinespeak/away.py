"""Durable metadata for recordings collected after an observed Clip return.

This classifies discovery, not the location or time of speech. It never changes
audio, transcript text, or device retention. An inventory is trusted only after
the worker brackets its complete LIST with a stable connected IDLE observation.
"""
import json
import math
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS library_metadata (
 key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS away_devices (
 device_id TEXT PRIMARY KEY, baseline TEXT NOT NULL, baseline_at REAL NOT NULL,
 disconnected_at REAL, returned_at REAL);
CREATE TABLE IF NOT EXISTS away_batches (
 id TEXT PRIMARY KEY, device_id TEXT NOT NULL, away_started_at REAL NOT NULL,
 returned_at REAL NOT NULL, discovered_at REAL NOT NULL, basis TEXT NOT NULL,
 evidence TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS away_members (
 device_id TEXT NOT NULL, session_id TEXT NOT NULL, batch_id TEXT NOT NULL,
 recording_id TEXT, digest TEXT, fingerprint TEXT,
 PRIMARY KEY(device_id,session_id));
CREATE INDEX IF NOT EXISTS away_recording ON away_members(recording_id,digest);
CREATE INDEX IF NOT EXISTS recording_import_event ON events(event,json_extract(payload,'$.recording_id'));
"""

ENTRY_COLUMNS = """recordings.*,
 coalesce((SELECT min(e.id) FROM events e WHERE e.event='recording.available'
  AND json_extract(e.payload,'$.recording_id')=recordings.id),0) AS import_sequence,
 (SELECT json_object('batch_id',b.id,'away_started_at',b.away_started_at,
  'returned_at',b.returned_at,'discovered_at',b.discovered_at,'basis',b.basis)
  FROM away_members m JOIN away_batches b ON b.id=m.batch_id
  WHERE m.recording_id=recordings.id AND m.digest=recordings.digest) AS away"""
MATCH = """EXISTS (SELECT 1 FROM away_members m WHERE
 m.recording_id=recordings.id AND m.digest=recordings.digest)"""


def initialize(db):
    db.executescript(SCHEMA)
    db.execute("INSERT OR IGNORE INTO library_metadata(key,value) VALUES('library_id',?)",
               (uuid.uuid4().hex,))


def metadata(db):
    latest = db.execute("""SELECT b.id,b.returned_at,count(*) AS count
        FROM away_batches b JOIN away_members m ON m.batch_id=b.id
        JOIN recordings r ON r.id=m.recording_id AND r.digest=m.digest
        WHERE r.trashed_at IS NULL GROUP BY b.id ORDER BY b.returned_at DESC,b.id DESC LIMIT 1""").fetchone()
    latest = dict(latest) if latest else None
    return {
        "library_id":db.execute("SELECT value FROM library_metadata WHERE key='library_id'").fetchone()[0],
        "library_import_sequence":db.execute(
            "SELECT coalesce(max(id),0) FROM events WHERE event='recording.available'").fetchone()[0],
        "latest_away_batch_id":latest["id"] if latest else None,
        "latest_away_batch":latest,
        "away_total":db.execute("SELECT count(*) FROM recordings WHERE trashed_at IS NULL AND "+MATCH).fetchone()[0],
        "away_filter_supported":True,
    }


def disconnected(db, device_id, last_seen, now):
    # An unavailable first startup has never proved a departure. Persisted
    # candidates survive restarts, but a restart alone cannot create one.
    if not isinstance(last_seen,(int,float)) or not math.isfinite(last_seen):
        return
    db.execute("""UPDATE away_devices SET disconnected_at=coalesce(disconnected_at,?),returned_at=NULL
        WHERE device_id=? AND baseline_at<=?""",
        (now,device_id,now))


def connected(db, device_id, now):
    db.execute("""UPDATE away_devices SET returned_at=?
        WHERE device_id=? AND disconnected_at IS NOT NULL AND returned_at IS NULL""",
        (now,device_id))


def inventory(db, device_id, items, observed_at):
    """Commit complete baseline and first-return membership together."""
    db.execute("BEGIN IMMEDIATE")
    ids={str(item["id"]) for item in items}
    old=db.execute("SELECT * FROM away_devices WHERE device_id=?",(device_id,)).fetchone()
    batch_id=None
    if old and old["disconnected_at"] is not None and old["returned_at"] is not None:
        previous=set(json.loads(old["baseline"]))
        candidates=[]
        for sid in sorted(ids-previous):
            # Existing local recordings, user tombstones and pre-gap download
            # backlog are not newly collected recordings from this return.
            existing=db.execute("SELECT 1 FROM recordings WHERE device_id=? AND session_id=?",
                                (device_id,sid)).fetchone()
            queued=db.execute("SELECT 1 FROM jobs WHERE kind='sync' AND session_id=? AND created_at<?",
                              (sid,old["disconnected_at"])).fetchone()
            known=db.execute("SELECT 1 FROM sessions WHERE device_id=? AND id=? AND updated_at<?",
                             (device_id,sid,old["disconnected_at"])).fetchone()
            if not existing and not queued and not known:
                candidates.append(sid)
        if candidates:
            batch_id=uuid.uuid4().hex
            db.execute("""INSERT INTO away_batches VALUES(?,?,?,?,?,?,?)""",
                (batch_id,device_id,old["disconnected_at"],old["returned_at"],observed_at,
                 "collected_after_reconnect",json.dumps({"source":"complete_idle_inventory"})))
            db.executemany("""INSERT OR IGNORE INTO away_members
                (device_id,session_id,batch_id,fingerprint) VALUES(?,?,?,?)""",
                [(device_id,sid,batch_id,json.dumps(next(item for item in items if str(item["id"])==sid),sort_keys=True))
                 for sid in candidates])
    # A confirmed return with no new IDs is deliberately consumed too: later
    # online recordings must never inherit an earlier gap.
    db.execute("""INSERT INTO away_devices(device_id,baseline,baseline_at) VALUES(?,?,?)
        ON CONFLICT(device_id) DO UPDATE SET baseline=excluded.baseline,
        baseline_at=excluded.baseline_at,disconnected_at=NULL,returned_at=NULL""",
        (device_id,json.dumps(sorted(ids)),observed_at))
    return batch_id


def bind_import(db, data):
    # Membership binds once to the first verified audio revision. Reusing a
    # device session ID with changed audio cannot inherit that revision's tag.
    if data.get("metadata",{}).get("verification_error"):
        return
    if data.get("metadata",{}).get("device_inventory_verified") is not True:
        return
    db.execute("""UPDATE away_members SET recording_id=?,digest=?
        WHERE device_id=? AND session_id=? AND recording_id IS NULL
        AND fingerprint=(SELECT fingerprint FROM sessions WHERE id=? AND device_id=?)""",
        (data["id"],data["digest"],data["device_id"],data["session_id"],data["session_id"],data["device_id"]))


def plan_backfill(db, disconnected_event, connected_event, expected_count):
    """Strict, operator-requested reconstruction of a known first-sync cohort.

    This is never run automatically during migration. Old data has no persisted
    inventory receipt; explicit event IDs and an independently checked exact
    count are required instead of guessing from device session timestamps.
    """
    if not 1<=expected_count<=500:
        raise ValueError("Expected cohort size must be between 1 and 500")
    gap=db.execute("SELECT * FROM events WHERE id=?",(disconnected_event,)).fetchone()
    returned=db.execute("SELECT * FROM events WHERE id=?",(connected_event,)).fetchone()
    if not gap or not returned or gap["event"]!="device.disconnected" or returned["event"]!="device.connected":
        raise ValueError("Explicit device disconnect and return events are required")
    before,after=json.loads(gap["payload"]),json.loads(returned["payload"])
    device=before.get("device_id")
    seen=before.get("last_seen")
    if (not device or device!=after.get("device_id") or not isinstance(seen,(int,float))
        or isinstance(seen,bool) or not math.isfinite(seen)
        or not seen<=gap["created_at"]<returned["created_at"]
        or not disconnected_event<connected_event):
        raise ValueError("Device identity or observed gap evidence does not match")
    intervening=db.execute("""SELECT 1 FROM events WHERE id>? AND id<?
        AND event IN ('device.connected','device.disconnected')""",
        (disconnected_event,connected_event)).fetchone()
    if intervening:
        raise ValueError("The selected gap is not an adjacent disconnect/return pair")
    if not db.execute("SELECT 1 FROM recordings WHERE device_id=? AND synced_at<?",
                      (device,gap["created_at"])).fetchone():
        raise ValueError("No pre-gap saved library proves an established device")
    next_gap=db.execute("""SELECT min(created_at) FROM events
        WHERE id>? AND event='device.disconnected'""",(connected_event,)).fetchone()[0]
    stop=min(returned["created_at"]+120,next_gap or float("inf"))
    jobs=db.execute("""SELECT * FROM jobs WHERE kind='sync' AND created_at>=? AND created_at<?
        ORDER BY created_at,id""",(returned["created_at"],stop)).fetchall()
    if not jobs:
        raise ValueError("No first return sync cohort found")
    first=jobs[0]["created_at"]
    cohort=[j for j in jobs if j["created_at"]<=first+2]
    if len(cohort)!=expected_count or len({j["session_id"] for j in cohort})!=expected_count:
        raise ValueError("First sync cohort count does not match the explicit expected count")
    if any(first+2<j["created_at"]<first+30 for j in jobs):
        raise ValueError("Nearby sync jobs make the first cohort boundary ambiguous")
    members=[]
    for job in cohort:
        sid=job["session_id"]
        if db.execute("SELECT 1 FROM jobs WHERE kind='sync' AND session_id=? AND created_at<?",
                      (sid,job["created_at"])).fetchone():
            raise ValueError("A candidate has pre-existing sync work")
        row=db.execute("SELECT * FROM recordings WHERE device_id=? AND session_id=?",(device,sid)).fetchone()
        if not row or job["state"]!="completed" or row["synced_at"]<job["created_at"]:
            raise ValueError("A candidate does not have a completed first import")
        meta=json.loads(row["metadata"])
        if not row["digest"] or meta.get("verification_error") or meta.get("device_inventory_verified") is not True:
            raise ValueError("A candidate audio revision is not verified")
        available=db.execute("""SELECT min(created_at) FROM events WHERE event='recording.available'
            AND json_extract(payload,'$.recording_id')=?""",(row["id"],)).fetchone()[0]
        changed=db.execute("""SELECT 1 FROM events WHERE event='recording.changed'
            AND json_extract(payload,'$.recording_id')=?""",(row["id"],)).fetchone()
        if available is None or abs(available-row["synced_at"])>1 or changed:
            raise ValueError("First-import evidence or original audio revision does not match")
        members.append({"session_id":sid,"recording_id":row["id"],"digest":row["digest"]})
    batch=uuid.uuid5(uuid.NAMESPACE_URL,
        "pinespeak-away:"+device+":"+str(disconnected_event)+":"+str(connected_event)).hex
    return {"batch_id":batch,"device_id":device,"away_started_at":gap["created_at"],
        "returned_at":returned["created_at"],"discovered_at":first,"count":len(members),
        "disconnected_event":disconnected_event,"connected_event":connected_event,"members":members}


def apply_backfill(db, plan):
    """Idempotent metadata-only apply after the caller repeats validation."""
    conflict=db.execute("""SELECT 1 FROM away_members WHERE device_id=? AND session_id IN
        (SELECT value FROM json_each(?)) AND batch_id!=?""",
        (plan["device_id"],json.dumps([x["session_id"] for x in plan["members"]]),plan["batch_id"])).fetchone()
    if conflict:
        raise ValueError("A candidate already belongs to a different reconnect batch")
    db.execute("INSERT OR IGNORE INTO away_batches VALUES(?,?,?,?,?,?,?)",
        (plan["batch_id"],plan["device_id"],plan["away_started_at"],plan["returned_at"],
         plan["discovered_at"],"collected_after_reconnect",json.dumps({
             "source":"explicit_first_sync_cohort","disconnected_event":plan["disconnected_event"],
             "connected_event":plan["connected_event"],"expected_count":plan["count"]})))
    db.executemany("""INSERT OR IGNORE INTO away_members
        (device_id,session_id,batch_id,recording_id,digest) VALUES(?,?,?,?,?)""",
        [(plan["device_id"],x["session_id"],plan["batch_id"],x["recording_id"],x["digest"])
         for x in plan["members"]])
