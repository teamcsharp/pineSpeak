"""Exercise staged installed-SDK changes without opening Bluetooth."""
import asyncio
import importlib.util
import runpy
import sys
from pathlib import Path
SDK=Path("/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests")
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SDK))
spec=importlib.util.spec_from_file_location("clip.pinespeak_staged_client",ROOT/"runtime/staged/client.py")
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
async def verify():
    device=module.ClipDevice.__new__(module.ClipDevice)
    active=0;maximum=0
    async def command(command,**kw):
        nonlocal active,maximum
        active+=1;maximum=max(active,maximum)
        await asyncio.sleep(.01)
        active-=1
        return {"ok":True}
    device._send_command_unlocked=command
    await asyncio.gather(*(device.send_command("AT+GSTAT") for _ in range(10)))
    assert maximum==1
    ns=runpy.run_path(str(ROOT/"runtime/staged/clip-web.py"))
    sent=[]
    class Device:
        async def send_command(self,command):
            sent.append(command)
            return {"ok":True,"data":{"sessions":[],"total":0}}
    async def get_device():
        return Device()
    fn=ns["api_sessions"];fn.__globals__["get_device"]=get_device
    await fn(2,12)
    assert sent==["AT+LIST?2&12"]
    print("Staged SDK command serialization and pagination passed")
asyncio.run(verify())
