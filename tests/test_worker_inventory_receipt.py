"""Synthetic return retry and complete-inventory observation boundaries."""
import asyncio
import copy
from types import SimpleNamespace

import pytest
from pinespeak.worker import Worker
from test_return_processing import setup, put_recording


def test_quick_flap_transport_failure_resumes_after_backoff_and_fresh_inventory(setup):
    async def scenario():
        config,store=setup
        config.max_attempts=1
        worker=Worker(config,store)
        item={"id":"s1","files":1,"size":4}
        store.session("s1",item)
        async def status():return {"state":"IDLE"}
        async def sessions():return [item]
        async def failed(sid):raise RuntimeError("Link dropped during transfer")
        worker.clip.status=status
        worker.clip.sessions=sessions
        worker.clip.sync=failed
        job=worker.queue_sync("s1")
        try:
            await worker.execute(store.claim(kind="device"))
            row=store.job(job["id"])
            assert row["state"]=="failed" and row["payload"]["retry_on_return"]==1
            assert worker.connected
            # SDK status reconnects before Worker ever observes an absent state.
            await worker.refresh_status()
            assert await worker.discover()
            assert store.job(job["id"])["state"]=="failed"
            with store.connection() as db:
                db.execute("UPDATE jobs SET available_at=0 WHERE id=?",(job["id"],))
            await worker.refresh_status()
            assert store.job(job["id"])["state"]=="failed"
            assert await worker.discover()
            resumed=store.job(job["id"])
            assert resumed["state"]=="queued" and resumed["attempts"]==0
            assert "retry_on_return" not in resumed["payload"]
            assert await worker.discover()
            assert store.jobs()["total"]==1
            async def sync(sid):return {"complete":True}
            worker.clip.sync=sync
            worker.media.import_synced=lambda sid:{"machine_text":"already transcribed"}
            await worker.execute(store.claim(kind="device"))
            assert store.job(job["id"])["state"]=="completed"
        finally:
            await worker.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("blocked",["validation","cancelled","trashed","deleting","device_deleted","delete_unconfirmed"])
def test_inventory_retry_preserves_terminal_user_and_source_boundaries(setup,blocked):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        store.session("s1",{"id":"s1","files":1,"size":4})
        row=put_recording(store,config,"r1","s1")
        job=store.enqueue("sync","blocked",session_id="s1",recording_id=row["id"],
                          payload={} if blocked=="validation" else {"retry_on_return":1})
        store.transition(job["id"],"failed","synthetic terminal failure")
        if blocked=="cancelled":
            store.transition(job["id"],"queued")
            store.control_job(job["id"],"cancel")
        elif blocked=="trashed":
            store.trash("r1","test")
        elif blocked!="validation":
            store.session("s1",state=blocked)
        before=store.job(job["id"])["state"]
        try:
            assert worker.resume_return_retries(fresh_inventory=True)==0
            assert store.job(job["id"])["state"]==before
        finally:
            await worker.close()
    asyncio.run(scenario())



@pytest.mark.parametrize("change",[{"boot_id":"boot-b"},{"connection_epoch":2}])
def test_new_inventory_connection_generation_retries_once_without_waiting(setup,change):
    async def scenario():
        config,store=setup
        config.max_attempts=1
        worker=Worker(config,store)
        item={"id":"s1","files":1,"size":4}
        snapshot=observation()
        async def journal():return dict(snapshot)
        async def status():return {"state":"IDLE"}
        async def sessions():return [item]
        async def failed(sid):raise RuntimeError("Transient transfer failure")
        worker.button_link=SimpleNamespace(journal=journal)
        worker.clip.status=status
        worker.clip.sessions=sessions
        worker.clip.sync=failed
        try:
            assert await worker.discover()
            original=worker.inventory_receipt
            job=store.jobs()["items"][0]
            await worker.execute(store.claim(kind="device"))
            failed_job=store.job(job["id"])
            assert failed_job["state"]=="failed"
            assert failed_job["available_at"]>worker.last_seen
            assert await worker.discover()
            assert store.job(job["id"])["state"]=="failed"
            snapshot.update(change)
            # Status itself cannot infer the BLE owner generation.
            await worker.refresh_status()
            assert store.job(job["id"])["state"]=="failed"
            assert await worker.discover()
            assert worker.inventory_receipt["sequence"]>original["sequence"]
            assert store.job(job["id"])["state"]=="queued"
            assert store.job(job["id"])["attempts"]==0
            # A new failure on this connection is not retried every inventory.
            await worker.execute(store.claim(kind="device"))
            assert store.job(job["id"])["state"]=="failed"
            assert await worker.discover()
            assert await worker.discover()
            assert store.job(job["id"])["state"]=="failed"
            assert store.jobs()["total"]==1
            resumed=[event for event in store.events(limit=500)["items"]
                     if event["event"]=="job.resumed"]
            assert len(resumed)==1
        finally:
            await worker.close()
    asyncio.run(scenario())

