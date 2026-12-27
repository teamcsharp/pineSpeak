"""5 GHz Wi-Fi Router Mode & Fast LAN UDP Sync Bridge for clip-web.py.

Listens on UDP 0.0.0.0:8089 for Clip v1.0.0 router-mode announcements (0x40)
and downloads recording sessions over LAN UDP with per-frame + full-file CRC32
verification (~0.15-0.45s vs 4-43s over weak BLE), falling back seamlessly to
BLE whenever Wi-Fi is asleep, out of range, or low battery.
"""
from __future__ import annotations

import asyncio
import binascii
import json
import os
import re
import socket
import struct
import time
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import BaseModel

UDP_FRAME_DATA = 0x01
UDP_FRAME_FILE_ACK = 0x03
UDP_FRAME_FILE_START = 0x10
UDP_FRAME_FILE_END = 0x11
UDP_FRAME_TRANSFER_DONE = 0x12
UDP_FRAME_AT_RESP = 0x20
UDP_FRAME_HEARTBEAT = 0x30
UDP_FRAME_EVENT = 0x40

UDP_DATA_HEADER_SIZE = 9
DEFAULT_UDP_PORT = 8089
CONFIG_PATH = Path("/home/ehm_eckx/pineSpeak/runtime/clip-wifi.json")
STA_IDLE_TTL_S = 310.0  # Firmware turns Wi-Fi off 5 min after last activity on battery


def _detect_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.89.1.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        finally:
            s.close()
    except Exception:
        pass
    return "10.89.1.246"


class _AnnouncementProtocol(asyncio.DatagramProtocol):
    def __init__(self, bridge: "PineSpeakWifiBridge") -> None:
        self.bridge = bridge

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.bridge.on_announcement_datagram(data, addr[0])


class _UdpTransferProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, _addr: tuple[str, int]) -> None:
        self.queue.put_nowait(data)


class WifiJoinRequest(BaseModel):
    ssid: str
    password: str = ""
    server_ip: Optional[str] = None
    auto: bool = False
    keep_on: bool = False


