"""Apply reviewed RTC patch files with hash guards and complete backups."""
import argparse
import ast
import datetime
import hashlib
import json
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SDK=Path('/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests')

def digest(value):
    return hashlib.sha256(value).hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    manifest=json.loads((ROOT/'runtime/rtc-stage/patches.json').read_text())
    changes=[]
    for name,item in manifest.items():
        target=Path(name).resolve()
        if not target.is_relative_to(SDK):
            raise RuntimeError('Patch target outside existing Clip SDK')
        content=Path(item['staged']).read_bytes()
        if digest(content)!=item['after']:
            raise RuntimeError('Staged patch changed; prepare it again')
        ast.parse(content,filename=str(target))
        before=target.read_bytes() if target.exists() else None
        if (digest(before) if before is not None else None)!=item['before']:
            raise RuntimeError('Installed SDK changed since staging: '+str(target))
        if before != content:
            changes.append((target,item,content,before))
    if not args.apply:
        print(json.dumps({'status':'validated','files':[str(x[0]) for x in changes]}))
        return
    backup=ROOT/'runtime/backups'/('rtc-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup.mkdir(mode=0o700,parents=True)
    records=[]
    for index,(target,item,content,before) in enumerate(changes):
        mode=target.stat().st_mode&0o777 if target.exists() else 0o644
        records.append({'path':str(target),'before':item['before'],'after':item['after'],
            'mode':mode,'existed':before is not None,'backup':str(index)})
        if before is not None:
            (backup/str(index)).write_bytes(before)
    (backup/'manifest.json').write_text(json.dumps(records,indent=2)+'\n')
    for record,change in zip(records,changes):
        target,item,content,before=change
        current=target.read_bytes() if target.exists() else None
        if (digest(current) if current is not None else None)!=item['before']:
            raise RuntimeError('Concurrent SDK edit; patch stopped')
        temp=target.with_name(target.name+'.pinespeak-rtc-new')
        try:
            temp.write_bytes(content)
            temp.chmod(record['mode'])
            os.replace(temp,target)
        finally:
            temp.unlink(missing_ok=True)
    print(json.dumps({'installed':len(changes),'backup':str(backup)},indent=2))

if __name__=='__main__':
    main()
