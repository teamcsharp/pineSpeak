"""Read-only deployed PineSpeak/PineBox checks; never expose tokens or transcript contents."""
import json
import subprocess
import time
from pathlib import Path
import httpx

ROOT=Path(__file__).resolve().parents[1]

def main():
    token=(ROOT/'runtime/clients/pinebox-pip.token').read_text().strip()
    config=json.loads(subprocess.check_output(['docker','inspect','spark-agent'],text=True))[0]
    env=dict(item.split('=',1) for item in config['Config']['Env'] if '=' in item)
    key=env['SPARK_AGENT_API_KEY']
    report={'checked_at':time.time(),'credential_pending':False,'capture_started_by_check':False}
    with httpx.Client(timeout=20,trust_env=False) as client:
        service={}
        for path in ['/devices','/entries?limit=100','/live-link']:
            r=client.get('http://127.0.0.1:8179/api/v1/pinespeak'+path,headers={'Authorization':'Bearer '+token})
            r.raise_for_status()
            data=r.json()
            if path.startswith('/entries'):
                items=data['items']
                service[path]={'total':data['total'],'items':len(items),
                    'titled':sum(bool(x.get('title')) for x in items),
                    'unique_titles':len({x.get('title') for x in items})==len(items),
                    'transcribed':sum(bool(x.get('text')) for x in items)}
            elif path=='/devices':
                service[path]={'items':[{k:v for k,v in row.items() if k in
                    ('id','connected','availability','busy','stale','last_seen')} for row in data['items']]}
            else:
                service[path]={k:v for k,v in data.items() if k!='id'}
        bridge={}
        for path in ['/status','/entries?limit=100','/live-link']:
            r=client.get('http://127.0.0.1:8096/api/pinespeak'+path,headers={'Authorization':'Bearer '+key})
            r.raise_for_status()
            data=r.json()
            if path=='/status':
                bridge[path]={'service_connected':data.get('service_connected'),'connected':data.get('connected'),
                    'devices':len(data.get('items',[]))}
            elif path.startswith('/entries'):
                bridge[path]={'total':data.get('total'),'items':len(data.get('items',[])),
                    'titled':sum(bool(x.get('title')) for x in data.get('items',[]))}
            else:
                bridge[path]={k:v for k,v in data.items() if k!='id'}
        bridge['unauthenticated_status']=client.get('http://127.0.0.1:8096/api/pinespeak/live-link').status_code
    report['pinespeak']=service
    report['pinebox']=bridge
    report['services']={name:subprocess.check_output(['systemctl','is-active',name],text=True).strip()
        for name in ['pinespeak.service','respeaker.service']}
    report['physical_capture_tested']=False
    report['windows_rebuild_required']=True
    output=ROOT/'docs/pinepip-live-backend-results.json'
    output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))

if __name__=='__main__':
    main()