class PineSpeakWifiBridge:
    def __init__(self, get_device: Callable[[], Any]) -> None:
        self.get_device = get_device
        self.listen_port = DEFAULT_UDP_PORT
        self._listener_transport: Optional[asyncio.DatagramTransport] = None
        self._wake_task: Optional[asyncio.Task] = None
        self._udp_lock = asyncio.Lock()

        self.router_ssid: Optional[str] = None
        self.server_ip: str = _detect_lan_ip()
        self.auto_sync: bool = False

        self.sta_up: bool = False
        self.sta_ip: Optional[str] = None
        self.sta_port: int = DEFAULT_UDP_PORT
        self.sta_last_seen: float = 0.0
        self.sta_online_event = asyncio.Event()
        self.last_announcement: Optional[dict[str, Any]] = None

        self.udp_syncs: int = 0
        self.ble_syncs: int = 0
        self.last_transport: Optional[str] = None
        self.last_sync_ms: Optional[float] = None
        self.last_error: Optional[str] = None
        self._load_config()

    def _load_config(self) -> None:
        try:
            if CONFIG_PATH.is_file():
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    if isinstance(data.get("ssid"), str) and data["ssid"].strip():
                        self.router_ssid = data["ssid"].strip()
                    if isinstance(data.get("server_ip"), str) and data["server_ip"].strip():
                        self.server_ip = data["server_ip"].strip()
                    self.auto_sync = bool(data.get("auto", False))
                    if isinstance(data.get("last_ip"), str) and data["last_ip"].strip():
                        self.sta_ip = data["last_ip"].strip()
        except Exception as exc:
            print(f"[wifi-bridge] config load failed: {exc}")

    def _save_config(self) -> None:
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "ssid": self.router_ssid,
                "server_ip": self.server_ip,
                "auto": self.auto_sync,
                "last_ip": self.sta_ip,
                "updated_at": time.time(),
            }
            CONFIG_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except Exception as exc:
            print(f"[wifi-bridge] config save failed: {exc}")

    async def start(self) -> None:
        if self._listener_transport is not None:
            return
        try:
            loop = asyncio.get_running_loop()
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _AnnouncementProtocol(self),
                local_addr=("0.0.0.0", self.listen_port),
            )
            self._listener_transport = transport
            print(f"[wifi-bridge] UDP announcement listener active on 0.0.0.0:{self.listen_port}")
            # If Clip was already on our router before restart, probe its last IP over UDP
            if self.sta_ip:
                try:
                    ping = await self._udp_command(self.sta_ip, self.sta_port, "AT+GSTAT", timeout=1.5)
                    if ping and ping.get("ok"):
                        self.sta_up = True
                        self.sta_last_seen = time.time()
                        self.sta_online_event.set()
                        print(f"[wifi-bridge] Adopted already-online Clip Wi-Fi at {self.sta_ip}:{self.sta_port}")
                except Exception:
                    pass
        except Exception as exc:
            self.last_error = f"udp_listener_failed: {exc}"
            print(f"[wifi-bridge] could not bind UDP {self.listen_port}: {exc}")

    async def stop(self) -> None:
        if self._wake_task and not self._wake_task.done():
            self._wake_task.cancel()
        if self._listener_transport is not None:
            self._listener_transport.close()
            self._listener_transport = None

    def on_announcement_datagram(self, data: bytes, source_ip: str) -> None:
        if len(data) < 3 or data[0] != UDP_FRAME_EVENT:
            return
        length = data[1] | (data[2] << 8)
        if len(data) < 3 + length:
            return
        try:
            payload = json.loads(data[3 : 3 + length].decode("utf-8", errors="replace"))
        except Exception:
            return
        if not isinstance(payload, dict) or payload.get("event") != "wifi":
            return
        status = payload.get("status")
        now = time.time()
        self.last_announcement = {**payload, "source_ip": source_ip, "received_at": now}
        if status == "on":
            ip = str(payload.get("ip") or "").strip()
            if not ip or ip == "0.0.0.0":
                ip = source_ip
            port = int(payload.get("port") or DEFAULT_UDP_PORT)
            self.sta_ip = ip
            self.sta_port = port
            self.sta_up = True
            self.sta_last_seen = now
            self.sta_online_event.set()
            self._save_config()
            print(f"[wifi-bridge] Clip Wi-Fi ONLINE at {ip}:{port} (sessions={payload.get('sessions')}, bat={payload.get('bat')}%)")
        elif status == "off":
            self.sta_up = False
            self.sta_online_event.clear()
            print("[wifi-bridge] Clip Wi-Fi went offline (idle sleep)")

    def is_router_configured(self) -> bool:
        return bool(self.router_ssid)

    def is_sta_reachable(self) -> bool:
        if not self.sta_up or not self.sta_ip:
            return False
        return (time.time() - self.sta_last_seen) < STA_IDLE_TTL_S

    def note_ble_sync(self, elapsed_ms: float) -> None:
        self.ble_syncs += 1
        self.last_transport = "ble"
        self.last_sync_ms = round(elapsed_ms, 1)

    def schedule_background_wake(self) -> None:
        # Never turn Wi-Fi on behind the user's back — Clip hardware refuses
        # physical recording ("Cannot Record / WiFi Is On") while in WIFI_SYNC.
        return

    async def status_dict(self, query_device: bool = False) -> dict[str, Any]:
        ble_wsta = None
        ble_udp = None
        if query_device:
            try:
                device = await self.get_device()
                ble_wsta = await device.send_command("AT+WSTA?", timeout=8.0)
                ble_udp = await device.send_command("AT+UDP?", timeout=8.0)
                wd = (ble_wsta or {}).get("data") or {}
                if isinstance(wd.get("ssid"), str) and wd["ssid"].strip():
                    self.router_ssid = wd["ssid"].strip()
                ip = str(wd.get("ip") or "").strip()
                if ip and ip != "0.0.0.0" and (wd.get("running") is True or str(wd.get("state") or wd.get("status") or wd.get("supp") or "").lower() in ("connected", "on", "sta", "up", "completed")):
                    self.sta_ip = ip
                    self.sta_up = True
                    self.sta_last_seen = time.time()
                ud = (ble_udp or {}).get("data") or {}
                if "auto" in ud:
                    self.auto_sync = bool(ud.get("auto"))
                self._save_config()
            except Exception as exc:
                self.last_error = str(exc)[:200]
        return {
            "ok": True,
            "listener_active": self._listener_transport is not None,
            "listen_port": self.listen_port,
            "router_configured": self.is_router_configured(),
            "ssid": self.router_ssid,
            "server_ip": self.server_ip,
            "auto_sync": self.auto_sync,
            "sta_up": self.is_sta_reachable(),
            "sta_ip": self.sta_ip,
            "sta_port": self.sta_port,
            "sta_age_s": round(time.time() - self.sta_last_seen, 1) if self.sta_last_seen else None,
            "udp_syncs": self.udp_syncs,
            "ble_syncs": self.ble_syncs,
            "last_transport": self.last_transport,
            "last_sync_ms": self.last_sync_ms,
            "last_announcement": self.last_announcement,
            "last_error": self.last_error,
            "ble_wsta": ble_wsta,
            "ble_udp": ble_udp,
        }

    async def scan_networks(self) -> dict[str, Any]:
        device = await self.get_device()
        resp = await device.send_command("AT+WSCAN", timeout=25.0)
        if not resp.get("ok"):
            return {"ok": False, "error": resp.get("error") or resp.get("msg") or "AT+WSCAN failed", "raw": resp}
        data = resp.get("data") or {}
        raw_nets = data.get("networks") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        nets = []
        for n in raw_nets or []:
            if not isinstance(n, dict):
                continue
            ch = n.get("channel") or n.get("ch") or 0
            band = "5" if (isinstance(ch, int) and ch >= 36) or str(n.get("band") or "") == "5" else "2.4"
            sec = str(n.get("security") or n.get("sec") or "unknown")
            joinable = not any(bad in sec.lower() for bad in ("wpa3-only", "wpa3_only", "enterprise", "wep", "eap"))
            nets.append({
                "ssid": str(n.get("ssid") or ""),
                "rssi": n.get("rssi"),
                "channel": ch,
                "band": band,
                "security": sec,
                "joinable": joinable,
            })
        nets.sort(key=lambda x: (0 if x["band"] == "5" else 1, -(x["rssi"] if isinstance(x["rssi"], (int, float)) else -120)))
        return {"ok": True, "networks": nets, "raw": data}

    async def join_router(self, ssid: str, password: str = "", server_ip: Optional[str] = None, auto: bool = False, keep_on: bool = False) -> dict[str, Any]:
        clean_ssid = ssid.strip()
        if not clean_ssid or any(c in clean_ssid for c in (",", '"', "\\", "\r", "\n")):
            return {"ok": False, "error": "Invalid SSID (cannot contain comma, quote, or backslash)"}
        if any(c in password for c in ("\r", "\n")):
            return {"ok": False, "error": "Invalid password"}
        target_server = (server_ip or self.server_ip or _detect_lan_ip()).strip()
        device = await self.get_device()

        # 0. If Wi-Fi is already running, stop it cleanly first so AT+WSTA never fails
        if self.sta_up:
            try:
                await device.send_command("AT+WSTA=off", timeout=8.0)
                self.sta_up = False
            except Exception:
                pass

        # 1. Name the LAN sync server BEFORE joining router so 0x40 announcement fires!
        udp_resp = await device.send_command(f"AT+UDP={target_server},{self.listen_port}", timeout=10.0)
        if not udp_resp.get("ok"):
            return {"ok": False, "error": f"AT+UDP failed: {udp_resp}"}

        # 2. Join the router (WPA2-Personal or open)
        self.sta_online_event.clear()
        cmd = f"AT+WSTA={clean_ssid},{password}" if password else f"AT+WSTA={clean_ssid}"
        join_resp = await device.send_command(cmd, timeout=30.0)
        if not join_resp.get("ok"):
            return {"ok": False, "error": f"AT+WSTA failed: {join_resp}", "raw": join_resp}

        jd = join_resp.get("data") or {}
        ip = str(jd.get("ip") or "").strip()
        port = int(jd.get("port") or DEFAULT_UDP_PORT)
        if not ip or ip == "0.0.0.0":
            try:
                await asyncio.wait_for(self.sta_online_event.wait(), timeout=6.0)
                ip = self.sta_ip or ""
                port = self.sta_port
            except asyncio.TimeoutError:
                q = await device.send_command("AT+WSTA?", timeout=8.0)
                ip = str((q.get("data") or {}).get("ip") or "").strip()

        self.router_ssid = clean_ssid
        self.server_ip = target_server
        self.auto_sync = bool(auto)
        if ip and ip != "0.0.0.0":
            self.sta_ip = ip
            self.sta_port = port
            self.sta_up = True
            self.sta_last_seen = time.time()

        # 3. Disable unattended auto-sync by default so Clip never enters WIFI_SYNC
        #    and blocks physical recording; keep saved credentials in Clip flash!
        auto_resp = await device.send_command(f"AT+UDP=auto,{1 if auto else 0}", timeout=10.0)
        self._save_config()

        # 4. Probe UDP reachability right away!
        udp_ping_ms = None
        udp_ok = False
        if self.sta_ip:
            t0 = time.perf_counter()
            ping = await self._udp_command(self.sta_ip, self.sta_port, "AT+GSTAT", timeout=3.0)
            if ping and ping.get("ok"):
                udp_ok = True
                udp_ping_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                self.sta_last_seen = time.time()

        # 5. Return Clip immediately to IDLE (Wi-Fi OFF) unless keep_on=True so the
        #    physical record button and double-tap work 100% of the time!
        if not keep_on:
            try:
                await device.send_command("AT+WIFI=off", timeout=10.0)
            except Exception:
                pass
            self.sta_up = False
            self.sta_online_event.clear()

        return {
            "ok": True,
            "ssid": clean_ssid,
            "server_ip": target_server,
            "sta_ip": self.sta_ip,
            "sta_port": self.sta_port,
            "sta_up": self.sta_up,
            "auto_sync": self.auto_sync,
            "udp_verified": udp_ok,
            "udp_ping_ms": udp_ping_ms,
            "saved_for_on_demand": not keep_on,
            "join_resp": jd,
            "auto_resp": auto_resp,
        }

    async def wake_sta(self, device=None) -> dict[str, Any]:
        dev = device or await self.get_device()
        self.sta_online_event.clear()
        resp = await dev.send_command("AT+WSTA=on", timeout=25.0)
        if not resp.get("ok"):
            return {"ok": False, "error": f"AT+WSTA=on failed: {resp}"}
        jd = resp.get("data") or {}
        ip = str(jd.get("ip") or "").strip()
        if not ip or ip == "0.0.0.0":
            try:
                await asyncio.wait_for(self.sta_online_event.wait(), timeout=5.0)
                ip = self.sta_ip or ""
            except asyncio.TimeoutError:
                pass
        if ip and ip != "0.0.0.0":
            self.sta_ip = ip
            self.sta_up = True
            self.sta_last_seen = time.time()
            self._save_config()
        return {"ok": True, "sta_up": self.sta_up, "sta_ip": self.sta_ip, "sta_port": self.sta_port}

    async def stop_sta(self) -> dict[str, Any]:
        dev = await self.get_device()
        # Disable auto-kick first so firmware never re-enters WIFI_SYNC automatically
        try:
            await dev.send_command("AT+UDP=auto,0", timeout=8.0)
        except Exception:
            pass
        self.auto_sync = False
        self._save_config()
        resp = await dev.send_command("AT+WIFI=off", timeout=12.0)
        try:
            await dev.send_command("AT+WSTA=off", timeout=10.0)
        except Exception:
            pass
        self.sta_up = False
        self.sta_online_event.clear()
        return {"ok": bool(resp.get("ok")), "sta_up": False, "auto_sync": False, "raw": resp}

    async def _udp_command(self, host: str, port: int, cmd: str, timeout: float = 3.0) -> Optional[dict[str, Any]]:
        loop = asyncio.get_running_loop()
        transport, proto = await loop.create_datagram_endpoint(
            _UdpTransferProtocol, remote_addr=(host, port)
        )
        try:
            line = (cmd.strip() + "\n").encode("utf-8")
            transport.sendto(line)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                rem = max(0.05, deadline - time.monotonic())
                try:
                    pkt = await asyncio.wait_for(proto.queue.get(), timeout=rem)
                except asyncio.TimeoutError:
                    return None
                if pkt and pkt[0] == UDP_FRAME_AT_RESP and len(pkt) >= 3:
                    ln = pkt[1] | (pkt[2] << 8)
                    if len(pkt) >= 3 + ln:
                        return json.loads(pkt[3 : 3 + ln].decode("utf-8", errors="replace"))
            return None
        finally:
            transport.close()

    async def download_session_udp(
        self,
        session_id: str,
        output_dir: Path,
        start_file: Optional[str] = None,
        progress_callback: Optional[Callable[[str, int, int], None]] = None,
        timeout: float = 45.0,
    ) -> dict[str, Any]:
        """Download a session over 5 GHz LAN UDP with CRC32 + NACK verification."""
        if not self.is_sta_reachable() or not self.sta_ip:
            raise RuntimeError("Clip Wi-Fi STA is not up")

        async with self._udp_lock:
            t0 = time.perf_counter()
            host, port = self.sta_ip, self.sta_port
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)

            loop = asyncio.get_running_loop()
            transport, proto = await loop.create_datagram_endpoint(
                _UdpTransferProtocol, remote_addr=(host, port)
            )
            try:
                cmd = f"AT+DOWNLOAD={session_id}:{start_file}\n" if start_file else f"AT+DOWNLOAD={session_id}\n"
                transport.sendto(cmd.encode("utf-8"))

                # Wait up to 2.5s for AT_RESP; if Clip Wi-Fi slept, fail fast for BLE fallback!
                at_resp = None
                resp_deadline = time.monotonic() + 2.5
                buffered_frames: list[bytes] = []
                while time.monotonic() < resp_deadline:
                    rem = max(0.05, resp_deadline - time.monotonic())
                    try:
                        pkt = await asyncio.wait_for(proto.queue.get(), timeout=rem)
                    except asyncio.TimeoutError:
                        break
                    if not pkt:
                        continue
                    if pkt[0] == UDP_FRAME_AT_RESP and len(pkt) >= 3:
                        ln = pkt[1] | (pkt[2] << 8)
                        if len(pkt) >= 3 + ln:
                            at_resp = json.loads(pkt[3 : 3 + ln].decode("utf-8", errors="replace"))
                            break
                    elif pkt[0] in (UDP_FRAME_FILE_START, UDP_FRAME_DATA, UDP_FRAME_FILE_END, UDP_FRAME_TRANSFER_DONE):
                        buffered_frames.append(pkt)

                if at_resp is None:
                    self.sta_up = False
                    raise RuntimeError("Clip UDP did not respond (Wi-Fi asleep or unreachable)")
                if not at_resp.get("ok"):
                    raise RuntimeError(f"Clip UDP rejected AT+DOWNLOAD: {at_resp}")

                dl_data = at_resp.get("data") or {}
                expected_files = dl_data.get("total") or dl_data.get("files") or None
                if isinstance(expected_files, int) and start_file and start_file[:4].isdigit():
                    expected_files = max(1, expected_files - (int(start_file[:4]) - 1))

                for bf in buffered_frames:
                    proto.queue.put_nowait(bf)

                files_received: list[dict[str, Any]] = []
                verified_names: set[str] = set()
                current_name: Optional[str] = None
                current_size = 0
                current_data = bytearray()
                file_crc = 0
                expected_seq = 0
                file_invalid = False
                transfer_done = False
                all_files_in_at: Optional[float] = None
                last_rx = time.monotonic()
                last_hb = time.monotonic()
                deadline = time.monotonic() + timeout

                while time.monotonic() < deadline:
                    now_m = time.monotonic()
                    if now_m - last_hb >= 4.0:
                        transport.sendto(bytes([UDP_FRAME_HEARTBEAT]) + struct.pack("<I", int(time.time()) & 0xFFFFFFFF))
                        last_hb = now_m

                    wait_s = 0.25 if all_files_in_at is not None else 1.0
                    try:
                        pkt = await asyncio.wait_for(proto.queue.get(), timeout=wait_s)
                    except asyncio.TimeoutError:
                        if all_files_in_at is not None and (time.monotonic() - all_files_in_at) >= 1.2:
                            transfer_done = True
                            break
                        if (time.monotonic() - last_rx) >= 8.0:
                            raise RuntimeError("Clip UDP transfer stalled")
                        continue

                    if not pkt:
                        continue
                    ftype = pkt[0]
                    last_rx = time.monotonic()

                    if ftype == UDP_FRAME_FILE_START and len(pkt) >= 3:
                        fn_len = pkt[1]
                        if len(pkt) >= 2 + fn_len + 4:
                            current_name = pkt[2 : 2 + fn_len].decode("utf-8", errors="replace")
                            current_size = struct.unpack("<I", pkt[2 + fn_len : 2 + fn_len + 4])[0]
                            current_data = bytearray()
                            file_crc = 0
                            expected_seq = 0
                            file_invalid = False
                    elif ftype == UDP_FRAME_DATA and current_name is not None and len(pkt) >= UDP_DATA_HEADER_SIZE:
                        seq = pkt[1] | (pkt[2] << 8)
                        dlen = pkt[3] | (pkt[4] << 8)
                        rcrc = struct.unpack("<I", pkt[5:9])[0]
                        if len(pkt) < UDP_DATA_HEADER_SIZE + dlen:
                            file_invalid = True
                            continue
                        payload = pkt[UDP_DATA_HEADER_SIZE : UDP_DATA_HEADER_SIZE + dlen]
                        if (binascii.crc32(payload) & 0xFFFFFFFF) != rcrc or seq != expected_seq:
                            file_invalid = True
                            continue
                        expected_seq = (expected_seq + 1) & 0xFFFF
                        current_data.extend(payload)
                        file_crc = binascii.crc32(payload, file_crc) & 0xFFFFFFFF
                    elif ftype == UDP_FRAME_FILE_END and len(pkt) >= 5:
                        scrc = struct.unpack("<I", pkt[1:5])[0]
                        ok_file = (
                            current_name is not None
                            and not file_invalid
                            and len(current_data) == current_size
                            and file_crc == scrc
                        )
                        if ok_file:
                            transport.sendto(bytes([UDP_FRAME_FILE_ACK, 0x00]))
                            if current_name not in verified_names:
                                safe_name = Path(current_name).name
                                out_path = output_dir / safe_name
                                tmp_path = output_dir / (safe_name + ".part")
                                tmp_path.write_bytes(bytes(current_data))
                                os.replace(tmp_path, out_path)
                                verified_names.add(current_name)
                                files_received.append({"name": safe_name, "path": str(out_path), "size": len(current_data)})
                                if progress_callback:
                                    progress_callback(safe_name, len(files_received), sum(f["size"] for f in files_received))
                            if expected_files and len(files_received) >= expected_files and all_files_in_at is None:
                                all_files_in_at = time.monotonic()
                        else:
                            transport.sendto(bytes([UDP_FRAME_FILE_ACK, 0x01]))
                        current_name = None
                        current_data = bytearray()
                    elif ftype == UDP_FRAME_TRANSFER_DONE:
                        transfer_done = True
                        break

                if not files_received:
                    raise RuntimeError("Clip UDP transfer received 0 verified files")
                if not transfer_done and expected_files and len(files_received) < expected_files:
                    raise RuntimeError(f"Clip UDP transfer incomplete ({len(files_received)}/{expected_files} files)")

                chunk_files = sorted(
                    [f for f in output_dir.glob("*.opus") if re.match(r"^\d{4}$", f.stem)],
                    key=lambda f: int(f.stem),
                )
                merged_path = output_dir / f"{session_id}.opus"
                if chunk_files:
                    with open(merged_path, "wb") as out_fp:
                        for cf in chunk_files:
                            out_fp.write(cf.read_bytes())

                session_json_path = output_dir / "session.json"
                if not session_json_path.exists():
                    session_json_path.write_text(json.dumps({
                        "session_id": session_id,
                        "mode": "normal",
                        "channels": 1,
                        "sample_rate": 16000,
                    }, indent=2))

                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                self.sta_last_seen = time.time()
                self.udp_syncs += 1
                self.last_transport = "wifi_udp"
                self.last_sync_ms = elapsed_ms
                self.last_error = None
                total_size = sum(f["size"] for f in files_received)
                print(f"[wifi-bridge] UDP synced {session_id}: {len(files_received)} file(s), {total_size} B in {elapsed_ms} ms ({(total_size / max(elapsed_ms, 1.0)):.1f} KB/s)")
                return {
                    "session_id": session_id,
                    "files": files_received,
                    "file_count": len(files_received),
                    "total_size": total_size,
                    "complete": True,
                    "status": "synced",
                    "transport": "wifi_udp",
                    "elapsed_ms": elapsed_ms,
                    "merged_file": str(merged_path) if merged_path.exists() else None,
                    "session_json": str(session_json_path),
                    "channels": 1,
                    "sample_rate": 16000,
                    "audio_mode": "normal",
                }
            finally:
                transport.close()


def install(app, get_device) -> PineSpeakWifiBridge:
    bridge = PineSpeakWifiBridge(get_device)

    @app.on_event("startup")
    async def _start_wifi_bridge():
        await bridge.start()

    @app.on_event("shutdown")
    async def _stop_wifi_bridge():
        await bridge.stop()

    @app.get("/api/wifi/status")
    async def api_wifi_status(query: bool = False):
        return await bridge.status_dict(query_device=query)

    @app.post("/api/wifi/scan")
    async def api_wifi_scan():
        return await bridge.scan_networks()

    @app.post("/api/wifi/join")
    async def api_wifi_join(req: WifiJoinRequest):
        return await bridge.join_router(req.ssid, req.password, req.server_ip, req.auto, req.keep_on)

    @app.post("/api/wifi/wake")
    async def api_wifi_wake():
        return await bridge.wake_sta()

    @app.post("/api/wifi/off")
    async def api_wifi_off():
        return await bridge.stop_sta()

    return bridge
