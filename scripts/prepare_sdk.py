"""Stage minimal patches against installed source; originals remain untouched until install."""
from pathlib import Path
import ast
import json
import hashlib

ROOT=Path(__file__).resolve().parents[1]
SDK=Path("/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests")

def prepare():
    staged=ROOT/"runtime/staged"
    staged.mkdir(parents=True,exist_ok=True)
    patches={}
    web=SDK/"tools/clip-web.py"
    original=web.read_text()
    value=original
    if "# pinespeak: pagination" not in value:
        old='''async def api_sessions():
    device = await get_device()
    resp = await device.send_command("AT+LIST")
    return resp'''
        new='''# pinespeak: pagination; preserve firmware-reported total and page size.
async def api_sessions(page: int = Query(1, ge=1), per_page: int = Query(12, ge=1, le=15)):
    device = await get_device()
    return await device.send_command(f"AT+LIST?{page}&{per_page}")'''
        if old not in value:
            raise RuntimeError("Installed session endpoint changed; review patch")
        value=value.replace(old,new)
        value=value.replace("from fastapi import FastAPI, WebSocket, WebSocketDisconnect",
            "from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query")
        old='''        if isinstance(_device, ClipDevice) and _device.is_connected:
            return _device'''
        new='''        if isinstance(_device, ClipDevice) and _device.is_connected:
            # A timed-out command can leave a connected but unusable link.
            if getattr(_device, "_unsynced", False):
                await _device.disconnect()
            else:
                return _device'''
        if old not in value:
            raise RuntimeError("Installed connection guard changed; review patch")
        value=value.replace(old,new)
    ast.parse(value)
    target=staged/"clip-web.py";target.write_text(value)
    patches[str(web)]={"staged":str(target),"before":hashlib.sha256(original.encode()).hexdigest(),
                      "after":hashlib.sha256(value.encode()).hexdigest()}
    client=SDK/"clip/client.py"
    original=client.read_text()
    value=original
    if "# pinespeak: serialize commands" not in value:
        marker="    async def send_command(\n"
        if value.count(marker)!=1:
            raise RuntimeError("Installed command method changed")
        wrapper='''    # pinespeak: serialize commands; notifications remain independent.
    async def send_command(self, command: str, timeout: float = COMMAND_TIMEOUT,
                           expect: Optional[tuple] = None) -> dict:
        if not hasattr(self, "_pinespeak_command_lock"):
            self._pinespeak_command_lock = asyncio.Lock()
        async with self._pinespeak_command_lock:
            return await self._send_command_unlocked(command, timeout=timeout, expect=expect)

    async def _send_command_unlocked(
'''
        value=value.replace(marker,wrapper)
    ast.parse(value)
    target=staged/"client.py";target.write_text(value)
    patches[str(client)]={"staged":str(target),"before":hashlib.sha256(original.encode()).hexdigest(),
                         "after":hashlib.sha256(value.encode()).hexdigest()}
    (staged/"patches.json").write_text(json.dumps(patches,indent=2))
    return patches

if __name__=="__main__":
    print(json.dumps(prepare(),indent=2))