def observation(**changes):
    return {"connected":True,"state":"IDLE","boot_id":"boot-a",
            "connection_epoch":1,"cursor":7,"errors":0,**changes}


async def inventory_worker(setup,before,after):
    config,store=setup
    worker=Worker(config,store)
    calls=[]
    items=[{"id":"20261225000001","files":1,"size":4,"detail":{"channels":1}}]
    values=iter([before,after])
    async def journal():
        calls.append("journal")
        value=next(values)
        if isinstance(value,Exception):raise value
        return value
    async def status():
        calls.append("status")
        return {"state":"IDLE"}
    async def sessions():
        calls.append("list")
        return items
    worker.button_link=SimpleNamespace(journal=journal)
    worker.clip.status=status
    worker.clip.sessions=sessions
    return worker,items,calls


def test_stable_complete_inventory_publishes_copied_monotonic_receipt(setup):
    async def scenario():
        worker,items,calls=await inventory_worker(setup,observation(),observation())
        try:
            assert await worker.discover()
            receipt=worker.inventory_receipt
            assert calls==["status","journal","list","journal"]
            assert receipt["sequence"]==1
            assert 0<receipt["started_monotonic"]<=receipt["observed_monotonic"]
            assert receipt["observed_at"]>0
            assert (receipt["boot_id"],receipt["connection_epoch"],receipt["cursor"])==("boot-a",1,7)
            assert receipt["items"]==items
            items[0]["detail"]["channels"]=99
            assert receipt["items"][0]["detail"]["channels"]==1
            assert worker.last_inventory[0]["detail"]["channels"]==1
            saved=copy.deepcopy(receipt)
            worker.publish_inventory_receipt(observation(),observation(cursor=8),0,items)
            assert worker.inventory_receipt==saved
            worker.publish_inventory_receipt(observation(),observation(),receipt["observed_monotonic"],items)
            assert worker.inventory_receipt["sequence"]==2
            assert receipt==saved
        finally:
            await worker.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("changes",[
    {"connection_epoch":2},{"cursor":8},{"boot_id":"boot-b"},{"errors":1},
    {"state":"RECORDING"},{"state":"PAUSED"},{"connected":False},
    {"connection_epoch":True},{"cursor":-1},{"boot_id":""},
])
def test_unstable_observation_never_publishes_receipt_but_library_can_continue(setup,changes):
    async def scenario():
        worker,items,calls=await inventory_worker(setup,observation(),observation(**changes))
        try:
            assert await worker.discover()
            assert worker.inventory_receipt is None
            assert worker.inventory_sequence==0
            assert worker.store.session(items[0]["id"])
            assert worker.store.jobs()["total"]==1
        finally:
            await worker.close()
    asyncio.run(scenario())


def test_unavailable_observer_does_not_block_ordinary_library_sync(setup):
    async def scenario():
        worker,items,calls=await inventory_worker(setup,RuntimeError("Observer unavailable"),None)
        try:
            assert await worker.discover()
            assert calls==["status","journal","list"]
            assert worker.inventory_receipt is None
            assert worker.store.jobs()["total"]==1
        finally:
            await worker.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("state",["RECORDING","PAUSED"])
def test_fresh_busy_observation_prevents_list_without_device_commands(setup,state):
    async def scenario():
        worker,items,calls=await inventory_worker(setup,observation(state=state),None)
        try:
            assert await worker.discover() is False
            assert calls==["status","journal"]
            assert worker.status["state"]==state and worker.status["recording"]
            assert worker.inventory_receipt is None
            assert worker.store.jobs()["total"]==0
        finally:
            await worker.close()
    asyncio.run(scenario())
