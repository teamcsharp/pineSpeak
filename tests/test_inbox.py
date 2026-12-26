"""Session inbox ownership, offline delivery, and durable receipt behavior."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pinespeak.api import BASE,create_app
from pinespeak.config import Config
from pinespeak.store import Store

@pytest.fixture
def app(tmp_path):
    clients=tmp_path/"clients.json"
    clients.write_text(json.dumps({
        name:{"token":name+"-token","scopes":scopes}
        for name,scopes in {"reader":["read"],"sender":["read","write"],
                           "recipient":["read","write"],"other":["read","write"]}.items()}))
    cfg=Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",clients,scheduler=False)
    return create_app(cfg,start_worker=False,mount_mcp=False)

def auth(name):
    return {"Authorization":"Bearer "+name+"-token"}

def register(client,did="agent-session",name="Agent session",actor="recipient"):
    response=client.post(BASE+"/destinations",headers=auth(actor),json={"id":did,"name":name,"kind":"agent"})
    assert response.status_code==200
    return response.json()

def test_registration_heartbeat_ownership_and_available_listing(app):
    with TestClient(app) as c:
        assert c.get(BASE+"/destinations").status_code==401
        assert c.post(BASE+"/destinations",headers=auth("reader"),
                      json={"name":"Reader","kind":"agent"}).status_code==403
        first=register(c)
        assert first["available"] and first["owned_by_me"] and "owner" not in first
        refreshed=register(c,name="Renamed session")
        assert refreshed["id"]==first["id"] and refreshed["last_seen"]>=first["last_seen"]
        assert c.post(BASE+"/destinations",headers=auth("other"),
                      json={"id":first["id"],"name":"Hijacked","kind":"agent"}).status_code==403
        assert c.post(BASE+"/destinations",headers=auth("recipient"),
                      json={"id":first["id"],"name":"Agent","kind":"pinebox"}).status_code==409
        assert c.post(BASE+"/destinations",headers=auth("recipient"),
                      json={"id":"bad/id","name":"Agent","kind":"agent"}).status_code==422
        assert c.post(BASE+"/destinations",headers=auth("recipient"),
                      json={"name":"   ","kind":"agent"}).status_code==422
        assert c.post(BASE+"/destinations",headers=auth("recipient"),
                      json={"name":"Agent","kind":"agent","owner":"sender"}).status_code==422
        auto=c.post(BASE+"/destinations",headers=auth("recipient"),json={"name":"Auto","kind":"pinebox"}).json()
        assert len(auto["id"])==32
        with app.state.store.connection() as db:
            db.execute("UPDATE destinations SET last_seen=? WHERE id=?",(time.time()-121,first["id"]))
        listed=c.get(BASE+"/destinations?kind=agent",headers=auth("sender")).json()
        assert listed["total"]==1 and listed["heartbeat_ttl"]==120
        assert not listed["items"][0]["available"] and not listed["items"][0]["owned_by_me"]
        assert "owner" not in listed["items"][0]

def test_offline_draft_owner_receipt_and_restart_persistence(app):
    store=app.state.store
    store.index({"id":"recording1","device_id":"Clip_B1FB","session_id":"123","path":"/unused",
        "digest":"digest","size":1,"duration":1,"metadata":{}},{"text":"Original words"})
    with TestClient(app) as c:
        dest=register(c)
        with store.connection() as db:
            db.execute("UPDATE destinations SET last_seen=0 WHERE id=?",(dest["id"],))
        selected="Selected edited words for this session"
        response=c.post(BASE+"/deliveries",headers=auth("sender"),
                        json={"destination_id":dest["id"],"recording_id":"recording1","text":selected})
        assert response.status_code==202
        draft=response.json();did=draft["id"]
        assert draft["status"]=="pending" and draft["text"]==selected
        assert draft["mode"]=="draft" and draft["untrusted_text"] is True
        assert store.get("recording1")["text"]=="Original words"
        for actor in ("sender","reader","other"):
            assert c.get(BASE+"/destinations/"+dest["id"]+"/deliveries",headers=auth(actor)).status_code==403
        for actor in ("reader","other"):
            assert c.get(BASE+"/deliveries/"+did,headers=auth(actor)).status_code==403
        assert c.get(BASE+"/deliveries/"+did,headers=auth("sender")).json()["text"]==selected
        inbox=c.get(BASE+"/destinations/"+dest["id"]+"/deliveries",headers=auth("recipient")).json()
        assert inbox["total"]==1 and inbox["items"][0]["id"]==did
        assert c.post(BASE+"/deliveries/"+did+"/claim",headers=auth("sender")).status_code==403
        claimed=c.post(BASE+"/deliveries/"+did+"/claim",headers=auth("recipient")).json()
        again=c.post(BASE+"/deliveries/"+did+"/claim",headers=auth("recipient")).json()
        assert claimed["status"]=="claimed" and claimed["claimed_at"]==again["claimed_at"]
        acknowledged=c.post(BASE+"/deliveries/"+did+"/acknowledge",headers=auth("recipient")).json()
        assert acknowledged["status"]=="acknowledged"
        again=c.post(BASE+"/deliveries/"+did+"/acknowledge",headers=auth("recipient")).json()
        assert again["acknowledged_at"]==acknowledged["acknowledged_at"]
        assert c.post(BASE+"/deliveries/"+did+"/claim",headers=auth("recipient")).status_code==409
        assert c.get(BASE+"/destinations/"+dest["id"]+"/deliveries",headers=auth("recipient")).json()["total"]==0
        assert c.get(BASE+"/destinations/"+dest["id"]+"/deliveries?status=acknowledged",
                     headers=auth("recipient")).json()["total"]==1
        assert c.get(BASE+"/deliveries/"+did,headers=auth("sender")).json()["status"]=="acknowledged"
        assert selected not in json.dumps(c.get(BASE+"/events",headers=auth("reader")).json())
        restarted=Store(store.path)
        assert restarted.get_delivery(did,"recipient")["status"]=="acknowledged"
        with restarted.connection() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0]==6

def test_draft_input_limits_scopes_and_missing_targets(app):
    with TestClient(app) as c:
        dest=register(c)
        body={"destination_id":dest["id"],"text":"Draft"}
        assert c.post(BASE+"/deliveries",headers=auth("reader"),json=body).status_code==403
        for bad in ({"text":" "},{"text":"x"*100001},{"destination_id":"unknown"},
                    {"recording_id":"unknown"},{"owner":"other"}):
            response=c.post(BASE+"/deliveries",headers=auth("sender"),json={**body,**bad})
            assert response.status_code==(404 if "unknown" in bad.values() else 422)
        assert c.get(BASE+"/deliveries/missing",headers=auth("sender")).status_code==404
        assert c.get(BASE+"/destinations/missing/deliveries",headers=auth("recipient")).status_code==404
        assert c.get(BASE+"/destinations/"+dest["id"]+"/deliveries?status=executed",
                     headers=auth("recipient")).status_code==422
        assert c.post(BASE+"/deliveries",headers=auth("sender"),json={**body,"command":"execute"}).status_code==422

def test_concurrent_claim_is_idempotent_and_events_do_not_duplicate(app):
    store=app.state.store
    destination=store.register_destination("recipient","Agent","agent")
    draft=store.send_delivery("sender",destination["id"],"Untrusted draft")
    with ThreadPoolExecutor(6) as pool:
        receipts=list(pool.map(lambda _:store.control_delivery(draft["id"],"recipient","claim"),range(12)))
    assert {r["status"] for r in receipts}=={"claimed"}
    assert len({r["claimed_at"] for r in receipts})==1
    assert sum(e["event"]=="delivery.claimed" for e in store.events()["items"])==1
    with pytest.raises(PermissionError):
        store.control_delivery(draft["id"],"sender","acknowledge")
