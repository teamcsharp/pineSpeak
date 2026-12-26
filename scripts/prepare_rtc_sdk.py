"""Stage RTC owner integration; do not modify the running SDK or start capture."""
import ast
import hashlib
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SDK=Path("/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests")

def prepare():
    stage=ROOT/"runtime/rtc-stage"
    stage.mkdir(parents=True,exist_ok=True)
    outputs={}
    client=SDK/"clip/client.py"
    old=client.read_text();new=old
    if "# pinespeak: RTC command ownership" not in new:
        marker='        async with self._pinespeak_command_lock:\n            return await self._send_command_unlocked(command, timeout=timeout, expect=expect)'
        replacement='        async with self._pinespeak_command_lock:\n            # pinespeak: RTC command ownership; readers may inspect status.\n            if (getattr(self, "_pinespeak_rtc_active", False)\n                    and getattr(self, "_pinespeak_rtc_command_task", None) is not asyncio.current_task()\n                    and command.strip().upper() not in ("AT+GSTAT", "AT+VERSION")):\n                raise RuntimeError("Live link owns the device; stop it before another operation")\n            return await self._send_command_unlocked(command, timeout=timeout, expect=expect)'
        if marker not in new:
            raise RuntimeError("Existing SDK command serialization changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: RTC notification tap" not in new:
        marker='        frame_type = data[0]\n\n        if frame_type == FRAME_FILE_START:'
        replacement='        frame_type = data[0]\n        # pinespeak: RTC notification tap; the existing owner keeps the BLE link.\n        if frame_type in (0x13, 0x14, 0x15):\n            callback = getattr(self, "_pinespeak_rtc_feed", None)\n            if callback and self._loop:\n                self._loop.call_soon_threadsafe(callback, bytes(data))\n            return\n\n        if frame_type == FRAME_FILE_START:'
        if marker not in new:
            raise RuntimeError("Existing SDK file notification handler changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: adopt exact connected BlueZ cache" not in new:
        marker="    async def connect(self, timeout: float = CONNECT_TIMEOUT"
        helper='    async def _pinespeak_connection_target(self):\n        # pinespeak: adopt exact connected BlueZ cache, never another Clip.\n        # An already-connected peripheral may not advertise after owner restart.\n        import re\n        import sys\n        if sys.platform != "linux" or not isinstance(self.address, str) or not re.fullmatch(\n                r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}", self.address):\n            return self.address\n        try:\n            from bleak.backends.device import BLEDevice\n            from bleak.backends.bluezdbus.manager import get_global_bluez_manager\n            manager = await get_global_bluez_manager()\n            adapter = manager.get_default_adapter()\n            path = adapter + "/dev_" + self.address.upper().replace(":", "_")\n            props = manager._properties.get(path, {}).get("org.bluez.Device1", {})\n            if (str(props.get("Address", "")).upper() == self.address.upper()\n                    and props.get("Connected") is True\n                    and props.get("ServicesResolved") is True):\n                details = dict(props)\n                details.setdefault("Adapter", adapter)\n                details.setdefault("Alias", details.get("Name", self.address))\n                return BLEDevice(self.address, details.get("Name"), {"path": path, "props": details})\n        except Exception as exc:\n            if self._debug:\n                print("[connect] cached device unavailable; using discovery:", type(exc).__name__)\n        return self.address\n\n'
        if marker not in new:
            raise RuntimeError("Existing SDK connection method changed")
        new=new.replace(marker,helper+marker,1)
        original="        self.client = BleakClient(self.address, timeout=timeout)"
        if original not in new:
            raise RuntimeError("Existing SDK client construction changed")
        new=new.replace(original,"        self.client = BleakClient(await self._pinespeak_connection_target(), timeout=timeout)",1)
    if "# pinespeak: observe commands for button-origin exclusions" not in new:
        marker="            return await self._send_command_unlocked(command, timeout=timeout, expect=expect)\n"
        replacement=(
            "            # pinespeak: observe commands for button-origin exclusions, never issue one.\n"
            "            observer = getattr(self, \"_pinespeak_button_journal\", None)\n"
            "            ticket = observer.command_started(self, command) if observer else None\n"
            "            try:\n"
            "                result = await self._send_command_unlocked(command, timeout=timeout, expect=expect)\n"
            "            except BaseException:\n"
            "                if observer:\n"
            "                    observer.command_finished(self, ticket, failed=True)\n"
            "                raise\n"
            "            if observer:\n"
            "                observer.command_finished(self, ticket, result)\n"
            "            return result\n")
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK command observation point changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: observe existing connection lifetime" not in new:
        marker="    async def connect(self, timeout: float = CONNECT_TIMEOUT"
        helper=(
            "    def _pinespeak_button_disconnected(self, client):\n"
            "        # pinespeak: observe existing connection lifetime; no replacement client.\n"
            "        if client is self.client:\n"
            "            observer = getattr(self, \"_pinespeak_button_journal\", None)\n"
            "            if observer:\n"
            "                observer.connection(self, False)\n\n")
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK connection lifecycle changed")
        new=new.replace(marker,helper+marker,1)
        marker="        self.client = BleakClient(await self._pinespeak_connection_target(), timeout=timeout)\n"
        replacement=("        self.client = BleakClient(await self._pinespeak_connection_target(), timeout=timeout,\n"
                     "                                  disconnected_callback=self._pinespeak_button_disconnected)\n")
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK Bleak client construction changed")
        new=new.replace(marker,replacement,1)
        marker="            self._connected = True\n"
        replacement=(marker+"            observer = getattr(self, \"_pinespeak_button_journal\", None)\n"
                     "            if observer:\n"
                     "                observer.connection(self, True)\n")
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK connect completion changed")
        new=new.replace(marker,replacement,1)
        marker="        self._connected = False\n        if self.client is None:\n"
        replacement=("        self._connected = False\n"
                     "        observer = getattr(self, \"_pinespeak_button_journal\", None)\n"
                     "        if observer:\n"
                     "            observer.connection(self, False)\n"
                     "        if self.client is None:\n")
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK client release changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: physical energy observation" not in new:
        marker='        if self._audio_vis_callback and self._loop:\n'
        replacement=('        # pinespeak: physical energy observation; no added BLE subscription.\n'
                     '        observer = getattr(self, "_pinespeak_button_journal", None)\n'
                     '        if observer:\n'
                     '            observer.audio_vis(self, bytes(data))\n\n'+marker)
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK audio visualization callback changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: guarded physical silence stop" not in new:
        marker='    async def _send_command_unlocked(\n'
        helper=('    async def _pinespeak_stop_physical(self, boot_id, epoch, sid, silence_seconds, lease_id, not_after):\n'
                '        # pinespeak: guarded physical silence stop; use the existing command owner.\n'
                '        if not hasattr(self, "_pinespeak_command_lock"):\n'
                '            self._pinespeak_command_lock = asyncio.Lock()\n'
                '        async with self._pinespeak_command_lock:\n'
                '            observer = getattr(self, "_pinespeak_button_journal", None)\n'
                '            if observer is None:\n'
                '                raise ValueError("Physical recording observation is unavailable")\n'
                '            def guard():\n'
                '                observer.validate_silence_stop(self, boot_id, epoch, sid, silence_seconds, lease_id, not_after)\n'
                '            guard()\n'
                '            ticket = observer.command_started(self, "AT+STOP")\n'
                '            try:\n'
                '                result = await self._send_command_unlocked("AT+STOP", timeout=5, pinespeak_guard=guard)\n'
                '            except BaseException:\n'
                '                observer.command_finished(self, ticket, failed=True)\n'
                '                raise\n'
                '            observer.command_finished(self, ticket, result)\n'
                '            observer.confirm_silence_stop(self, boot_id, epoch, sid, result)\n'
                '            return result\n\n')
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK unlocked command method changed")
        new=new.replace(marker,helper+marker,1)
        marker='        expect: Optional[tuple] = None,\n    ) -> dict:\n'
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK unlocked command arguments changed")
        new=new.replace(marker,'        expect: Optional[tuple] = None,\n        pinespeak_guard=None,\n    ) -> dict:\n',1)
        marker='        await self.client.write_gatt_char(CMD_RECV_UUID, encoded)\n'
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK command write point changed")
        new=new.replace(marker,'        if pinespeak_guard is not None:\n            pinespeak_guard()\n'+marker,1)
    outputs[client]=(old,new,"client.py")
    web=SDK/"tools/clip-web.py"
    old=web.read_text();new=old
    if "# pinespeak: same-owner RTC adapter" not in new:
        marker='if __name__ == "__main__":\n    main()'
        replacement='# pinespeak: same-owner RTC adapter; installation never activates capture.\nfrom pinespeak_rtc import install as _install_pinespeak_rtc\n_pinespeak_rtc = _install_pinespeak_rtc(\n    app, get_device,\n    lambda: bool(_sync_progress_info.get("active") or (_sync_task and not _sync_task.done())))\n\nif __name__ == "__main__":\n    main()'
        if marker not in new:
            raise RuntimeError("Existing SDK entry point changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: disconnect only the existing owned device" not in new:
        marker='if __name__ == "__main__":\n    main()'
        cleanup='# pinespeak: disconnect only the existing owned device; never connect at shutdown.\n@app.on_event("shutdown")\nasync def _pinespeak_disconnect_owned_clip():\n    global _device\n    async with _device_lock:\n        existing = _device\n        if existing is not None:\n            try:\n                await asyncio.wait_for(existing.disconnect(), 10)\n            finally:\n                _device = None\n\n'
        if marker not in new:
            raise RuntimeError("Existing SDK shutdown insertion point changed")
        new=new.replace(marker,cleanup+marker,1)
    if "# pinespeak: read-only physical recording journal" not in new:
        marker='if __name__ == "__main__":\n    main()'
        wiring=('# pinespeak: read-only physical recording journal; never connect to observe.\n'
                'from pinespeak_button_events import install as _install_pinespeak_button_events\n'
                '_pinespeak_button_events = _install_pinespeak_button_events(app, lambda: _device)\n\n')
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK button journal insertion point changed")
        new=new.replace(marker,wiring+marker,1)
        marker='    if _device is not None:\n'
        replacement=('    if _device is not None:\n'
                     '        _pinespeak_button_events.attach(_device)\n')
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK device reuse changed")
        new=new.replace(marker,replacement,1)
        marker='        _device = WiFiDevice(_host, _port)\n'
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK WiFi construction changed")
        new=new.replace(marker,marker+'        _pinespeak_button_events.attach(_device)\n',1)
        marker='        await _device.connect(\n'
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK BLE connect call changed")
        new=new.replace(marker,'        _pinespeak_button_events.attach(_device)\n'+marker,1)
    outputs[web]=(old,new,"clip-web.py")
    transfer=SDK/"clip/transfer.py"
    old=transfer.read_text();new=old
    if "# pinespeak: explicit local resume overrides device synced count" not in new:
        marker="        if (not force and not continuous and total_files > 0\n"
        replacement=("        # pinespeak: explicit local resume overrides device synced count.\n"
                     "        if (not force and not continuous and start_file is None and total_files > 0\n")
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK sync shortcut changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: compare full chunks before skipping" not in new:
        marker="if existing_size == len(data):"
        if new.count(marker)!=3:
            raise RuntimeError("Existing SDK chunk write shortcuts changed")
        new=new.replace(marker,"if existing_size == len(data) and file_path.read_bytes() == data:")
        new=new.replace("        files_received = []\n",
                        "        # pinespeak: compare full chunks before skipping; equal size is insufficient.\n        files_received = []\n",1)
    if "# pinespeak: stop waiting when the existing link drops" not in new:
        marker="            # Check if transfer is complete (check device flag, not FileTransfer flag)\n"
        replacement=("            # pinespeak: stop waiting when the existing link drops; flush buffers below.\n"
                     "            if not self.device.is_connected:\n"
                     "                break\n\n"+marker)
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK transfer completion check changed")
        new=new.replace(marker,replacement,1)
    if "# pinespeak: completion requires this requested segment" not in new:
        marker='        result["complete"] = total_files > 0 and on_disk >= total_files\n'
        replacement=('        # pinespeak: completion requires this requested segment, not stale local files.\n'
                     '        first_required = int(start_file[:4]) if start_file else 1\n'
                     '        required_names = {f"{number:04d}.opus" for number in range(first_required, total_files + 1)}\n'
                     '        received_names = {item["name"] for item in result.get("files", [])}\n'
                     '        result["complete"] = (total_files > 0 and on_disk >= total_files\n'
                     '                              and required_names.issubset(received_names))\n')
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK final completion guard changed")
        new=new.replace(marker,replacement,1)
        marker='        if not continuous and total_files > 0 and on_disk < total_files:\n'
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK partial transfer status changed")
        new=new.replace(marker,'        if not continuous and total_files > 0 and not result["complete"]:\n',1)
        marker='            logger.warning("%s: %d of %d file(s) on the disk, kept on the device",\n                           session_id, on_disk, total_files)'
        replacement=('            logger.warning("%s: received %d of %d requested file(s); kept on the device",\n'
                     '                           session_id, len(received_names & required_names), len(required_names))')
        if new.count(marker)!=1:
            raise RuntimeError("Existing SDK partial transfer report changed")
        new=new.replace(marker,replacement,1)
    outputs[transfer]=(old,new,"transfer.py")
    adapter=SDK/"tools/pinespeak_rtc.py"
    outputs[adapter]=(adapter.read_text() if adapter.exists() else None,
                      (ROOT/"integrations/clip_rtc_owner.py").read_text(),"pinespeak_rtc.py")
    button_adapter=SDK/"tools/pinespeak_button_events.py"
    outputs[button_adapter]=(button_adapter.read_text() if button_adapter.exists() else None,
                             (ROOT/"integrations/pinespeak_button_events.py").read_text(),
                             "pinespeak_button_events.py")
    manifest={}
    for target,(before,after,name) in outputs.items():
        ast.parse(after)
        staged=stage/name;staged.write_text(after)
        manifest[str(target)]={"staged":str(staged),
            "before":hashlib.sha256(before.encode()).hexdigest() if before is not None else None,
            "after":hashlib.sha256(after.encode()).hexdigest()}
    (stage/"patches.json").write_text(json.dumps(manifest,indent=2))
    return manifest

if __name__=="__main__":
    print(json.dumps(prepare(),indent=2))
