"""Durable repository and transactional event outbox. Every call owns its connection."""
import json
import math
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from . import archive,board,away as away_metadata
from .session_reference import describe as describe_reference, label_for, normalize as normalize_reference, validate_override

ACTIVE = ("queued", "waiting_for_device", "awaiting_retry", "synchronizing", "preprocessing", "transcribing")
RUNNING = ("synchronizing", "preprocessing", "transcribing")
SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
 id TEXT PRIMARY KEY, device_id TEXT NOT NULL, session_id TEXT NOT NULL,
 path TEXT NOT NULL, digest TEXT NOT NULL, size INTEGER NOT NULL, duration REAL,
 synced_at REAL NOT NULL, device_timestamp TEXT, metadata TEXT NOT NULL DEFAULT '{}',
 machine_text TEXT, edited_text TEXT, model TEXT, language TEXT,
 tags TEXT NOT NULL DEFAULT '[]', favorite INTEGER NOT NULL DEFAULT 0,
 projects TEXT NOT NULL DEFAULT '[]', links TEXT NOT NULL DEFAULT '[]',
 version INTEGER NOT NULL DEFAULT 1, trashed_at REAL, device_deleted_at REAL,
 session_reference_override TEXT, UNIQUE(device_id,session_id));
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, device_id TEXT NOT NULL, metadata TEXT NOT NULL,
 fingerprint TEXT NOT NULL, state TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, recording_id TEXT, session_id TEXT,
 dedupe TEXT NOT NULL UNIQUE, payload TEXT NOT NULL DEFAULT '{}',
 state TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 0,
 attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
 created_at REAL NOT NULL, updated_at REAL NOT NULL, available_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS job_queue ON jobs(state,available_at,priority);
