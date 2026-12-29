"""Read-only deployment checks; no extraction, audio capture, or clipboard writes."""
import asyncio, datetime, json, sqlite3, subprocess
from pathlib import Path
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
ROOT=Path(__file__).resolve().parents[1]

def main():
    report={'at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'real_capture_or_clipboard':False}
    token=(ROOT/'runtime/clients/pinebox-pip.token').read_text().strip()
    info=json.loads(subprocess.check_output(['docker','inspect','spark-agent']))[0]
    env=dict(x.split('=',1) for x in info['Config']['Env'] if '=' in x)
    with httpx.Client(timeout=12) as client:
        for name,base,key,health in [('service','http://127.0.0.1:8179/api/v1/pinespeak',token,'/devices'),('pinebox','http://127.0.0.1:8096/api/pinespeak',env['SPARK_AGENT_API_KEY'],'/status')]:
            out={}
            for suffix in [health,'/history?limit=1&offset=0','/extract/deployment-check-missing']:
                try:
                    response=client.get(base+suffix,headers={'Authorization':'Bearer '+key})
                    item={'http':response.status_code,'private':response.headers.get('cache-control')=='no-store'}
                    if '/history?' in suffix and response.status_code==200:item['total']=response.json().get('total')
                    if '/extract/' in suffix and response.status_code==404:item['actionable_missing_request']='restarted' in response.text
                    out[suffix]=item
                except httpx.HTTPError as exc:out[suffix]={'error':type(exc).__name__}
            try:out['unauthenticated_start_http']=client.post(base+'/extract/latest',json={}).status_code
            except httpx.HTTPError as exc:out['unauthenticated_start_error']=type(exc).__name__
            report[name]=out
    async def check_mcp():
        async with httpx.AsyncClient(headers={'Authorization':'Bearer '+token},timeout=15) as client:
            async with streamable_http_client('http://127.0.0.1:8179/mcp',http_client=client) as (reader,writer,_):
                async with ClientSession(reader,writer) as session:
                    await session.initialize()
                    names={t.name for t in (await session.list_tools()).tools}
                    missing=await session.call_tool('pinespeak_get_extraction',{'request_id':'deployment-check-missing'})
                    return {'tools':len(names),'new_tools_present':{'pinespeak_extract_latest_words','pinespeak_get_extraction'}<=names,'missing_request_rejected':bool(missing.isError)}
    report['mcp']=asyncio.run(check_mcp())
    rows=[]
    for file in [ROOT/'runtime/backups/latest-words-20261225T102731Z/pinespeak.sqlite3',ROOT/'data/pinespeak.sqlite3']:
        with sqlite3.connect('file:'+str(file)+'?mode=ro',uri=True) as db:
            db.row_factory=sqlite3.Row
            rows.append({r['id']:dict(r) for r in db.execute('select * from recordings')})
    before,after=rows
    changed={key:[field for field in before[key] if before[key][field]!=after[key].get(field)] for key in before.keys() & after.keys() if before[key]!=after[key]}
    report['recordings']={'before':len(before),'after':len(after),'missing':len(before.keys()-after.keys()),'changed_fields':changed,'original_audio_files_present':all(Path(row['path']).is_file() for row in before.values())}
    report['service_control']=json.loads(subprocess.check_output(['/bin/pinespeak_status','--json']))
    (ROOT/'docs/latest-words-live-results.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    expected=[report['service']['/devices'].get('http')==200,report['pinebox']['/status'].get('http')==200,report['mcp']['tools']>=54,report['mcp']['new_tools_present'],report['recordings']['missing']==0,report['recordings']['original_audio_files_present']]
    for name in ['service','pinebox']:
        expected.extend([report[name]['/history?limit=1&offset=0'].get('http')==200,report[name]['/extract/deployment-check-missing'].get('actionable_missing_request') is True,report[name].get('unauthenticated_start_http') in (401,403)])
    return 0 if all(expected) else 1

if __name__=='__main__':raise SystemExit(main())
