"""Read-only management deployment checks; never start capture or mutate recordings."""
from pathlib import Path
import json, sqlite3, subprocess, time
import httpx
ROOT=Path(__file__).resolve().parents[1]
token=(ROOT/'runtime/clients/pinebox-pip.token').read_text().strip()
config=json.loads(subprocess.check_output(['docker','inspect','spark-agent'],text=True))[0]
env=dict(x.split('=',1) for x in config['Config']['Env'] if '=' in x)
key=env['SPARK_AGENT_API_KEY']
report={'checked_at':time.time(),'capture_started':False,'recordings_mutated':False}
with httpx.Client(timeout=20,trust_env=False) as client:
    service='http://127.0.0.1:8179/api/v1/pinespeak'
    bridge='http://127.0.0.1:8096/api/pinespeak'
    def read(base,route,credential,headers=None):
        response=client.get(base+route,headers={'Authorization':'Bearer '+credential,**(headers or {})})
        response.raise_for_status()
        return response
    live=read(service,'/live-link',token).json()
    schema=client.get('http://127.0.0.1:8179/openapi.json').json()
    contracts=[item['properties']['silence_seconds'] for item in schema['components']['schemas'].values() if 'silence_seconds' in item.get('properties',{})]
    assert contracts and all(item.get('minimum')==.02 and item.get('maximum')==4 for item in contracts)
    report['silence']={'default_seconds':live['silence_seconds'],'minimum_seconds':.02,'maximum_seconds':4,'contracts_checked':len(contracts)}
    assert live['silence_seconds']==1.5 and not live['active']
    saved=read(service,'/entries?limit=100',token).json()
    trash=read(service,'/entries?trash=only',token).json()
    report['library']={'total':saved['total'],'trash':trash['total'],'unique_titles':len({x.get('title') for x in saved['items']})==len(saved['items'])}
    deadline=time.time()+180
    while True:
        try:
            status=read(bridge,'/status',key).json()
            break
        except (httpx.ConnectError,httpx.ReadError,httpx.ReadTimeout):
            if time.time()>=deadline:raise
            time.sleep(2)
    report['bridge_service_connected']=status.get('service_connected')
    report['clip_connected']=any(x.get('connected') for x in status.get('items',[]))
    report['bridge_live_settings']=read(bridge,'/live-link',key).json().get('silence_seconds')
    assert report['bridge_live_settings']==1.5
    assert read(bridge,'/entries?trash=only',key).json()['total']==trash['total']
    if saved['items']:
        rid=saved['items'][0]['id']
        text=read(bridge,'/entries/'+rid+'/export?format=txt',key)
        audio=read(bridge,'/recordings/'+rid+'/audio',key,{'Range':'bytes=0-3'})
        assert audio.status_code==206 and len(audio.content)==4
        report['read_only_exports']={'text_status':text.status_code,'audio_range_status':audio.status_code,'audio_range_bytes':len(audio.content)}
    report['unauthenticated_audio']=client.get(bridge+'/recordings/example/audio').status_code
    assert report['unauthenticated_audio']==401
report['services']={name:subprocess.check_output(['systemctl','is-active',name],text=True).strip() for name in ('pinespeak.service','respeaker.service')}
report['windows_rebuild_required']=True
(ROOT/'docs/pinepip-management-live-results.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
