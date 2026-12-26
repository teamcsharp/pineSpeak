"""Read-only deployed MCP checks; never start capture or alter the library."""
import asyncio
import json
import os
import sys
import time
from pathlib import Path
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

ROOT=Path(__file__).resolve().parents[1]
TOKEN_FILE=ROOT/"runtime/clients/spark-reader.token"
REQUIRED={"pinespeak_get_capabilities","pinespeak_get_configuration","pinespeak_get_service_status",
    "pinespeak_poll_events","pinespeak_live_link_start","pinespeak_live_link_stop",
    "pinespeak_live_link_events","pinespeak_live_link_heartbeat","pinespeak_live_link_settings",
    "pinespeak_live_speak_start","pinespeak_live_speak_stop","pinespeak_live_speak_events",
    "pinespeak_live_speak_heartbeat","pinespeak_export_transcript","pinespeak_trash_entry",
    "pinespeak_restore_entry","pinespeak_cancel_job","pinespeak_set_session_reference",
    "pinespeak_list_history","pinespeak_get_history_entry"}

async def inspect_session(session):
    await session.initialize()
    tools=await session.list_tools()
    names={tool.name for tool in tools.tools}
    assert len(names)==51 and REQUIRED<=names
    async def call(name):
        result=await session.call_tool(name,{})
        assert not result.isError, name
        return result.structuredContent or json.loads(result.content[0].text)
    capabilities=await call("pinespeak_get_capabilities")
    assert {"live","button"}==set(capabilities["dictation"]["modes"])
    assert capabilities["dictation"]["heartbeat_seconds"]==5
    assert capabilities["dictation"]["text_target"]=="client application"
    health=await call("pinespeak_get_service_status")
    assert health["worker_running"]
    resource=await session.read_resource("pinespeak://configuration")
    configuration=json.loads(resource.contents[0].text)
    assert configuration["dictation"]==capabilities["dictation"]
    resources=await session.list_resources()
    concrete={str(item.uri) for item in resources.resources}
    assert {"pinespeak://capabilities","pinespeak://configuration","pinespeak://status","pinespeak://entries/latest"}<=concrete
    return {"tool_count":len(names),"required_tools_present":True,"concrete_resources":len(concrete),
        "dictation_modes":sorted(capabilities["dictation"]["modes"]),"worker_running":True,
        "read_only_scope":configuration["client"]["scopes"]==["read"]}

async def main():
    token=TOKEN_FILE.read_text().strip()
    report={"checked_at":time.time(),"capture_started":False,"library_mutated":False,"transcript_text_read":False}
    async with streamablehttp_client("http://127.0.0.1:8179/mcp",headers={"Authorization":"Bearer "+token}) as (r,w,_):
        async with ClientSession(r,w) as session:
            report["http"]=await inspect_session(session)
    params=StdioServerParameters(command=str(ROOT/".venv/bin/pinespeak"),args=["mcp"],
        env={**os.environ,"PINESPEAK_CONFIG":str(ROOT/"runtime/config.json"),
            "PINESPEAK_SERVICE_URL":"http://127.0.0.1:8179","PINESPEAK_TOKEN_FILE":str(TOKEN_FILE)})
    async with stdio_client(params) as (r,w):
        async with ClientSession(r,w) as session:
            report["stdio"]=await inspect_session(session)
    async with httpx.AsyncClient(trust_env=False,timeout=5) as client:
        response=await client.post("http://127.0.0.1:8179/mcp",json={})
        assert response.status_code==401
        report["unauthenticated_status"]=response.status_code
        descriptor=(await client.get("http://127.0.0.1:8179/.well-known/pinespeak.json")).json()
        assert "mcp-dictation" in descriptor["capabilities"]
        (ROOT/"integrations/service.json").write_text(json.dumps(descriptor,indent=2)+"\n")
    report["status"]="passed"
    (ROOT/"docs/mcp-application-live-results.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))

if __name__=="__main__":
    asyncio.run(main())
