#!/usr/bin/env python3
"""Review or apply one explicit reconnect cohort without touching audio or text."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pinespeak import away

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("--database",type=Path,required=True)
parser.add_argument("--disconnect-event",type=int,required=True)
parser.add_argument("--connect-event",type=int,required=True)
parser.add_argument("--expected-count",type=int,required=True)
parser.add_argument("--apply",action="store_true")
parser.add_argument("--report",type=Path)
args=parser.parse_args()
path=args.database.resolve(strict=True)
db=sqlite3.connect("file:"+str(path)+"?mode="+("rw" if args.apply else "ro"),uri=True)
db.row_factory=sqlite3.Row
try:
    db.execute("BEGIN IMMEDIATE" if args.apply else "BEGIN")
    plan=away.plan_backfill(db,args.disconnect_event,args.connect_event,args.expected_count)
    if args.apply:
        if db.execute("PRAGMA user_version").fetchone()[0]<6:
            raise ValueError("Activate the schema migration before applying; dry-run supports schema 5")
        away.apply_backfill(db,plan)
        db.commit()
    report={**{k:v for k,v in plan.items() if k!="members"},"applied":args.apply,
            "recording_ids":[m["recording_id"] for m in plan["members"]]}
    if args.report:
        args.report.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report))
except (ValueError,sqlite3.Error) as exc:
    db.rollback()
    print(json.dumps({"ok":False,"error":str(exc)}))
    sys.exit(1)
finally:
    db.close()
