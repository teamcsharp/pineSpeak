"""Exercise staged RTC injection with fake commands and notifications, no BLE."""
import asyncio
import importlib.util
import runpy
import sys
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SDK=Path("/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests")
STAGE=ROOT/"runtime/rtc-stage"
sys.path[:0]=[str(STAGE),str(SDK)]
spec=importlib.util.spec_from_file_location("clip.pinespeak_rtc_staged",STAGE/"client.py")
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

async def verify():
    device=module.ClipDevice.__new__(module.ClipDevice)
    device._loop=asyncio.get_running_loop()
    sent=[]
    async def command(command,**kw):
        sent.append(command)
        return {"ok":True}
    device._send_command_unlocked=command
    device._pinespeak_rtc_active=True
    for text in ("AT+START","AT+STOP","AT+DOWNLOAD=123","AT+DELETE=123"):
        try:
            await device.send_command(text)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Command escaped RTC ownership: "+text)
    await device.send_command("AT+GSTAT")
    device._pinespeak_rtc_command_task=asyncio.current_task()
    await device.send_command("AT+STOP")
    assert sent==["AT+GSTAT","AT+STOP"]
    from pinespeak_rtc import RtcOwner
    owner=RtcOwner(lambda:None,lambda:False)
    await owner.command(device,"AT+STOP")
    assert sent[-1]=="AT+STOP"
    received=[]
    device._pinespeak_rtc_feed=received.append
    for raw in (bytes.fromhex("1303313233"),bytes.fromhex("140000010061"),bytes.fromhex("1500")):
        device._file_data_handler(None,bytearray(raw))
    await asyncio.sleep(0)
    assert len(received)==3
    # Read-only cached adoption must match the exact known address and resolve services.
    from bleak.backends.device import BLEDevice
    address="F9:6B:1C:0B:81:12"
    device.address=address;device._debug=False
    path="/org/bluez/hci0/dev_"+address.replace(":","_")
    props={"Address":address,"Name":"Clip B1FB","Alias":"Clip B1FB",
           "Connected":True,"ServicesResolved":True,"Adapter":"/org/bluez/hci0"}
    manager=SimpleNamespace(_properties={path:{"org.bluez.Device1":props}},
                            get_default_adapter=lambda:"/org/bluez/hci0")
    reads=0
    async def cached_manager():
        nonlocal reads
        reads+=1
        return manager
    with patch("bleak.backends.bluezdbus.manager.get_global_bluez_manager",cached_manager):
        target=await device._pinespeak_connection_target()
        assert isinstance(target,BLEDevice) and target.address==address
        assert target.details["path"]==path and target.details["props"] is not props
        for key,value in (("Connected",False),("ServicesResolved",False),("Address","AA:BB:CC:DD:EE:FF")):
            previous=props[key];props[key]=value
            assert await device._pinespeak_connection_target()==address
            props[key]=previous
        saved=manager._properties;manager._properties={}
        assert await device._pinespeak_connection_target()==address
        manager._properties=saved
        previous=device.address;device.address="not-a-mac"
        before=reads
        assert await device._pinespeak_connection_target()=="not-a-mac" and reads==before
        device.address=previous
    # Prove the new target enters this existing client's constructor, never a scanner.
    assert "BleakClient(await self._pinespeak_connection_target(), timeout=timeout," in (STAGE/"client.py").read_text()
    assert "disconnected_callback=self._pinespeak_button_disconnected" in (STAGE/"client.py").read_text()
    ns=runpy.run_path(str(STAGE/"clip-web.py"))
    assert ns["_pinespeak_rtc"].get_device is ns["get_device"]
    paths={route.path for route in ns["app"].routes}
    assert {"/api/rtc","/api/rtc/start","/api/rtc/{lease_id}/frames",
        "/api/rtc/{lease_id}/heartbeat","/api/rtc/{lease_id}/stop"}<=paths
    assert not ns["_pinespeak_rtc"].active()
    assert "/api/button-events" in paths
    journal=ns["_pinespeak_button_events"]
    assert journal.snapshot()["connected"] is False and journal.cursor==0
    # Route installation only observes _device: an absent owner stays absent.
    assert ns["get_device"].__globals__["_device"] is None

    from pinespeak_button_events import ButtonEvents
    import json
    button_device=module.ClipDevice(address=address,debug=False)
    button_device._loop=asyncio.get_running_loop()
    button_device._connected=True
    button_device.client=SimpleNamespace(is_connected=True)
    previous=[]
    button_device.event_callback=previous.append
    button_journal=ButtonEvents(lambda:button_device)
    button_journal.attach(button_device)
    baseline=button_journal.command_started(button_device,"AT+GSTAT")
    button_journal.command_finished(button_device,baseline,{"ok":True,"data":{"state":"IDLE"}})
    sid="20261225010101"
    def notify_state(state,session=sid):
        raw=json.dumps({"event":"state","state":state,"session":session}).encode()
        button_device._notification_handler(None,bytearray(raw))
    notify_state("RECORDING")
    notify_state("IDLE")
    assert len(previous)==2
    assert [e["source"] for e in button_journal.snapshot()["events"]]==["device","device"]
    async def button_command(command,**kw):
        if command=="AT+START=normal":
            notify_state("RECORDING","20261225010102")
            return {"ok":True,"data":{"session":"20261225010102"}}
        return {"ok":True,"data":{"state":"IDLE","session":sid}}
    button_device._send_command_unlocked=button_command
    await button_device.send_command("AT+START=normal")
    assert button_journal.snapshot()["events"][-1]["source"]=="command"
    before=button_journal.connection_epoch
    button_device._pinespeak_button_disconnected(SimpleNamespace())
    assert button_journal.connection_epoch==before
    button_device.client.is_connected=False
    button_device._pinespeak_button_disconnected(button_device.client)
    button_device.client.is_connected=True
    button_journal.connection(button_device,True)
    assert button_journal.snapshot()["connection_epoch"]==before+2
    released=[]
    async def disconnected():released.append(True)
    button_device.client.disconnect=disconnected
    await button_device._release_client()
    assert released==[True] and not button_journal.snapshot()["connected"]
    print("Physical button journal observes existing notifications and local command origins; fast reconnect epochs and no-connect reads passed")

    cleanup=ns["_pinespeak_disconnect_owned_clip"]
    calls=[]
    class Existing:
        async def disconnect(self):
            calls.append("disconnect")
    async def forbidden_get_device():
        raise AssertionError("Shutdown must never create or connect a device")
    cleanup.__globals__["get_device"]=forbidden_get_device
    cleanup.__globals__["_device"]=None
    await cleanup()
    assert calls==[]
    cleanup.__globals__["_device"]=Existing()
    await cleanup()
    assert calls==["disconnect"] and cleanup.__globals__["_device"] is None
    handlers=ns["app"].router.on_shutdown
    assert handlers.index(cleanup)>next(i for i,fn in enumerate(handlers) if fn.__name__=="close_watchdog")


    # A device "all synced" count cannot defeat a requested local repair.
    transfer_spec=importlib.util.spec_from_file_location("clip.pinespeak_transfer_staged",STAGE/"transfer.py")
    transfer_module=importlib.util.module_from_spec(transfer_spec);transfer_spec.loader.exec_module(transfer_module)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="pinespeak-sdk-resume-") as folder:
        folder=Path(folder)
        (folder/"0001.opus").write_bytes(b"synthetic")
        (folder/"0003.opus").write_bytes(b"synthetic gap after first")
        (folder/"20261225000000.opus").write_bytes(b"synthetic merged placeholder")
        sync=transfer_module.SessionSync.__new__(transfer_module.SessionSync)
        calls=[]
        async def download(*args,**kw):
            calls.append(kw)
            return {"files":[],"file_count":0,"total_size":0}
        sync.download_session=download
        info=SimpleNamespace(files=2,synced_files=2)
        result=await sync.sync("20261225000000",folder,session_info=info,start_file="0002.opus",delete_after=False)
        assert len(calls)==1 and calls[0]["start_file"]=="0002.opus"
        assert result["complete"] is False and result["status"]=="incomplete"
        calls.clear()
        result=await sync.sync("20261225000000",folder,session_info=info,delete_after=False)
        assert not calls and result["status"]=="already_synced"

    async def bookmarks(_sid):return []
    class Arriving:
        def __init__(self):self.calls=0
        def items(self):
            self.calls+=1
            return [] if self.calls==1 else [("0001.opus",b"new")]
    for phase in ("normal","tail","final","disconnected"):
        with tempfile.TemporaryDirectory(prefix="pinespeak-sdk-chunk-") as folder:
            folder=Path(folder);chunk=folder/"0001.opus";chunk.write_bytes(b"old")
            transfer=transfer_module.FileTransfer.__new__(transfer_module.FileTransfer)
            transfer._canceled=False
            transfer.commands=SimpleNamespace(get_bookmarks=bookmarks)
            transfer.device=SimpleNamespace(
                _session_files=Arriving() if phase=="tail" else {"0001.opus":b"new"},
                _transfer_complete=phase!="disconnected",is_connected=phase!="disconnected")
            began=asyncio.get_running_loop().time()
            result=await transfer._wait_for_session_files("20261225000000",folder,None,False,
                0 if phase=="final" else 3,expected_files=2)
            assert chunk.read_bytes()==b"new" and result["file_count"]==1
            if phase=="disconnected":
                assert asyncio.get_running_loop().time()-began<2
    # Existing full-count chunks do not prove the requested repair arrived.
    # Identical received chunks still count: the SDK verifies their bytes and
    # records them in files_received even when it skips rewriting the file.
    with tempfile.TemporaryDirectory(prefix="pinespeak-sdk-completion-") as folder:
        folder=Path(folder)
        for name in ("0001.opus","0002.opus"):(folder/name).write_bytes(b"unchanged")
        (folder/"20261225000000.opus").write_bytes(b"merged")
        sync=transfer_module.SessionSync.__new__(transfer_module.SessionSync)
        info=SimpleNamespace(files=2,synced_files=2)
        for start,received,expected in (
            ("0001.opus",{},False),
            ("0001.opus",{"0001.opus":b"unchanged"},False),
            ("0002.opus",{},False),
            ("0002.opus",{"0003.opus":b"unexpected"},False),
            ("0002.opus",{"0002.opus":b"unchanged"},True),
            ("0001.opus",{"0001.opus":b"unchanged","0002.opus":b"unchanged"},True)):
            async def download(*args,**kw):
                transfer=transfer_module.FileTransfer.__new__(transfer_module.FileTransfer)
                transfer._canceled=False
                transfer.commands=SimpleNamespace(get_bookmarks=bookmarks)
                transfer.device=SimpleNamespace(_session_files=received,_transfer_complete=True,is_connected=True)
                return await transfer._wait_for_session_files("20261225000000",folder,None,False,0,expected_files=2)
            sync.download_session=download
            result=await sync.sync("20261225000000",folder,session_info=info,start_file=start,delete_after=False)
            assert result["complete"] is expected,(start,received,result)
            if not expected:assert result["status"]=="incomplete"
        async def forbidden_download(*args,**kw):raise AssertionError("Verified all-synced path should be unchanged")
        sync.download_session=forbidden_download
        result=await sync.sync("20261225000000",folder,session_info=info,delete_after=False)
        assert result["status"]=="already_synced"
    print("Completion requires received requested chunks; full-count stale files cannot mask an interrupted repair")

    print("Equal-size chunk repair passed normal/tail/final paths; link loss retains chunks without timeout wait")

    print("Explicit local resume reaches transfer despite stale device synced count")

    print("Staged RTC ownership/tap/wiring, exact cached-device adoption/fallback and no-connect shutdown passed")
asyncio.run(verify())