CREATE TABLE IF NOT EXISTS revisions (
 id INTEGER PRIMARY KEY AUTOINCREMENT, recording_id TEXT NOT NULL,
 machine_text TEXT, edited_text TEXT, actor TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL,
 payload TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
 id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL,
 target TEXT, outcome TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS destinations (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
 created_at REAL NOT NULL, last_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries (
 id TEXT PRIMARY KEY, destination_id TEXT NOT NULL, sender TEXT NOT NULL,
 recording_id TEXT, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 created_at REAL NOT NULL, updated_at REAL NOT NULL, claimed_at REAL, acknowledged_at REAL);
CREATE INDEX IF NOT EXISTS delivery_inbox ON deliveries(destination_id,status,created_at);
CREATE TABLE IF NOT EXISTS watch_clips (id TEXT PRIMARY KEY, seconds REAL NOT NULL);
CREATE TABLE IF NOT EXISTS capture_history (
 id TEXT PRIMARY KEY, source TEXT NOT NULL, text TEXT NOT NULL,
 segments TEXT NOT NULL, started_at REAL, created_at REAL NOT NULL,
 saved_at REAL NOT NULL, completion TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS capture_history_saved ON capture_history(saved_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS dictation_traces (
 session_id TEXT PRIMARY KEY,
 recording_id TEXT,
 device_id TEXT NOT NULL DEFAULT 'Clip_B1FB',
 created_at REAL NOT NULL,
 updated_at REAL NOT NULL,
 recording_started_at REAL,
 recording_stopped_at REAL,
 audio_duration_sec REAL,
 audio_bytes INTEGER,
 sync_queued_at REAL,
 sync_started_at REAL,
 sync_completed_at REAL,
 import_completed_at REAL,
 asr_queued_at REAL,
 asr_started_at REAL,
 asr_completed_at REAL,
 asr_winner TEXT,
 asr_local_ms REAL,
 asr_spark_ms REAL,
 asr_chars INTEGER,
 transcript_preview TEXT,
 final_emitted_at REAL,
 client_received_at REAL,
 probe_ms REAL,
 paste_ms REAL,
 delivered_at REAL,
 delivery_mode TEXT,
 client_name TEXT,
 target_app TEXT,
 status TEXT NOT NULL DEFAULT 'recording',
 error TEXT);
CREATE INDEX IF NOT EXISTS dictation_traces_updated ON dictation_traces(updated_at DESC);
PRAGMA user_version=7;
"""

class StoreConflict(ValueError):
    """A library mutation conflicts with active work or a tombstone."""

VOCABULARY_LIMIT = 1000  # words corrected by themselves


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            away_metadata.initialize(db)
            columns={row[1] for row in db.execute("PRAGMA table_info(recordings)")}
            for column in ("trashed_at","device_deleted_at","used_at"):
                if column not in columns:
                    db.execute("ALTER TABLE recordings ADD COLUMN "+column+" REAL")
            if "session_reference_override" not in columns:
                db.execute("ALTER TABLE recordings ADD COLUMN session_reference_override TEXT")
            # Recorded while the Clip's service did not know the pendant's name (see media.UNNAMED).
            db.execute("UPDATE OR IGNORE recordings SET device_id='Clip_B1FB' WHERE device_id='Unknown_Device'")
            cap_columns={row[1] for row in db.execute("PRAGMA table_info(capture_history)")}
            if "tags" not in cap_columns:
                db.execute("ALTER TABLE capture_history ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
            archive.initialize(db, self.history_query())
        from .page_dictation import PageDictation
        self.page_dictation = PageDictation(self)

    def archive(self, db, history_id=None):
        """Keep the permanent record in step, inside the caller's transaction."""
        archive.refresh(db, self.history_query(), history_id)
        self.page_dictation.route(db, history_id)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.create_function("pinespeak_session_reference", 2,
                           lambda text, override: normalize_reference(label_for(text, override)), deterministic=True)
        db.execute("PRAGMA busy_timeout=15000")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def event(db, name, payload):
        db.execute("INSERT INTO events(event,payload,created_at) VALUES(?,?,?)",
                   (name, json.dumps(payload), time.time()))

    def audit(self, actor, action, target="", outcome="accepted"):
        with self.connection() as db:
            db.execute("INSERT INTO audit(actor,action,target,outcome,created_at) VALUES(?,?,?,?,?)",
                       (actor, action, target, outcome, time.time()))

    @staticmethod
    def recording_title(text, session_id, recording_id):
        """Derive readable, distinct titles without rewriting the audio or transcript."""
        clean = re.sub(r"\s+", " ", str(text or "")).strip()
        words = clean.split()
        title = " ".join(words[:8])[:64].rstrip()
        if title and len(title) < len(clean):
            title = title.rstrip(".,;:") + "\u2026"
        title = title or "Recording"
        suffix = str(session_id or recording_id).lstrip("0") or "0"
        return title + " \u00b7 " + suffix

    @staticmethod
    def decode(row, destinations=()):
        if row is None:
            return None
        data = dict(row)
        for key in ("metadata", "tags", "projects", "links", "payload", "away"):
            if key in data:
                data[key] = json.loads(data[key]) if data[key] is not None else None
        if "machine_text" in data:
            data["text"] = data["edited_text"] if data["edited_text"] is not None else data["machine_text"]
            data["title"] = Store.recording_title(data["text"], data.get("session_id"), data["id"])
            data["favorite"] = bool(data["favorite"])
            data["verification_error"] = data["metadata"].get("verification_error")
            data["trashed"] = data.get("trashed_at") is not None
            data["device_deleted"] = data.get("device_deleted_at") is not None
            data["audio_available"] = not bool(data["verification_error"]) and not data["trashed"]
            data["session_reference"], data["body_text"] = describe_reference(
                data["text"], data.pop("session_reference_override", None), destinations)
        return data

    @staticmethod
    def reference_destinations(db):
        return db.execute("SELECT id,name,kind FROM destinations").fetchall()

    def get(self, rid):
        with self.connection() as db:
            row = db.execute("SELECT "+away_metadata.ENTRY_COLUMNS+" FROM recordings WHERE id=?", (rid,)).fetchone()
            return self.decode(row, self.reference_destinations(db))

    def list_entries(self, limit=100, offset=0, q="", project=None, transcripts_only=False, trash="exclude", session_reference=None, away=False):
        clauses, args = ["trashed_at IS NOT NULL AND json_extract(metadata,'$.deleted') IS NULL" if trash=="only" else "trashed_at IS NULL"], []
        if away:
            clauses.append(away_metadata.MATCH)
        if q:
            clauses.append("(coalesce(edited_text,machine_text,'') LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\')")
            term = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [term, term]
        if project:
            clauses.append("EXISTS (SELECT 1 FROM json_each(recordings.projects) WHERE value=?)")
            args.append(project)
        if session_reference is not None:
            clauses.append("pinespeak_session_reference(coalesce(edited_text,machine_text,''),session_reference_override)=?")
            args.append(normalize_reference(session_reference))
        if transcripts_only:
            clauses.append("machine_text IS NOT NULL OR edited_text IS NOT NULL")
        where = " WHERE " + " AND ".join("(" + x + ")" for x in clauses) if clauses else ""
        with self.connection() as db:
            db.execute("BEGIN")
            snapshot_time = time.time()
            total = db.execute("SELECT count(*) FROM recordings" + where, args).fetchone()[0]
            rows = db.execute("SELECT "+away_metadata.ENTRY_COLUMNS+" FROM recordings" + where + " ORDER BY synced_at DESC,id DESC LIMIT ? OFFSET ?",
                              args + [limit, offset]).fetchall()
            destinations = self.reference_destinations(db)
            metadata = away_metadata.metadata(db)
        return {"items": [self.decode(x, destinations) for x in rows], "total": total, "limit": limit,
                "offset": offset, "server_time": snapshot_time, "away_filter_applied":bool(away), **metadata}

    def save_capture(self, capture_id, source, segments, *, complete=True, started_at=None):
        """Retain finalized text only; IDs are independent of private capture leases.

        A quick capture's ordered segment snapshot is retried on each final so a
        transient database error need not lose earlier words. Replayed segment
        IDs are immutable and cannot append the same words twice.
        """
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", capture_id):
            raise ValueError("Invalid capture identifier")
        if source not in ("live_link", "quick_clipboard", "nabu", "watch", "clip"):
            raise ValueError("Invalid capture source")
        if started_at is not None and not math.isfinite(started_at):
            raise ValueError("Invalid capture time")
        incoming = {}
        for segment_id, text in segments:
            if not isinstance(text, str) or not text.strip():
                continue
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", segment_id):
                raise ValueError("Invalid segment identifier")
            incoming.setdefault(segment_id, text)
        if not incoming:
            return None
        now = time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM capture_history WHERE id=?", (capture_id,)).fetchone()
            if old and old["source"] != source:
                raise StoreConflict("Capture source cannot change")
            parts = json.loads(old["segments"]) if old else {}
            vocab_rules = self._read_vocab(db)
            for segment_id, text in incoming.items():
                parts.setdefault(segment_id, self.spell(text, vocab_rules))
            text = self.spell(" ".join(parts.values()), vocab_rules)
            completion = "complete" if complete or (old and old["completion"] == "complete") else "partial"
            changed = not old or old["text"] != text or old["completion"] != completion
            if changed:
                rules = self._read_tags(db)
                old_tags = self._parse_tags_json(old["tags"]) if (old and "tags" in old.keys()) else []
                merged_tags = self.merge_auto_tags(old_tags, text, rules)
                db.execute("""INSERT INTO capture_history(id,source,text,segments,started_at,created_at,saved_at,completion,tags)
                  VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  text=excluded.text,segments=excluded.segments,saved_at=excluded.saved_at,completion=excluded.completion,tags=excluded.tags""",
                  (capture_id,source,text,json.dumps(parts),started_at,now,now,completion,json.dumps(merged_tags)))
                self.event(db,"capture.history_saved",{"history_id":"capture:"+capture_id,
                    "source":source,"completion":completion})
                self.archive(db,"capture:"+capture_id)
        return self.get_history("capture:"+capture_id)

    @staticmethod
    def clean_tags(tags):
        cleaned, seen = [], set()
        for raw in (tags or []):
            if not isinstance(raw, str):
                continue
            tag = re.sub(r"\s+", " ", raw).strip()[:64]
            key = tag.lower()
            if tag and key not in seen:
                seen.add(key)
                cleaned.append(tag)
            if len(cleaned) >= 60:
                break
        return cleaned

    @staticmethod
    def _parse_tags_json(raw):
        if isinstance(raw, list):
            return Store.clean_tags(raw)
        if not raw:
            return []
        try:
            items = json.loads(raw)
            return Store.clean_tags(items) if isinstance(items, list) else []
        except (ValueError, TypeError):
            return []

    @staticmethod
    def _read_tags(db):
        row = db.execute("SELECT value FROM library_metadata WHERE key='saved_search_tags'").fetchone()
        return Store._parse_tags_json(row["value"]) if row else []

    @staticmethod
    def merge_auto_tags(existing_tags, text, rules):
        base = Store.clean_tags(existing_tags)
        if not rules or not text:
            return base
        hay = str(text).lower()
        seen = {t.lower() for t in base}
        for rule in rules:
            key = rule.lower()
            if key not in seen and key in hay:
                seen.add(key)
                base.append(rule)
        return base[:60]

    def _backfill_auto_tags(self, db, rules):
        if not rules:
            return
        for row in db.execute("SELECT id, coalesce(edited_text, machine_text) AS text, tags FROM recordings WHERE trashed_at IS NULL").fetchall():
            if not row["text"]:
                continue
            old = self._parse_tags_json(row["tags"])
            merged = self.merge_auto_tags(old, row["text"], rules)
            if merged != old:
                db.execute("UPDATE recordings SET tags=? WHERE id=?", (json.dumps(merged), row["id"]))
        for row in db.execute("SELECT id, text, coalesce(tags,'[]') AS tags FROM capture_history").fetchall():
            if not row["text"]:
                continue
            old = self._parse_tags_json(row["tags"])
            merged = self.merge_auto_tags(old, row["text"], rules)
            if merged != old:
                db.execute("UPDATE capture_history SET tags=? WHERE id=?", (json.dumps(merged), row["id"]))

    @staticmethod
    def history_row(row, rules=None):
        if row is None:
            return None
        data = dict(row)
        recording = data["kind"] == "recording"
        ready = bool(data["text"] and data["text"].strip())
        suffix = data["session_id"] if recording else data["raw_id"][:8]
        title = Store.recording_title(data["text"],suffix,data["raw_id"])
        stored_tags = Store._parse_tags_json(data.get("tags"))
        eff_tags = Store.merge_auto_tags(stored_tags, (title or "") + " " + (data["text"] or ""), rules or [])
        return {"id":data["id"],"kind":data["kind"],"source":data["source"],
                "title":title,
                "text":data["text"],"saved_at":data["saved_at"],"started_at":data["started_at"],
                "recording_id":data["raw_id"] if recording else None,
                "capture_id":None if recording else data["raw_id"],
                "tags":eff_tags,
                "audio_available":recording and not bool(json.loads(data["metadata"]).get("verification_error")),
                "transcript_ready":ready,"completion":data["completion"],
                "status":"pending" if not ready else "partial" if data["completion"]=="partial" else "ready"}

    @staticmethod
    def history_query():
        return """SELECT 'recording:'||id AS id,id AS raw_id,'recording' AS kind,'clip' AS source,
          coalesce(edited_text,machine_text) AS text,synced_at AS saved_at,NULL AS started_at,
          session_id,metadata,tags,'complete' AS completion FROM recordings WHERE trashed_at IS NULL
          UNION ALL SELECT 'capture:'||id,id,'capture',source,text,saved_at,started_at,
          NULL,'{}',coalesce(tags,'[]'),completion FROM capture_history"""

    def get_tags(self):
        with self.connection() as db:
            return self._read_tags(db)

    @staticmethod
    def _clean_vocab_term(value):
        if not isinstance(value, str):
            return ""
        return re.sub(r"\s+", " ", value).strip()[:80]

    @staticmethod
    def _parse_vocab_json(raw):
        if not raw:
            return []
        try:
            items = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            return []
        if not isinstance(items, list):
            return []
        out, seen = [], set()
        for item in items:
            if not isinstance(item, dict):
                continue
            w = Store._clean_vocab_term(item.get("wrong"))
            r = Store._clean_vocab_term(item.get("right"))
            if not w or not r or w == r:
                continue
            key = w.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"wrong": w, "right": r})
            if len(out) >= VOCABULARY_LIMIT:
                break
        return out

    @staticmethod
    def _read_vocab(db):
        row = db.execute("SELECT value FROM library_metadata WHERE key='vocabulary_corrections'").fetchone()
        return Store._parse_vocab_json(row["value"]) if row else []

    @staticmethod
    def _replace_term(text, wrong, right):
        if not text or not wrong or not right or wrong == right or wrong.lower() not in text.lower():
            return text
        left_b = r"(?<!\w)" if re.match(r"\w", wrong[0]) else ""
        right_b = r"(?!\w)" if re.match(r"\w", wrong[-1]) else ""
        pattern = re.compile(left_b + re.escape(wrong) + right_b, re.IGNORECASE)
        explicit_case = any(ch.isupper() for ch in right)

        inside = right.lower().find(wrong.lower())

        def repl(match):
            matched = match.group(0)
            if inside >= 0 and len(right) > len(wrong):  # "Box" to "Pine Box": right already, not to be done twice
                at = match.start() - inside
                if at >= 0 and text[at:at + len(right)].lower() == right.lower():
                    return matched
            if explicit_case:
                return right
            if matched.isupper() and len(matched) > 1:
                return right.upper()
            # "M-Line" always has its capital; only one that starts a sentence is kept.
            if matched[0].isupper() and not (wrong[0].isupper() and re.search(r"[^\s.!?:]\s*$", text[:match.start()])):
                return right[0].upper() + right[1:]
            return right

        return pattern.sub(repl, text)

    @classmethod
    def apply_vocabulary(cls, text, rules=None):
        if not isinstance(text, str) or not text:
            return text
        if not rules:
            return text
        ordered = sorted(rules, key=lambda r: len(r.get("wrong", "")), reverse=True)
        out = text
        for rule in ordered:
            out = cls._replace_term(out, rule.get("wrong", ""), rule.get("right", ""))
        return out

    @classmethod
    def spell(cls, text, rules):
        """What was heard, with the corrected words and the products' names written right."""
        from . import names
        return names.right(cls.apply_vocabulary(text, rules), rules)

    def apply_saved_vocabulary(self, text):
        if not isinstance(text, str) or not text:
            return text
        with self.connection() as db:
            rules = self._read_vocab(db)
        return self.spell(text, rules)

    def get_vocabulary(self):
        with self.connection() as db:
            return self._read_vocab(db)

    def vocabulary_prompt(self):
        rules = self.get_vocabulary()
        if not rules:
            return ""
        terms, seen, total = [], set(), 0
        for rule in rules:
            term = rule.get("right", "").strip()
            key = term.lower()
            if not term or key in seen:
                continue
            if total + len(term) + 2 > 220:
                break
            seen.add(key)
            terms.append(term)
            total += len(term) + 2
        return ", ".join(terms)

    def add_vocabulary_correction(self, wrong, right, *, history_id=None, update_history=True, actor="user"):
        w = self._clean_vocab_term(wrong)
        r = self._clean_vocab_term(right)
        if not w or not r:
            raise ValueError("Both original and corrected words are required")
        if w == r:
            raise ValueError("Corrected word must differ from original")
        if history_id is not None and not re.fullmatch(r"(?:recording|capture):[A-Za-z0-9_-]{1,80}", history_id):
            raise ValueError("Invalid history identifier")
        now = time.time()
        updated_count = 0
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = self._read_vocab(db)
            next_rules = [item for item in existing if item["wrong"].lower() != w.lower()]
            next_rules.insert(0, {"wrong": w, "right": r})
            next_rules = next_rules[:VOCABULARY_LIMIT]
            db.execute(
                "INSERT INTO library_metadata(key,value) VALUES('vocabulary_corrections',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(next_rules),),
            )
            tag_rules = self._read_tags(db)
            single_rule = [{"wrong": w, "right": r}]
            target_kind, target_raw = history_id.split(":", 1) if history_id else (None, None)

            # Update recordings (either all matching entries or just the targeted entry)
            rec_rows = (
                db.execute("SELECT id, machine_text, edited_text, tags FROM recordings WHERE trashed_at IS NULL").fetchall()
                if update_history
                else (
                    db.execute("SELECT id, machine_text, edited_text, tags FROM recordings WHERE id=? AND trashed_at IS NULL", (target_raw,)).fetchall()
                    if target_kind == "recording"
                    else []
                )
            )
            for row in rec_rows:
                cur_text = row["edited_text"] if row["edited_text"] is not None else row["machine_text"]
                if not cur_text:
                    continue
                new_text = self.apply_vocabulary(cur_text, single_rule)
                if new_text != cur_text:
                    old_tags = self._parse_tags_json(row["tags"])
                    merged_tags = self.merge_auto_tags(old_tags, new_text, tag_rules)
                    db.execute(
                        "INSERT INTO revisions(recording_id,machine_text,edited_text,actor,created_at) VALUES(?,?,?,?,?)",
                        (row["id"], row["machine_text"], row["edited_text"], actor, now),
                    )
                    db.execute(
                        "UPDATE recordings SET edited_text=?, tags=?, version=version+1 WHERE id=?",
                        (new_text, json.dumps(merged_tags), row["id"]),
                    )
                    updated_count += 1

            # Update capture_history (Nabu, Live Link, Quick clipboard)
            cap_rows = (
                db.execute("SELECT id, text, segments, coalesce(tags,'[]') AS tags FROM capture_history").fetchall()
                if update_history
                else (
                    db.execute("SELECT id, text, segments, coalesce(tags,'[]') AS tags FROM capture_history WHERE id=?", (target_raw,)).fetchall()
                    if target_kind == "capture"
                    else []
                )
            )
            for row in cap_rows:
                cur_text = row["text"] or ""
                if not cur_text:
                    continue
                new_text = self.apply_vocabulary(cur_text, single_rule)
                if new_text != cur_text:
                    try:
                        segs = json.loads(row["segments"]) if row["segments"] else {}
                        if isinstance(segs, dict):
                            segs = {k: self.apply_vocabulary(v, single_rule) for k, v in segs.items()}
                    except (ValueError, TypeError):
                        segs = {}
                    old_tags = self._parse_tags_json(row["tags"])
                    merged_tags = self.merge_auto_tags(old_tags, new_text, tag_rules)
                    db.execute(
                        "UPDATE capture_history SET text=?, segments=?, tags=? WHERE id=?",
                        (new_text, json.dumps(segs), json.dumps(merged_tags), row["id"]),
                    )
                    updated_count += 1

            self.archive(db)
            self.event(
                db,
                "vocabulary.updated",
                {"wrong": w, "right": r, "updated_count": updated_count, "actor": actor},
            )
        entry = self.get_history(history_id) if history_id else None
        return {
            "ok": True,
            "rule": {"wrong": w, "right": r},
            "rules": next_rules,
            "updated_count": updated_count,
            "entry": entry,
        }

    def delete_vocabulary_correction(self, wrong):
        key = self._clean_vocab_term(wrong).lower()
        if not key:
            raise ValueError("Correction key is required")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = self._read_vocab(db)
            next_rules = [item for item in existing if item["wrong"].lower() != key]
            db.execute(
                "INSERT INTO library_metadata(key,value) VALUES('vocabulary_corrections',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(next_rules),),
            )
        return {"ok": True, "rules": next_rules}

    def set_tags(self, tags):
        cleaned = self.clean_tags(tags)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO library_metadata(key,value) VALUES('saved_search_tags',?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(cleaned),))
            self._backfill_auto_tags(db, cleaned)
            self.archive(db)
        return cleaned

    def set_history_tags(self, history_id, tags, add_to_rules=True):
        if not re.fullmatch(r"(?:recording|capture):[A-Za-z0-9_-]{1,80}", history_id):
            raise ValueError("Invalid history identifier")
        kind, item_id = history_id.split(":", 1)
        cleaned = self.clean_tags(tags)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if kind == "recording":
                row = db.execute("SELECT id FROM recordings WHERE id=? AND trashed_at IS NULL", (item_id,)).fetchone()
                if row is None:
                    raise KeyError("History entry not found")
                db.execute("UPDATE recordings SET tags=?,version=version+1 WHERE id=?", (json.dumps(cleaned), item_id))
            else:
                row = db.execute("SELECT id FROM capture_history WHERE id=?", (item_id,)).fetchone()
                if row is None:
                    raise KeyError("History entry not found")
                db.execute("UPDATE capture_history SET tags=? WHERE id=?", (json.dumps(cleaned), item_id))
            saved = self._read_tags(db)
            if add_to_rules and cleaned:
                next_rules = self.clean_tags(saved + cleaned)
                if next_rules != saved:
                    db.execute("INSERT INTO library_metadata(key,value) VALUES('saved_search_tags',?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(next_rules),))
                    self._backfill_auto_tags(db, next_rules)
                    saved = next_rules
            self.archive(db)
        entry = self.get_history(history_id)
        return {"id": history_id, "tags": entry["tags"] if entry else cleaned, "saved_tags": saved}

    def list_history(self, limit=100, offset=0, q="", include_commands=False):
        clauses, args = [], []
        if not include_commands:
            # Radio commands live under Commands (command_runs), not general prompt history.
            clauses.append(
                "NOT EXISTS(SELECT 1 FROM command_runs r "
                "WHERE r.prompt_id=history.id AND r.state!='late' "
                "AND r.target IN ('radio','djs','manager','callin','repair'))"
            )
        if q:
            term = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            clauses.append("(coalesce(text,'') LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\')")
            args = [term, term]
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        query = "WITH history AS (" + self.history_query() + ") "
        with self.connection() as db:
            # A read transaction keeps the count and page on the same snapshot.
            db.execute("BEGIN")
            rules = self._read_tags(db)
            total = db.execute(query+"SELECT count(*) FROM history"+where,args).fetchone()[0]
            rows = db.execute(query+"SELECT * FROM history"+where+" ORDER BY saved_at DESC,id DESC LIMIT ? OFFSET ?",
                              args+[limit,offset]).fetchall()
        return {"items":[self.history_row(row, rules) for row in rows],"total":total,"limit":limit,"offset":offset}

    def get_history(self, history_id):
        if not re.fullmatch(r"(?:recording|capture):[A-Za-z0-9_-]{1,80}", history_id):
            raise ValueError("Invalid history identifier")
        with self.connection() as db:
            rules = self._read_tags(db)
            row = db.execute("WITH history AS ("+self.history_query()+") SELECT * FROM history WHERE id=?",
                             (history_id,)).fetchone()
        return self.history_row(row, rules)

    def delete_history(self, history_id, actor, data_dir=None, recordings_dir=None, page=False):
        """Delete one entry for good: its words, its recording and, with page=True, its notebook page.

        A recording leaves an empty marker behind, so that the pendant cannot sync it back.
        "files_left" is true when the audio files are still on disk; clean_deleted() tries them again."""
        if not re.fullmatch(r"(?:recording|capture):[A-Za-z0-9_-]{1,80}" + (r"|note:[A-Za-z0-9_-]{1,80}" if page else ""), history_id):
            raise ValueError("Invalid history identifier")
        kind, item_id = history_id.split(":", 1)
        now = time.time()
        result = {"deleted": True, "id": history_id, "kind": kind}
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            file = archive.library_file(db, history_id) if page else None
            row = None
            if kind == "capture":
                row = db.execute("DELETE FROM capture_history WHERE id=? RETURNING id", (item_id,)).fetchone()
                if row and db.execute("DELETE FROM watch_clips WHERE id=? RETURNING id", (item_id,)).fetchone() and data_dir:
                    (Path(data_dir) / "watch" / (item_id + ".wav")).unlink(missing_ok=True)
                if row:
                    self.event(db, "capture.deleted", {"capture_id": item_id, "actor": actor})
            elif kind == "recording":
                row = db.execute("SELECT * FROM recordings WHERE id=?", (item_id,)).fetchone()
                if row:
                    sid = row["session_id"]
                    if (db.execute("SELECT 1 FROM jobs WHERE (recording_id=? OR session_id=?) AND state IN (" + ",".join("?" for _ in RUNNING) + ")",
                                   (item_id, sid, *RUNNING)).fetchone()
                            or db.execute("SELECT 1 FROM sessions WHERE id=? AND state='deleting'", (sid,)).fetchone()):
                        raise StoreConflict("This recording is still being worked on; try again in a moment")
                    for job in db.execute("SELECT id FROM jobs WHERE (recording_id=? OR session_id=?) AND state IN ('queued','awaiting_retry','waiting_for_device')",
                                          (item_id, sid)).fetchall():
                        db.execute("UPDATE jobs SET state='cancelled',error='Recording deleted',updated_at=? WHERE id=?", (now, job["id"]))
                        self.event(db, "job.cancelled", {"job_id": job["id"], "reason": "recording_deleted"})
                    db.execute("UPDATE recordings SET trashed_at=coalesce(trashed_at,?),machine_text=NULL,edited_text=NULL,tags='[]',projects='[]',links='[]',"
                               "metadata=?,version=version+1 WHERE id=?", (now, json.dumps({"deleted": True, "files_left": True}), item_id))
                    db.execute("DELETE FROM revisions WHERE recording_id=?", (item_id,))
                    db.execute("UPDATE dictation_traces SET transcript_preview=NULL WHERE recording_id=? OR session_id=?", (item_id, sid))
                    self.event(db, "recording.deleted", {"recording_id": item_id, "actor": actor})
                    result.update(recording_id=item_id, session_id=sid)
            unused = board.remove_page(db, history_id) if page else []
            gone = page and archive.delete(db, history_id)
            if not row and not gone:
                raise KeyError(history_id)
            if page and kind != "note":
                db.execute("INSERT INTO prompt_erased(id,file,erased_at) VALUES(?,?,?)", (history_id, json.dumps(file) if file else None, now))
        if data_dir:
            board.discard(Path(data_dir) / "board", unused)
        if row and kind == "recording":
            result["files_left"] = item_id in self.clean_deleted(data_dir, recordings_dir, item_id)
        return result

    def clean_deleted(self, data_dir, recordings_dir, only=None):
        """Remove the files of deleted recordings. Returns the ones whose files could not be removed."""
        with self.connection() as db:
            rows = db.execute("SELECT id,session_id,path FROM recordings WHERE json_extract(metadata,'$.deleted') "
                              "AND json_extract(metadata,'$.files_left')" + (" AND id=?" if only else ""), (only,) if only else ()).fetchall()
        left = []
        for row in rows:
            try:
                if not recordings_dir or not data_dir:
                    raise OSError("folders are not known")
                # The Clip service keeps a folder per recording: <device>/<session>/ with the .ogg and its raw pieces.
                root, audio = Path(recordings_dir).resolve(), Path(row["path"]).resolve()
                if audio.is_relative_to(root):
                    if audio.parent.name == row["session_id"] and len(audio.relative_to(root).parts) == 3:
                        if audio.parent.is_dir():
                            shutil.rmtree(audio.parent)
                    else:
                        audio.unlink(missing_ok=True)
                words = Path(data_dir).resolve() / "transcripts" / row["id"]
                if words.is_dir():
                    shutil.rmtree(words)
            except OSError:
                left.append(row["id"])
                continue
            with self.connection() as db:
                db.execute("UPDATE recordings SET metadata=? WHERE id=?", (json.dumps({"deleted": True}), row["id"]))
        return left

    def index(self, data, transcript=None):
        now = time.time()
        with self.connection() as db:
            old = db.execute("SELECT * FROM recordings WHERE id=?", (data["id"],)).fetchone()
            if old is not None and old["trashed_at"] is not None:
                return False
            changed = old is not None and old["digest"] != data["digest"]
            if old is None:
                db.execute("""INSERT INTO recordings(id,device_id,session_id,path,digest,size,duration,
                  synced_at,device_timestamp,metadata) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                  tuple(data.get(k) for k in ("id","device_id","session_id","path","digest","size","duration")) +
                  (now, data.get("device_timestamp"), json.dumps(data["metadata"])))
                self.event(db, "recording.available", {"recording_id": data["id"], "session_id": data["session_id"]})
            elif changed:
                db.execute("INSERT INTO revisions(recording_id,machine_text,edited_text,actor,created_at) VALUES(?,?,?,?,?)",
                           (data["id"], old["machine_text"], old["edited_text"], "audio_changed", now))
                db.execute("""UPDATE recordings SET path=?,digest=?,size=?,duration=?,metadata=?,
                   machine_text=NULL,model=NULL,version=version+1 WHERE id=?""",
                   (data["path"],data["digest"],data["size"],data["duration"],json.dumps(data["metadata"]),data["id"]))
                self.event(db, "recording.changed", {"recording_id":data["id"]})
            if old is None:
                away_metadata.bind_import(db,data)
            # Legacy output is adopted only on first index. It cannot overwrite a newer audio revision.
            if old is None and transcript is not None:
                db.execute("UPDATE recordings SET machine_text=?,model=?,language=? WHERE id=?",
                           (transcript["text"], "legacy-whisper", transcript.get("language"), data["id"]))
                self.event(db, "transcript.imported", {"entry_id": data["id"], "source": "legacy"})
                self.archive(db, "recording:" + data["id"])
        return old is None or changed

    def verification(self, sid, error=None):
        with self.connection() as db:
            rows=db.execute("SELECT id,metadata FROM recordings WHERE session_id=?",(sid,)).fetchall()
            for row in rows:
                metadata=json.loads(row["metadata"])
                before=dict(metadata)
                if error:
                    metadata["verification_error"]=str(error)[:500]
                    metadata["device_inventory_verified"]=False
                else:
                    metadata.pop("verification_error",None)
                    metadata["device_inventory_verified"]=True
                if not error:
                    current=db.execute("SELECT * FROM recordings WHERE id=?",(row["id"],)).fetchone()
                    away_metadata.bind_import(db,{**dict(current),"metadata":metadata})
                if metadata!=before:
                    db.execute("UPDATE recordings SET metadata=? WHERE id=?",(json.dumps(metadata),row["id"]))
                    self.event(db,"recording.verification",{"recording_id":row["id"],"error":error})
            if error:
                db.execute("UPDATE sessions SET state='incomplete',updated_at=? WHERE id=?",(time.time(),sid))

    def edit(self, rid, changes, actor):
        allowed = {"edited_text", "tags", "favorite", "projects", "links"}
        updates = {k:v for k,v in changes.items() if k in allowed}
        if "session_reference" in changes:
            updates["session_reference_override"] = validate_override(changes["session_reference"])
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM recordings WHERE id=?", (rid,)).fetchone()
            if old is None:
                raise KeyError(rid)
            if old["trashed_at"] is not None:
                raise StoreConflict("Restore this recording before editing it")
            db.execute("INSERT INTO revisions(recording_id,machine_text,edited_text,actor,created_at) VALUES(?,?,?,?,?)",
                       (rid,old["machine_text"],old["edited_text"],actor,time.time()))
            if updates:
                vals = [json.dumps(v) if k in ("tags","projects","links") else v for k,v in updates.items()]
                db.execute("UPDATE recordings SET " + ",".join(k+"=?" for k in updates) +
                           ",version=version+1 WHERE id=?", vals+[rid])
            self.archive(db,"recording:"+rid)
            self.event(db,"entry.updated",{"entry_id":rid,"actor":actor})
        return self.get(rid)

    def is_trashed_session(self,sid):
        with self.connection() as db:
            return bool(db.execute("SELECT 1 FROM recordings WHERE session_id=? AND trashed_at IS NOT NULL",(sid,)).fetchone())

    @staticmethod
    def assert_work_allowed(db,recording_id=None,session_id=None,kind=None):
        if recording_id:
            row=db.execute("SELECT trashed_at FROM recordings WHERE id=?",(recording_id,)).fetchone()
            if row and row["trashed_at"] is not None:
                raise StoreConflict("Restore this recording before queuing work")
        if session_id:
            if db.execute("SELECT 1 FROM recordings WHERE session_id=? AND trashed_at IS NOT NULL",(session_id,)).fetchone():
                raise StoreConflict("Restore this recording before synchronizing it")
            row=db.execute("SELECT state FROM sessions WHERE id=?",(session_id,)).fetchone()
            if kind=="sync" and row and row["state"] in ("deleting","device_deleted","delete_unconfirmed"):
                raise StoreConflict("This device session is being deleted or was deleted")

    def trash(self,rid,actor,restore=False):
        now=time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM recordings WHERE id=?",(rid,)).fetchone()
            if row is None:raise KeyError(rid)
            if restore:
                if row["trashed_at"] is None:return self.decode(row)
                if json.loads(row["metadata"]).get("deleted"):raise StoreConflict("This recording was deleted for good")
            elif row["trashed_at"] is not None:
                return self.decode(row)
            active=db.execute("SELECT 1 FROM jobs WHERE (recording_id=? OR session_id=?) AND state IN ("+
                ",".join("?" for _ in RUNNING)+")",(rid,row["session_id"],*RUNNING)).fetchone()
            deleting=db.execute("SELECT 1 FROM sessions WHERE id=? AND state='deleting'",(row["session_id"],)).fetchone()
            if active or deleting:
                raise StoreConflict("Recording has active work; wait for it to finish")
            if not restore:
                queued=db.execute("SELECT id FROM jobs WHERE (recording_id=? OR session_id=?) AND state IN ('queued','awaiting_retry','waiting_for_device')",
                    (rid,row["session_id"])).fetchall()
                for job in queued:
                    db.execute("UPDATE jobs SET state='cancelled',error='Recording moved to Trash',updated_at=? WHERE id=?",(now,job["id"]))
                    self.event(db,"job.cancelled",{"job_id":job["id"],"reason":"recording_trashed"})
            db.execute("UPDATE recordings SET trashed_at=?,version=version+1 WHERE id=?",(None if restore else now,rid))
            self.event(db,"recording.restored" if restore else "recording.trashed",{"recording_id":rid,"actor":actor})
            return self.decode(db.execute("SELECT * FROM recordings WHERE id=?",(rid,)).fetchone())

    USED_DELIVERIES=("inserted","clipboard","clipboard_fallback","rtc_inserted","nabu_inserted","nabu_clipboard_fallback")

    def mark_used(self,rid):
        """Remember that the user pasted or copied this recording's words."""
        with self.connection() as db:
            return db.execute("UPDATE recordings SET used_at=? WHERE id=?",(time.time(),rid)).rowcount>0

    def unfinished_recordings(self,since):
        """Recordings whose start was seen, but that never came into the library: (session, when it stopped)."""
        with self.connection() as db:
            return [tuple(row) for row in db.execute("""SELECT t.session_id,t.recording_stopped_at FROM dictation_traces t
                WHERE t.recording_started_at>=? AND t.recording_id IS NULL AND t.status IN ('recording','syncing')
                  AND length(t.session_id)=14 AND t.session_id NOT GLOB '*[^0-9]*'
                  AND NOT EXISTS (SELECT 1 FROM recordings r WHERE r.session_id=t.session_id)
                  AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.id=t.session_id AND s.state!='discovered')
                  AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.session_id=t.session_id AND j.kind='sync'
                    AND j.state IN ("""+",".join("?" for _ in ACTIVE)+"""))
                ORDER BY t.recording_started_at DESC LIMIT 20""",(since,*ACTIVE))]

    def offload_candidates(self,cutoff):
        """Saved, transcribed recordings last used before cutoff and still on the Clip."""
        marks=",".join("?" for _ in self.USED_DELIVERIES)
        active=",".join("?" for _ in ACTIVE)
        with self.connection() as db:
            return [row[0] for row in db.execute("""SELECT session_id FROM (
                SELECT r.session_id, max(coalesce(r.used_at,0),coalesce((SELECT t.delivered_at FROM dictation_traces t
                  WHERE t.session_id=r.session_id AND t.delivery_mode IN ("""+marks+""")),0)) AS used
                FROM recordings r JOIN sessions s ON s.id=r.session_id
                WHERE s.state='complete' AND r.trashed_at IS NULL AND r.device_deleted_at IS NULL
                  AND trim(coalesce(r.edited_text,r.machine_text,''))!=''
                  AND NOT EXISTS (SELECT 1 FROM jobs j WHERE (j.session_id=r.session_id OR j.recording_id=r.id)
                    AND j.state IN ("""+active+"""))
                ) WHERE used>0 AND used<=? ORDER BY used""",(*self.USED_DELIVERIES,*ACTIVE,cutoff))]

    def begin_device_delete(self,sid):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM sessions WHERE id=?",(sid,)).fetchone()
            if row is None:raise KeyError(sid)
            if row["state"]=="deleting":raise StoreConflict("Device deletion is already active")
            if row["state"] not in ("complete","device_deleted","delete_unconfirmed"):
                raise StoreConflict("Synchronize and verify this session before deleting its device copy")
            if not db.execute("SELECT 1 FROM recordings WHERE session_id=? AND trashed_at IS NULL",(sid,)).fetchone():
                raise StoreConflict("Restore the saved recording before deleting its device copy")
            active=db.execute("SELECT 1 FROM jobs WHERE session_id=? AND kind='sync' AND state IN ("+
                ",".join("?" for _ in ACTIVE)+")",(sid,*ACTIVE)).fetchone()
            if active:raise StoreConflict("Session has active synchronization; finish or cancel it first")
            db.execute("UPDATE sessions SET state='deleting',updated_at=? WHERE id=?",(time.time(),sid))
            return row["state"]

    def finish_device_delete(self,sid,actor,previous,success,uncertain=False):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now=time.time()
            db.execute("UPDATE sessions SET state=?,updated_at=? WHERE id=?",
                ("device_deleted" if success else "delete_unconfirmed" if uncertain else previous,now,sid))
            if success:
                db.execute("UPDATE recordings SET device_deleted_at=coalesce(device_deleted_at,?),version=version+1 WHERE session_id=?",(now,sid))
            self.event(db,"device.session_deleted" if success else "device.delete_unconfirmed",{"session_id":sid,"actor":actor,"local_preserved":True})

    def reconcile_device_deletions(self,inventory):
        # Reconcile uncertain outcomes by reading complete inventory, never by
        # replaying a destructive command.
        present={str(item["id"]) for item in inventory}
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows=db.execute("SELECT id FROM sessions WHERE state='delete_unconfirmed'").fetchall()
            now=time.time()
            for row in rows:
                absent=row["id"] not in present
                db.execute("UPDATE sessions SET state=?,updated_at=? WHERE id=?",
                    ("device_deleted" if absent else "complete",now,row["id"]))
                if absent:
                    db.execute("UPDATE recordings SET device_deleted_at=coalesce(device_deleted_at,?),version=version+1 WHERE session_id=?",(now,row["id"]))
                self.event(db,"device.delete_reconciled",{"session_id":row["id"],"device_deleted":absent,"local_preserved":True})

    def enqueue(self, kind, dedupe, recording_id=None, session_id=None, payload=None, priority=0):
        now = time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self.assert_work_allowed(db,recording_id,session_id,kind)
            if session_id:
                active=db.execute("SELECT * FROM jobs WHERE session_id=? AND kind=? AND state IN ("+
                    ",".join("?" for _ in ACTIVE)+")",(session_id,kind,*ACTIVE)).fetchone()
                if active:
                    return self.decode(active)
            if kind=="discover":
                active=db.execute("SELECT * FROM jobs WHERE kind='discover' AND state IN ("+
                    ",".join("?" for _ in ACTIVE)+")",ACTIVE).fetchone()
                if active:
                    if active["state"] in ("queued","awaiting_retry") and priority>active["priority"]:
                        next_payload=json.dumps(payload) if payload else active["payload"]
                        db.execute("UPDATE jobs SET priority=?,available_at=?,updated_at=?,payload=? WHERE id=?",
                                   (priority,now,now,next_payload,active["id"]))
                        return self.decode(db.execute("SELECT * FROM jobs WHERE id=?",(active["id"],)).fetchone())
                    return self.decode(active)
            if recording_id:
                active=db.execute("SELECT * FROM jobs WHERE recording_id=? AND kind=? AND state IN ("+
                    ",".join("?" for _ in ACTIVE)+")",(recording_id,kind,*ACTIVE)).fetchone()
                if active:
                    return self.decode(active)
            row = db.execute("SELECT * FROM jobs WHERE dedupe=?", (dedupe,)).fetchone()
            if row:
                return self.decode(row)
            jid=uuid.uuid4().hex
            db.execute("""INSERT INTO jobs(id,kind,dedupe,recording_id,session_id,payload,state,priority,
                 created_at,updated_at,available_at) VALUES(?,?,?,?,?,?,'queued',?,?,?,?)""",
                 (jid,kind,dedupe,recording_id,session_id,json.dumps(payload or {}),priority,now,now,now))
            self.event(db,"job.queued",{"job_id":jid,"kind":kind})
        return self.job(jid)

    def job(self, jid):
        with self.connection() as db:
            return self.decode(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone())

    def jobs(self, limit=100, offset=0):
        with self.connection() as db:
            rows=db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",(limit,offset)).fetchall()
            total=db.execute("SELECT count(*) FROM jobs").fetchone()[0]
        return {"items":[self.decode(r) for r in rows],"total":total}

    def recover(self):
        # Called only after obtaining the exclusive process lock.
        with self.connection() as db:
            pending=db.execute("SELECT id FROM sessions WHERE state='deleting'").fetchall()
            for row in pending:
                db.execute("UPDATE sessions SET state='delete_unconfirmed',updated_at=? WHERE id=?",(time.time(),row["id"]))
                self.event(db,"device.delete_unconfirmed",{"session_id":row["id"],"reason":"service_restarted","local_preserved":True})
            rows=db.execute("SELECT id FROM jobs WHERE state IN ('synchronizing','preprocessing','transcribing')").fetchall()
            for row in rows:
                db.execute("UPDATE jobs SET state='queued',available_at=?,updated_at=?,error=? WHERE id=?",
                           (time.time(),time.time(),"Recovered after service restart",row["id"]))
                self.event(db,"job.recovered",{"job_id":row["id"]})

    def has_urgent_device_job(self):
        with self.connection() as db:
            return db.execute(
                "SELECT 1 FROM jobs WHERE kind IN ('sync','discover') AND priority>=10 "
                "AND state IN ('queued','awaiting_retry') AND available_at<=? LIMIT 1",
                (time.time(),),
            ).fetchone() is not None

    def claim(self, device_ready=True, kind=None, min_priority=None):
        if kind not in (None,"device","transcribe"):
            raise ValueError("Unknown worker queue")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT * FROM jobs WHERE state IN ('queued','awaiting_retry') AND available_at<=?
                  AND (? OR kind='transcribe')
                  AND (? IS NULL OR (?='transcribe' AND kind='transcribe') OR (?='device' AND kind IN ('sync','discover')))
                  AND (? IS NULL OR priority>=?)
                  AND NOT EXISTS (SELECT 1 FROM recordings r WHERE r.trashed_at IS NOT NULL
                    AND (r.id=jobs.recording_id OR r.session_id=jobs.session_id))
                  AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.id=jobs.session_id
                    AND s.state IN ('deleting','device_deleted','delete_unconfirmed') AND jobs.kind='sync')
                  AND NOT EXISTS (SELECT 1 FROM jobs other LEFT JOIN recordings source ON source.id=other.recording_id
                    WHERE other.id!=jobs.id AND other.state IN ('synchronizing','preprocessing','transcribing')
                      AND ((jobs.recording_id IS NOT NULL AND other.recording_id=jobs.recording_id)
                        OR (jobs.session_id IS NOT NULL AND coalesce(other.session_id,source.session_id)=jobs.session_id)
                        OR (other.session_id IS NOT NULL AND other.session_id=
                          (SELECT session_id FROM recordings WHERE id=jobs.recording_id))))
                  ORDER BY priority DESC,created_at LIMIT 1""",(time.time(),device_ready,kind,kind,kind,min_priority,min_priority)).fetchone()
            if row is None:
                return None
            state="preprocessing" if row["kind"]=="transcribe" else "synchronizing"
            db.execute("UPDATE jobs SET state=?,attempts=attempts+1,updated_at=? WHERE id=?",(state,time.time(),row["id"]))
            self.event(db,"job."+state,{"job_id":row["id"]})
        return self.job(row["id"])

    def wait_for_device(self, jid=None, error="Clip is out of range; waiting for it to return", refund_attempt=False):
        """Pause device work without spending the transfer retry budget."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if jid:
                rows=db.execute("""SELECT id,state FROM jobs WHERE id=? AND kind IN ('sync','discover')
                    AND state IN ('queued','awaiting_retry','synchronizing')""",(jid,)).fetchall()
            else:
                rows=db.execute("""SELECT id,state FROM jobs WHERE kind IN ('sync','discover')
                    AND state IN ('queued','awaiting_retry')""").fetchall()
            for row in rows:
                refund=int(refund_attempt and row["state"]=="synchronizing")
                db.execute("""UPDATE jobs SET state='waiting_for_device',error=?,updated_at=?,
                    attempts=max(0,attempts-?) WHERE id=?""",(error,time.time(),refund,row["id"]))
                self.event(db,"job.waiting_for_device",{"job_id":row["id"],"error":error})
            return len(rows)

    def resume_device_jobs(self):
        """Only suspended device work resumes; cancellations and source failures stay final."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows=db.execute("""SELECT id FROM jobs WHERE kind IN ('sync','discover')
                AND state='waiting_for_device'""").fetchall()
            for row in rows:
                db.execute("""UPDATE jobs SET state='queued',error=NULL,available_at=?,updated_at=?
                    WHERE id=?""",(time.time(),time.time(),row["id"]))
                self.event(db,"job.resumed",{"job_id":row["id"],"reason":"device_returned"})
            return len(rows)

    def transition(self, jid, state, error=None, delay=0, refund_attempt=False):
        with self.connection() as db:
            db.execute("UPDATE jobs SET state=?,error=?,updated_at=?,available_at=?,attempts=max(0,attempts-?) WHERE id=?",
                       (state,error,time.time(),time.time()+delay,int(refund_attempt),jid))
            self.event(db,"job."+state,{"job_id":jid,"error":error})

    def is_noise(self, recording_id):
        with self.connection() as db:
            return db.execute("SELECT 1 FROM mostly_noise WHERE id=?", ("recording:"+recording_id,)).fetchone() is not None

    def finish_transcript(self, job, text, model, language, noise=False):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM recordings WHERE id=?",(job["recording_id"],)).fetchone()
            if row is None or row["trashed_at"] is not None or row["digest"] != job["payload"]["digest"] or json.loads(row["metadata"]).get("verification_error"):
                raise ValueError("Audio changed during transcription; result was not published")
            vocab_rules = self._read_vocab(db)
            text = self.spell(text, vocab_rules)
            db.execute("INSERT INTO revisions(recording_id,machine_text,edited_text,actor,created_at) VALUES(?,?,?,?,?)",
                       (row["id"],row["machine_text"],row["edited_text"],"whisper",time.time()))
            rules = self._read_tags(db)
            merged_tags = self.merge_auto_tags(self._parse_tags_json(row["tags"]), text, rules)
            db.execute("UPDATE recordings SET machine_text=?,model=?,language=?,tags=?,version=version+1 WHERE id=?",
                       (text,model,language,json.dumps(merged_tags),row["id"]))
            db.execute("INSERT OR IGNORE INTO mostly_noise(id) VALUES(?)" if noise else "DELETE FROM mostly_noise WHERE id=?",("recording:"+row["id"],))
            self.archive(db,"recording:"+row["id"])
            db.execute("UPDATE jobs SET state='completed',error=NULL,updated_at=? WHERE id=?",(time.time(),job["id"]))
            updated = db.execute("SELECT * FROM recordings WHERE id=?", (row["id"],)).fetchone()
            reference = self.decode(updated, self.reference_destinations(db))["session_reference"]
            self.event(db,"transcription.completed",{
                "source":"pinespeak","entry_id":row["id"],"transcript_id":row["id"],
                "recording_id":row["id"],"device_id":row["device_id"],"session_id":row["session_id"],
                "job_id":job["id"],"text":text,"audio_available":True,"session_reference":reference})

    def events(self, after=0, limit=100):
        with self.connection() as db:
            rows=db.execute("SELECT * FROM events WHERE id>? ORDER BY id LIMIT ?",(after,limit)).fetchall()
        items=[self.decode(x) for x in rows]
        return {"items":items,"next_cursor":items[-1]["id"] if items else after}

    def counts(self):
        with self.connection() as db:
            return {"recordings":db.execute("SELECT count(*) FROM recordings WHERE trashed_at IS NULL").fetchone()[0],
                    "transcripts":db.execute("SELECT count(*) FROM recordings WHERE trashed_at IS NULL AND machine_text IS NOT NULL").fetchone()[0],
                    "jobs":dict(db.execute("SELECT state,count(*) FROM jobs GROUP BY state").fetchall())}

    def session(self, sid, metadata=None, state=None):
        with self.connection() as db:
            if metadata is not None:
                fp=json.dumps(metadata,sort_keys=True)
                old=db.execute("SELECT * FROM sessions WHERE id=?",(sid,)).fetchone()
                if old and old["fingerprint"]==fp:
                    return self.decode(old)
                db.execute("""INSERT INTO sessions(id,device_id,metadata,fingerprint,state,updated_at)
                    VALUES(?,'Clip_B1FB',?,?,?,?) ON CONFLICT(id) DO UPDATE SET metadata=excluded.metadata,
                    fingerprint=excluded.fingerprint,state=excluded.state,updated_at=excluded.updated_at""",
                    (sid,fp,fp,state or "discovered",time.time()))
            elif state:
                db.execute("UPDATE sessions SET state=?,updated_at=? WHERE id=?",(state,time.time(),sid))
            return self.decode(db.execute("SELECT * FROM sessions WHERE id=?",(sid,)).fetchone())

    def control_job(self,jid,action):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
            allowed=("failed","cancelled") if action=="retry" else ("queued","awaiting_retry","waiting_for_device")
            if row is None or row["state"] not in allowed:
                raise ValueError("Job state changed; refresh before trying again")
            if action=="retry":
                self.assert_work_allowed(db,row["recording_id"],row["session_id"],row["kind"])
                if row["recording_id"]:
                    other=db.execute("SELECT id FROM jobs WHERE id!=? AND recording_id=? AND state IN ("+
                        ",".join("?" for _ in ACTIVE)+")",(jid,row["recording_id"],*ACTIVE)).fetchone()
                    if other:
                        raise ValueError("This recording already has active work")
                if row["session_id"]:
                    other=db.execute("SELECT id FROM jobs WHERE id!=? AND session_id=? AND kind=? AND state IN ("+
                        ",".join("?" for _ in ACTIVE)+")",(jid,row["session_id"],row["kind"],*ACTIVE)).fetchone()
                    if other:
                        raise ValueError("This device session already has active work")
                db.execute("UPDATE jobs SET attempts=0,state='queued',error=NULL,available_at=?,updated_at=? WHERE id=?",
                           (time.time(),time.time(),jid))
            else:
                db.execute("UPDATE jobs SET state='cancelled',updated_at=? WHERE id=?",(time.time(),jid))
            self.event(db,"job."+("queued" if action=="retry" else "cancelled"),{"job_id":jid})
        return self.job(jid)

    @staticmethod
    def destination_view(row,actor):
        result={k:row[k] for k in ("id","name","kind","created_at","last_seen")}
        result["available"]=time.time()-row["last_seen"]<=120
        result["owned_by_me"]=row["owner"]==actor
        return result

    def register_destination(self,actor,name,kind,did=None):
        did=did or uuid.uuid4().hex
        now=time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing=db.execute("SELECT * FROM destinations WHERE id=?",(did,)).fetchone()
            if existing and existing["owner"]!=actor:
                raise PermissionError("Destination belongs to another client")
            if existing and existing["kind"]!=kind:
                raise ValueError("A destination kind cannot change; register a new destination")
            db.execute("""INSERT INTO destinations(id,owner,name,kind,created_at,last_seen)
                VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,last_seen=excluded.last_seen""",
                (did,actor,name,kind,now,now))
            if not existing:
                self.event(db,"destination.registered",{"destination_id":did,"kind":kind})
            row=db.execute("SELECT * FROM destinations WHERE id=?",(did,)).fetchone()
            return self.destination_view(row,actor)

    def list_destinations(self,actor,kind=None,limit=200,offset=0):
        where=" WHERE kind=?" if kind else ""
        args=[kind] if kind else []
        with self.connection() as db:
            rows=db.execute("SELECT * FROM destinations"+where+" ORDER BY last_seen DESC,id LIMIT ? OFFSET ?",
                args+[limit,offset]).fetchall()
            total=db.execute("SELECT count(*) FROM destinations"+where,args).fetchone()[0]
            return {"items":[self.destination_view(row,actor) for row in rows],
                    "total":total,"limit":limit,"offset":offset,"heartbeat_ttl":120}

    @staticmethod
    def delivery_view(row):
        result={k:row[k] for k in ("id","destination_id","recording_id","text","status","created_at",
            "updated_at","claimed_at","acknowledged_at")}
        result.update({"source":"pinespeak","mode":"draft","untrusted_text":True})
        return result

    def send_delivery(self,actor,did,text,recording_id=None):
        now=time.time()
        delivery_id=uuid.uuid4().hex
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT id FROM destinations WHERE id=?",(did,)).fetchone():
                raise KeyError("Destination not found")
            if recording_id and not db.execute("SELECT id FROM recordings WHERE id=? AND trashed_at IS NULL",(recording_id,)).fetchone():
                raise KeyError("Recording not found")
            db.execute("""INSERT INTO deliveries(id,destination_id,sender,recording_id,text,status,created_at,updated_at)
                VALUES(?,?,?,?,?,'pending',?,?)""",(delivery_id,did,actor,recording_id,text,now,now))
            # Shared event readers receive a receipt identifier, never private draft text.
            self.event(db,"delivery.pending",{"delivery_id":delivery_id,"destination_id":did})
            row=db.execute("SELECT * FROM deliveries WHERE id=?",(delivery_id,)).fetchone()
            return self.delivery_view(row)

    def get_delivery(self,delivery_id,actor):
        with self.connection() as db:
            row=db.execute("""SELECT d.*,t.owner FROM deliveries d JOIN destinations t
                ON t.id=d.destination_id WHERE d.id=?""",(delivery_id,)).fetchone()
            if row is None:
                raise KeyError("Delivery not found")
            if actor not in (row["sender"],row["owner"]):
                raise PermissionError("Delivery belongs to another client")
            return self.delivery_view(row)

    def inbox(self,did,actor,status=None,limit=100,offset=0):
        with self.connection() as db:
            target=db.execute("SELECT owner FROM destinations WHERE id=?",(did,)).fetchone()
            if target is None:
                raise KeyError("Destination not found")
            if target["owner"]!=actor:
                raise PermissionError("Only the destination owner may read its inbox")
            where="destination_id=? AND "+("status=?" if status else "status IN ('pending','claimed')")
            args=[did,status] if status else [did]
            rows=db.execute("SELECT * FROM deliveries WHERE "+where+" ORDER BY created_at,id LIMIT ? OFFSET ?",
                args+[limit,offset]).fetchall()
            total=db.execute("SELECT count(*) FROM deliveries WHERE "+where,args).fetchone()[0]
            return {"items":[self.delivery_view(row) for row in rows],
                    "total":total,"limit":limit,"offset":offset}

    def control_delivery(self,delivery_id,actor,action):
        if action not in ("claim","acknowledge"):
            raise ValueError("Invalid delivery action")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT d.*,t.owner FROM deliveries d JOIN destinations t
                ON t.id=d.destination_id WHERE d.id=?""",(delivery_id,)).fetchone()
            if row is None:
                raise KeyError("Delivery not found")
            if row["owner"]!=actor:
                raise PermissionError("Only the destination owner may accept a delivery")
            status="claimed" if action=="claim" else "acknowledged"
            if action=="claim" and row["status"]=="acknowledged":
                raise ValueError("An acknowledged delivery cannot be claimed again")
            if row["status"]!=status:
                now=time.time()
                timestamp="claimed_at" if action=="claim" else "acknowledged_at"
                db.execute("UPDATE deliveries SET status=?,updated_at=?,"+timestamp+"=? WHERE id=?",
                    (status,now,now,delivery_id))
                self.event(db,"delivery."+status,{"delivery_id":delivery_id,"destination_id":row["destination_id"]})
            updated=db.execute("SELECT * FROM deliveries WHERE id=?",(delivery_id,)).fetchone()
            return self.delivery_view(updated)

    TRACE_FIELDS = frozenset({
        "recording_id", "device_id", "recording_started_at", "recording_stopped_at",
        "audio_duration_sec", "audio_bytes", "sync_queued_at", "sync_started_at",
        "sync_completed_at", "import_completed_at", "asr_queued_at", "asr_started_at",
        "asr_completed_at", "asr_winner", "asr_local_ms", "asr_spark_ms", "asr_chars",
        "transcript_preview", "final_emitted_at", "client_received_at", "probe_ms",
        "paste_ms", "delivered_at", "delivery_mode", "client_name", "target_app",
        "status", "error",
    })

    def trace_upsert(self, session_id, **fields):
        if not isinstance(session_id, str) or not session_id:
            return
        clean = {k: v for k, v in fields.items() if k in self.TRACE_FIELDS and v is not None}
        if "transcript_preview" in clean:
            clean["transcript_preview"] = str(clean["transcript_preview"]).replace("\n", " ").strip()[:180]
        if "target_app" in clean:
            clean["target_app"] = str(clean["target_app"]).strip()[:400]
        if "client_name" in clean:
            clean["client_name"] = str(clean["client_name"]).strip()[:80]
        if "error" in clean:
            clean["error"] = str(clean["error"])[:240]
        now = time.time()
        try:
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                exists = db.execute("SELECT 1 FROM dictation_traces WHERE session_id=?", (session_id,)).fetchone()
                if not exists:
                    cols = ["session_id", "created_at", "updated_at"] + list(clean.keys())
                    vals = [session_id, now, now] + list(clean.values())
                    db.execute(
                        "INSERT INTO dictation_traces(" + ",".join(cols) + ") VALUES(" + ",".join("?" for _ in vals) + ")",
                        vals,
                    )
                elif clean:
                    # Preserve earliest start timestamps so duplicate/retry syncs never mask true latency
                    preserve_first = {"recording_started_at", "recording_stopped_at", "sync_queued_at", "sync_started_at"}
                    sets = ["updated_at=?"] + [
                        f"{k}=COALESCE({k},?)" if k in preserve_first else f"{k}=?"
                        for k in clean.keys()
                    ]
                    vals = [now] + list(clean.values()) + [session_id]
                    db.execute("UPDATE dictation_traces SET " + ",".join(sets) + " WHERE session_id=?", vals)
        except Exception:
            pass

    def backfill_traces(self, limit=30):
        """Seed recent historical dictations from recordings + jobs so analytics work immediately."""
        try:
            with self.connection() as db:
                recs = db.execute("""
                    SELECT r.id, r.session_id, r.device_id, r.size, r.duration, r.synced_at, r.model,
                           COALESCE(r.edited_text, r.machine_text, '') AS txt
                    FROM recordings r
                    WHERE r.trashed_at IS NULL
                      AND NOT EXISTS (SELECT 1 FROM dictation_traces t WHERE t.session_id = r.session_id)
                    ORDER BY r.synced_at DESC LIMIT ?
                """, (limit,)).fetchall()
                for r in recs:
                    js = db.execute("""
                        SELECT created_at, updated_at FROM jobs
                        WHERE session_id=? AND kind='sync' AND state='completed'
                        ORDER BY updated_at DESC LIMIT 1
                    """, (r["session_id"],)).fetchone()
                    jt = db.execute("""
                        SELECT created_at, updated_at FROM jobs
                        WHERE recording_id=? AND kind='transcribe' AND state='completed'
                        ORDER BY updated_at DESC LIMIT 1
                    """, (r["id"],)).fetchone()
                    sync_start = js["created_at"] if js else (r["synced_at"] - 2.0)
                    sync_end = js["updated_at"] if js else r["synced_at"]
                    asr_start = jt["created_at"] if jt else sync_end
                    asr_end = jt["updated_at"] if jt else sync_end
                    rec_stop = sync_start
                    rec_start = rec_stop - float(r["duration"] or 0.0)
                    txt = str(r["txt"] or "").strip()
                    db.execute("""
                        INSERT OR IGNORE INTO dictation_traces(
                            session_id, recording_id, device_id, created_at, updated_at,
                            recording_started_at, recording_stopped_at, audio_duration_sec, audio_bytes,
                            sync_queued_at, sync_started_at, sync_completed_at, import_completed_at,
                            asr_queued_at, asr_started_at, asr_completed_at, asr_winner,
                            asr_chars, transcript_preview, status
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        r["session_id"], r["id"], r["device_id"], rec_stop, asr_end,
                        rec_start, rec_stop, r["duration"], r["size"],
                        sync_start, sync_start, sync_end, sync_end,
                        asr_start, asr_start, asr_end, r["model"],
                        len(txt), txt.replace("\n", " ")[:180],
                        "transcribed" if txt else "synced",
                    ))
        except Exception:
            pass

    @staticmethod
    def _trace_view(row):
        d = dict(row)
        def diff_ms(a, b):
            if a is None or b is None:
                return None
            return round(max(0.0, (float(b) - float(a)) * 1000.0), 1)

        stop_anchor = d.get("recording_stopped_at") or d.get("sync_queued_at") or d.get("sync_started_at")
        ble_queue_ms = diff_ms(stop_anchor, d.get("sync_started_at")) if d.get("sync_started_at") else None
        ble_transfer_ms = diff_ms(d.get("sync_started_at"), d.get("sync_completed_at"))
        import_verify_ms = diff_ms(d.get("sync_completed_at"), d.get("import_completed_at"))
        asr_queue_ms = diff_ms(d.get("asr_queued_at") or d.get("import_completed_at") or d.get("sync_completed_at"), d.get("asr_started_at"))
        asr_ms = diff_ms(d.get("asr_started_at"), d.get("asr_completed_at"))
        event_delivery_ms = diff_ms(d.get("final_emitted_at") or d.get("asr_completed_at"), d.get("client_received_at"))
        win32_insert_ms = diff_ms(d.get("client_received_at"), d.get("delivered_at"))
        if win32_insert_ms is None and (d.get("probe_ms") is not None or d.get("paste_ms") is not None):
            win32_insert_ms = round(float(d.get("probe_ms") or 0.0) + float(d.get("paste_ms") or 0.0), 1)

        end_anchor = d.get("delivered_at") or d.get("client_received_at") or d.get("final_emitted_at") or d.get("asr_completed_at") or d.get("sync_completed_at")
        e2e_ms = diff_ms(stop_anchor, end_anchor)
        speech_ms = diff_ms(d.get("recording_started_at"), d.get("recording_stopped_at"))
        if speech_ms is None and d.get("audio_duration_sec"):
            speech_ms = round(float(d["audio_duration_sec"]) * 1000.0, 1)

        stages = {
            "ble_queue": ble_queue_ms,
            "ble_transfer": ble_transfer_ms,
            "import_verify": import_verify_ms,
            "asr_queue": asr_queue_ms,
            "asr_race": asr_ms,
            "event_delivery": event_delivery_ms,
            "win32_insert": win32_insert_ms,
        }
        measured = [(k, v) for k, v in stages.items() if v is not None]
        bottleneck_stage, bottleneck_ms, bottleneck_pct = None, None, None
        if measured:
            bottleneck_stage, bottleneck_ms = max(measured, key=lambda kv: kv[1])
            denom = e2e_ms if (e2e_ms and e2e_ms > 0) else sum(v for _, v in measured)
            bottleneck_pct = round((bottleneck_ms / denom) * 100.0, 1) if denom and denom > 0 else 0.0

        ble_kbps = None
        if d.get("audio_bytes") and ble_transfer_ms and ble_transfer_ms > 50:
            ble_kbps = round((float(d["audio_bytes"]) / 1024.0) / (ble_transfer_ms / 1000.0), 2)

        return {
            **d,
            "speech_ms": speech_ms,
            "stages": stages,
            "e2e_ms": e2e_ms,
            "ble_kbps": ble_kbps,
            "bottleneck_stage": bottleneck_stage,
            "bottleneck_ms": bottleneck_ms,
            "bottleneck_pct": bottleneck_pct,
        }

    def list_traces(self, limit=40):
        self.backfill_traces(limit=max(20, limit))
        with self.connection() as db:
            rows = db.execute(
                "SELECT * FROM dictation_traces ORDER BY COALESCE(recording_stopped_at, updated_at) DESC, session_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        traces = [self._trace_view(r) for r in rows]
        e2es = sorted(t["e2e_ms"] for t in traces if t["e2e_ms"] is not None and t["e2e_ms"] > 0)
        stage_keys = ("ble_queue", "ble_transfer", "import_verify", "asr_queue", "asr_race", "event_delivery", "win32_insert")
        stage_avg = {}
        for k in stage_keys:
            vals = [t["stages"][k] for t in traces if t["stages"].get(k) is not None]
            stage_avg[k] = round(sum(vals) / len(vals), 1) if vals else None
        bottlenecks = {}
        winners = {}
        kbps_vals = []
        for t in traces:
            if t["bottleneck_stage"]:
                bottlenecks[t["bottleneck_stage"]] = bottlenecks.get(t["bottleneck_stage"], 0) + 1
            if t.get("asr_winner"):
                winners[t["asr_winner"]] = winners.get(t["asr_winner"], 0) + 1
            if t["ble_kbps"] is not None:
                kbps_vals.append(t["ble_kbps"])

        def pct(sorted_vals, p):
            if not sorted_vals:
                return None
            idx = min(len(sorted_vals) - 1, max(0, int(round((len(sorted_vals) - 1) * p))))
            return round(sorted_vals[idx], 1)

        top_bn = max(bottlenecks.items(), key=lambda kv: kv[1])[0] if bottlenecks else None
        triage = []
        if stage_avg.get("ble_transfer") and stage_avg["ble_transfer"] > 2000:
            avg_kbps = round(sum(kbps_vals) / len(kbps_vals), 2) if kbps_vals else 0
            triage.append({
                "severity": "critical",
                "stage": "ble_transfer",
                "title": f"BLE transfer averages {stage_avg['ble_transfer']/1000:.2f}s ({avg_kbps} KB/s)",
                "detail": "Bluetooth GATT throughput (~5 KB/s) dominates post-speech wait on 32 kbps Opus clips. Eliminating transfer sleeps, skipping redundant AT+MARKS, and streaming/lower-bitrate audio yields the largest win.",
            })
        if stage_avg.get("ble_queue") and stage_avg["ble_queue"] > 400:
            triage.append({
                "severity": "warning",
                "stage": "ble_queue",
                "title": f"BLE queue wait averages {stage_avg['ble_queue']:.0f} ms",
                "detail": "Time between pendant stop and AT+DOWNLOAD start — caused by background discovery or status polling holding the BLE lock.",
            })
        if stage_avg.get("import_verify") and stage_avg["import_verify"] > 350:
            triage.append({
                "severity": "warning",
                "stage": "import_verify",
                "title": f"OGG import & verify averages {stage_avg['import_verify']:.0f} ms",
                "detail": "Subprocess ffprobe + ffmpeg null-decode adds avoidable latency after pure-Python Opus chunk SHA-256 verification.",
            })
        if stage_avg.get("asr_race") and stage_avg["asr_race"] > 1200:
            triage.append({
                "severity": "info",
                "stage": "asr_race",
                "title": f"ASR race averages {stage_avg['asr_race']:.0f} ms",
                "detail": "Local Handy Parakeet V3 (CPU) races Spark GPU Whisper (large-v3-turbo) at 0 ms. Direct WAV/PCM skip or local GPU inference cuts this further.",
            })
        if stage_avg.get("event_delivery") and stage_avg["event_delivery"] > 250:
            triage.append({
                "severity": "info",
                "stage": "event_delivery",
                "title": f"Event delivery to PC averages {stage_avg['event_delivery']:.0f} ms",
                "detail": "Driven by client poll interval (60–150 ms) over LAN HTTP.",
            })

        return {
            "traces": traces,
            "summary": {
                "count": len(traces),
                "avg_e2e_ms": round(sum(e2es) / len(e2es), 1) if e2es else None,
                "p50_e2e_ms": pct(e2es, 0.50),
                "p95_e2e_ms": pct(e2es, 0.95),
                "fastest_e2e_ms": e2es[0] if e2es else None,
                "stage_avg_ms": stage_avg,
                "bottleneck_counts": bottlenecks,
                "top_bottleneck": top_bn,
                "asr_winners": winners,
                "avg_ble_kbps": round(sum(kbps_vals) / len(kbps_vals), 2) if kbps_vals else None,
                "triage": triage,
            },
            "server_time": time.time(),
        }
