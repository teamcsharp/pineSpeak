"""Read-only deployed return-processing verification; never captures or sends text."""
from pathlib import Path
import json, sqlite3, subprocess, time
import httpx
ROOT=Path(__file__).resolve().parents[1]
def main():
    token=(ROOT/'runtime/clients/pinebox-pip.token').read_text().strip()
    container=json.loads(subprocess.check_output(['docker','inspect','spark-agent'],text=True))[0]
    env=dict(x.split('=',1) for x in container['Config']['Env'] if '=' in x)
    key=env['SPARK_AGENT_API_KEY']
    report={'checked_at':time.time(),'capture_started':False,'recordings_mutated_by_check':False,'text_sent':False}
    with httpx.Client(timeout=20,trust_env=False) as client:
        def read(base,path,credential):
            r=client.get(base+path,headers={'Authorization':'Bearer '+credential})
            r.raise_for_status()
            return r.json()
        service='http://127.0.0.1:8179/api/v1/pinespeak'
        bridge='http://127.0.0.1:8096/api/pinespeak'
        live=read(service,'/live-link',token)
        report['live_link_active']=live['active']
        devices=read(service,'/devices',token)['items']
        clip=next(x for x in devices if x['id']=='Clip_B1FB')
        automation=clip['automation']
        assert automation['enabled'] and automation['background']
        report['clip']={k:clip.get(k) for k in ('connected','availability','busy','poll_interval')}
        report['automation']={k:automation.get(k) for k in ('enabled','phase','device_phase','transcription_phase','pending_sync','pending_transcriptions','failed','last_discovered')}
        entries=read(service,'/entries?limit=100',token)
        assert all('session_reference' in x and 'body_text' in x for x in entries['items'])
        report['library']={'total':entries['total'],'entries_with_reference_fields':len(entries['items']),'transcribed':sum(bool(x.get('text')) for x in entries['items'])}
        status=read(bridge,'/status',key)
        assert status.get('service_connected') and status.get('automation',{}).get('enabled')
        report['bridge_automation']=status['automation']['enabled']
        mirror=read(bridge,'/entries?limit=100',key)
        assert mirror['total']==entries['total']
        assert all('session_reference' in x and 'body_text' in x for x in mirror['items'])
        assert read(bridge,'/entries?session_reference=__pinespeak_verification_no_such_label__',key)['total']==0
        report['session_filter_supported']=True
        contract=client.get('http://127.0.0.1:8179/.well-known/pinespeak.json')
        contract.raise_for_status()
        caps=contract.json().get('capabilities',[])
        assert 'automatic-return-sync' in caps and 'spoken-session-reference' in caps
        report['advertised_capabilities']=['automatic-return-sync','spoken-session-reference']
        report['unauthenticated_status']=client.get(bridge+'/status').status_code
        assert report['unauthenticated_status']==401
    with sqlite3.connect('file:'+str(ROOT/'data/pinespeak.sqlite3')+'?mode=ro',uri=True) as db:
        report['schema_version']=db.execute('pragma user_version').fetchone()[0]
        assert report['schema_version']==6
        report['job_counts']=[{'kind':r[0],'state':r[1],'count':r[2]} for r in db.execute('select kind,state,count(*) from jobs group by kind,state')]
    report['services']={name:subprocess.check_output(['systemctl','is-active',name],text=True).strip() for name in ('pinespeak.service','respeaker.service','whisper.service')}
    report['physical_return_tested']=False
    report['second_pc_firefox_tested']=False
    report['windows_rebuild_required']=True
    (ROOT/'docs/return-processing-live-results.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
if __name__=='__main__':main()
