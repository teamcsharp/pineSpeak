"""PineLink — Standalone low-level Windows background service for PineSpeak.

Extends PineSpeak from the Spark server to any local Windows PC, working both
outside PineBox (via http://127.0.0.1:8189 REST + SSE API, CLI, and standalone
Win32 pendant dictation) and seamlessly alongside PineBox Desktop (serving as a
24/7 warm local Handy Parakeet V3 / ONNX transcription accelerator with zero
reload lag across PineBox restarts).
"""
from __future__ import annotations

import base64
import collections
import concurrent.futures
import ctypes
import ctypes.wintypes
import hashlib
import html
import http.client
import json
import logging
import os
import queue
import re
import shutil
import socket
from datetime import datetime
import sqlite3
import struct
import subprocess
import sys
import tempfile
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SERVICE_NAME = "pineLink"
SERVICE_VERSION = "1.0.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8189

log = logging.getLogger("pinelink")


# ---------------------------------------------------------------------------
# Configuration & Identity Discovery
# ---------------------------------------------------------------------------

def _appdata_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base)


def _localappdata_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base)


def _antigravity_window(title: str) -> str | None:
    """Antigravity cuts "conversation - project - Antigravity" to 28 characters. Its own list of
    conversations has the whole name; only names and project folders are read from it, never what was said."""
    stem = re.sub(r"(?:\.\.\.|\u2026)$", "", title)
    index = Path.home() / ".gemini" / "antigravity" / "conversation_summaries.db"
    if not index.is_file():
        return None
    try:
        db = sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=0.2)
        try:
            rows = db.execute("SELECT title, workspace_uris FROM conversation_summaries WHERE title != '' "
                              "ORDER BY last_modified_time DESC LIMIT 500").fetchall()
        finally:
            db.close()
        for name, folders in rows:
            folder = next(iter(json.loads(folders or "[]") or []), "")
            project = urllib.parse.unquote(str(folder)).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            full = " - ".join(x for x in (" ".join(name.split()), project, "Antigravity") if x)
            if full == title or (stem != title and full.startswith(stem)) or name == title:
                return full
    except (sqlite3.Error, ValueError, TypeError, OSError):
        pass
    return None


_whole_tabs: dict[tuple[str, str], str] = {}


def _claude_tab(stem: str, project: str) -> str | None:
    """Claude Code cuts the name of its tab after 24 characters. Its session files hold the whole name; nothing else is taken from them."""
    if (stem, project) in _whole_tabs:
        return _whole_tabs[stem, project]
    slug = "-" + re.sub(r"[^a-z0-9]", "-", project.lower())
    try:
        found = [f for d in (Path.home() / ".claude" / "projects").iterdir() if d.name.lower().endswith(slug) for f in d.glob("*.jsonl")]
        for file in sorted(found, key=lambda f: f.stat().st_mtime, reverse=True)[:40]:
            with file.open("rb") as h:
                h.seek(max(0, file.stat().st_size - 1_500_000))
                names = re.findall(rb'"(?:aiTitle|customTitle)":("(?:[^"\\]|\\.)*")', h.read())
            for raw in reversed(names):
                name = " ".join(json.loads(raw).split())
                if name.startswith(stem):
                    _whole_tabs[stem, project] = name
                    return name
    except (OSError, ValueError):
        pass
    return None


def window_name(info: dict[str, Any], limit: int = 300) -> str:
    """The window words went to, as "tab - project - program", with the program's name kept when it is long."""
    title = " ".join(str(info.get("title") or "").split())
    exe = str(info.get("exe") or "").lower()
    cut = re.search(r"(?:\.\.\.|\u2026)$", title)
    if title and title != "Antigravity" and (exe == "antigravity.exe" or (not exe and cut and len(title) == 28)):
        full = _antigravity_window(title)
        if full:
            title = full
        elif exe:
            parts = title[:cut.start()].split(" - ") if cut else title.split(" - ")
            if len(parts) > 1 and parts[-1] and "Antigravity".startswith(parts[-1]):
                parts.pop()
            elif cut:
                parts[-1] += "\u2026"
            title = " - ".join([*parts, "Antigravity"])
    tab = re.match(r"(.+?)(?:\u2026|\.\.\.) - (.+) - ((?:Visual Studio Code|Cursor).*)$", title)
    if tab:
        whole = _claude_tab(tab[1], tab[2])
        if whole:
            title = " - ".join([whole, tab[2], tab[3]])
    if not title:
        return {"antigravity.exe": "Antigravity", "code.exe": "Visual Studio Code"}.get(exe, "")
    if len(title) > limit:
        parts = title.split(" - ")
        tail = " - " + " - ".join(parts[-2:]) if len(parts) > 2 else " - " + parts[-1] if len(parts) > 1 else ""
        if len(tail) > limit - 20:
            tail = ""
        title = title[:limit - len(tail) - 1].rstrip() + "\u2026" + tail
    return title


# A conversation with one person, by the title of its window: the same list as in pinespeak/archive.py.
PEOPLE = (("Discord", re.compile(r"(?:\(\d+\+?\) )?(?:\u2022 )?@(.+) - Discord")), ("Discord", re.compile(r"(?:\(\d+\+?\) )?(?:\u2022 )?Discord \| @(.+?)(?: [-\u2013\u2014] .+)?")),
          ("Slack", re.compile(r"(?:[!*] )?(.+?) \(DM\) - .+ - Slack")), ("Microsoft Teams", re.compile(r"(?:\(\d+\) )?Chat \| (.+?) \| (?:.+ \| )?Microsoft Teams")))


def person_in(window: str) -> tuple[str, str] | None:
    for app, title in PEOPLE:
        found = title.fullmatch((window or "").strip())
        if found:
            return app, found[1].strip()
    return None


_STATUS = re.compile(r", (?:online|idle|do not disturb|offline|invisible|streaming|mobile)$", re.I)


def portraits_of(name: str, pictures: list[dict[str, Any]], top: int) -> list[dict[str, Any]]:
    """Where this person's picture may be in the window of their chat, the best place first.

    The title has the name a person shows, the picture often the one of their account, such as "kim.lee" for "Kim".
    Anything may lie over a picture, so whoever cuts it out looks at more than the first."""
    who, plain = name.casefold(), lambda n: re.sub(r"[^\w]|_", "", n.casefold())
    named = lambda p: str(p.get("name") or "")
    large = lambda found: sorted(found, key=lambda p: -p["width"])
    exact = [p for p in pictures if who in re.split(r", |'s |\u2019s ", named(p).casefold()) or named(p).casefold().endswith(" of " + who)]
    faces = [p for p in pictures if _STATUS.search(named(p))]
    account = lambda p: _STATUS.sub("", named(p))
    found = large(exact)
    # The profile beside the chat has the only large picture, and the chat's header the only small one.
    for place in ([p for p in faces if p["width"] >= 60 and p["top"] - top < 330], [p for p in faces if p["top"] - top < 130]):
        if not exact and len({account(p) for p in place}) == 1:
            found += large(place)
    # The same person in the list of chats: known by the account found above, or as the only one whose account begins with the name.
    accounts = {account(p) for p in found if _STATUS.search(named(p))}
    if not accounts and len(plain(name)) >= 4:
        close = {account(p) for p in faces if plain(account(p)).startswith(plain(name))}
        accounts = close if len(close) == 1 else set()
    return found + [p for p in large(faces) if account(p) in accounts and p not in found]


def round_picture(wide: int, high: int, raw: bytes, dot: bool) -> bytes | None:
    """The picture without the dot of the status at its lower right. None if this is no round picture, but what lies over it."""
    at = lambda x, y: raw[(y * wide + x) * 4:(y * wide + x) * 4 + 3]
    middle, side = (wide - 1) / 2, min(wide, high)
    if side < 16 or abs(wide - high) > 3:
        return None
    around = [at(x, y) for y in range(high) for x in range(wide) if (x < middle or y < middle) and ((x - middle) ** 2 + (y - middle) ** 2) ** .5 > side / 2 + 1.5]
    if not around or any(max(p[k] for p in around) - min(p[k] for p in around) > 24 for k in range(3)):
        return None  # letters or another picture reach into the corners
    if len({at(x, y) for y in range(high // 4, high * 3 // 4) for x in range(wide // 4, wide * 3 // 4)}) < 2:
        return None
    if not dot:
        return raw
    out, spot, size = bytearray(raw), side * .845, side * (.27 if side < 60 else .2)
    for y in range(high):
        for x in range(wide):
            if (x - spot) ** 2 + (y - spot) ** 2 <= size ** 2:  # the other side of the picture takes its place
                out[(y * wide + x) * 4:(y * wide + x) * 4 + 4] = raw[(y * wide + wide - 1 - x) * 4:(y * wide + wide - 1 - x) * 4 + 4]
    return bytes(out)


_WEB_WINDOWS = {"msedge.exe": "Edge", "chrome.exe": "Chrome", "brave.exe": "Brave"}


def small_windows() -> list[dict[str, Any]]:
    """Widgets of other programs: small, nearly square windows that stay on top or have no button in the taskbar."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes
    u32, dwm, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi"), ctypes.WinDLL("kernel32")
    handle = ctypes.c_void_p
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, handle, wintypes.LPARAM)
    u32.EnumWindows.argtypes, u32.IsWindowVisible.argtypes = [proc, wintypes.LPARAM], [handle]
    u32.GetWindowRect.argtypes, u32.GetWindowLongW.argtypes = [handle, handle], [handle, ctypes.c_int]
    u32.GetWindowThreadProcessId.argtypes = [handle, handle]
    dwm.DwmGetWindowAttribute.argtypes = [handle, wintypes.DWORD, handle, wintypes.DWORD]
    k32.OpenProcess.argtypes, k32.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], handle
    k32.QueryFullProcessImageNameW.argtypes, k32.CloseHandle.argtypes = [handle, wintypes.DWORD, wintypes.LPWSTR, handle], [handle]
    found: list[dict[str, Any]] = []

    def program(hwnd: Any) -> str:
        pid, size, path = wintypes.DWORD(), wintypes.DWORD(500), ctypes.create_unicode_buffer(500)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        opened = k32.OpenProcess(0x1000, False, pid.value)
        if not opened:
            return ""
        try:
            return os.path.splitext(os.path.basename(path.value))[0] if k32.QueryFullProcessImageNameW(opened, 0, path, ctypes.byref(size)) else ""
        finally:
            k32.CloseHandle(opened)

    def each(hwnd: Any, _more: int) -> bool:
        hidden, r = ctypes.c_int(), wintypes.RECT()
        if not u32.IsWindowVisible(hwnd) or not u32.GetWindowLongW(hwnd, -20) & 0x88:
            return True
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(hidden), 4)
        u32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if hidden.value or not (32 <= w <= 640 and 32 <= h <= 640 and .75 <= w / h <= 1.34):
            return True
        name = program(hwnd)
        if name and name.lower() != "pinespeak":
            found.append({"name": name, "x": r.left, "y": r.top, "width": w, "height": h})
        return True
    try:  # real pixels, whatever this program was told about scaling
        u32.SetThreadDpiAwarenessContext.argtypes, u32.SetThreadDpiAwarenessContext.restype = [handle], handle
        before = u32.SetThreadDpiAwarenessContext(handle(-4))
    except AttributeError:
        before = None
    try:
        u32.EnumWindows(proc(each), 0)
    finally:
        if before:
            u32.SetThreadDpiAwarenessContext(before)
    return found[:40]


def shows_itself(exe: str, name: str) -> bool:
    """False when a window belongs to something else than the program that draws it, such as a site opened as an app."""
    exe, last = exe.lower(), re.split(r" [-\u2013\u2014] ", name)[-1]
    return bool(exe) and exe != "applicationframehost.exe" and _WEB_WINDOWS.get(exe, "") in last


def one_colour(bgra: bytes, mask: bytes | None = None) -> bytes | None:
    """Grey and opacity for each pixel, from dark to near white, so that any program's icon reads on the dark page."""
    alpha = bgra[3::4]
    if not any(alpha):  # an old icon, which has a separate mask: black is where the picture shows
        alpha = bytes(0 if m else 255 for m in mask[::4]) if mask else bytes([255]) * len(alpha)
    if not any(alpha):
        return None
    grey = [(bgra[k] * 29 + bgra[k + 1] * 150 + bgra[k + 2] * 77) >> 8 for k in range(0, len(bgra), 4)]
    seen = sorted(g for g, a in zip(grey, alpha) if a > 128) or [0]
    low, high = seen[len(seen) // 50], seen[-1 - len(seen) // 50]
    out = bytearray()
    for g, a in zip(grey, alpha):
        out += bytes((235 if high - low < 12 else 110 + max(0, min(130, (g - low) * 130 // (high - low))), a))
    return bytes(out)


def program_icon(path: str, size: int = 64) -> bytes | None:
    """The icon inside a program, as a one-colour PNG."""
    u32, g32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    w = ctypes.wintypes

    class IconInfo(ctypes.Structure):
        _fields_ = [("icon", w.BOOL), ("x", w.DWORD), ("y", w.DWORD), ("mask", w.HBITMAP), ("color", w.HBITMAP)]

    u32.PrivateExtractIconsW.argtypes = [w.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(w.HICON), ctypes.c_void_p, w.UINT, w.UINT]
    u32.PrivateExtractIconsW.restype = w.UINT
    u32.GetIconInfo.argtypes, u32.DestroyIcon.argtypes = [w.HICON, ctypes.POINTER(IconInfo)], [w.HICON]
    u32.GetDC.argtypes, u32.GetDC.restype, u32.ReleaseDC.argtypes = [w.HWND], w.HDC, [w.HWND, w.HDC]
    g32.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
    g32.DeleteObject.argtypes = [w.HGDIOBJ]
    icon, info = w.HICON(), IconInfo()
    if u32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(icon), None, 1, 0) != 1 or not icon:
        return None
    dc = u32.GetDC(None)
    try:
        if not u32.GetIconInfo(icon, ctypes.byref(info)):
            return None

        def pixels(bitmap: Any) -> bytes | None:
            head = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, size, -size, 1, 32, 0, 0, 0, 0, 0, 0), 40 + 1024)
            buf = ctypes.create_string_buffer(size * size * 4)
            return buf.raw if bitmap and g32.GetDIBits(dc, bitmap, 0, size, buf, head, 0) == size else None

        colour = pixels(info.color)
        spots = one_colour(colour, pixels(info.mask)) if colour else None
    finally:
        for bitmap in (info.color, info.mask):
            if bitmap:
                g32.DeleteObject(bitmap)
        u32.ReleaseDC(None, dc)
        u32.DestroyIcon(icon)
    if not spots:
        return None
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + spots[y * size * 2:(y + 1) * size * 2] for y in range(size))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 4, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows, 9)) + part(b"IEND", b"")


def pinelink_data_dir() -> Path:
    override = os.environ.get("PINELINK_DATA_DIR")
    d = Path(override) if override else (_appdata_dir() / "PineLink")
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_config() -> dict[str, Any]:
    """Auto-discover Spark/PineSpeak credentials from PineLink config, env, or PineBox."""
    cfg: dict[str, Any] = {
        "host": os.environ.get("PINELINK_HOST", DEFAULT_HOST),
        "port": int(os.environ.get("PINELINK_PORT", str(DEFAULT_PORT))),
        "spark_url": os.environ.get("PINELINK_SPARK_URL", "").strip().rstrip("/"),
        "api_key": os.environ.get("PINELINK_API_KEY", "").strip(),
        "api_prefix": os.environ.get("PINELINK_API_PREFIX", "/api/pinespeak").rstrip("/"),
        "pinespeak_url": os.environ.get("PINELINK_PINESPEAK_URL", "").strip().rstrip("/"),
        "pinespeak_token": os.environ.get("PINELINK_PINESPEAK_TOKEN", "").strip(),
        "standalone_live_link": os.environ.get("PINELINK_STANDALONE_LIVE_LINK", "1") != "0",
        "auto_walkup_rtc": os.environ.get("PINELINK_AUTO_WALKUP_RTC", "0") == "1",
        "rtc_idle_pause_seconds": float(os.environ.get("PINELINK_RTC_IDLE_PAUSE", "45")),
        "silence_seconds": 1.5,
        "local_asr_enabled": os.environ.get("PINELINK_LOCAL_ASR", "1") != "0",
        "local_asr_url": os.environ.get("PINELINK_LOCAL_ASR_URL", "").strip().rstrip("/"),
    }

    # 1. Explicit PineLink config file (%APPDATA%\PineLink\config.json)
    cfg_file = pinelink_data_dir() / "config.json"
    if cfg_file.is_file():
        try:
            saved = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
            if isinstance(saved, dict):
                for key in (
                    "host", "port", "spark_url", "api_key", "api_prefix",
                    "pinespeak_url", "pinespeak_token", "standalone_live_link",
                    "auto_walkup_rtc", "rtc_idle_pause_seconds", "rtc_silence_seconds",
                    "silence_seconds", "local_asr_enabled", "local_asr_url", "backup_dir",
                    "mute_while_recording",
                    "mute_microphone",
                    "stand_in",
                    "screenshot",
                    "screenshot_then",
                    "screenshot_when",
                    "speak_into_document",
                    "sound_name",
                    "screenshot_area",
                    "anxiety",
                ):
                    if key in saved and saved[key] not in (None, ""):
                        cfg[key] = saved[key]
        except Exception as exc:
            log.warning("Could not parse %s: %s", cfg_file, exc)

    # 2. Auto-discover from PineBox Desktop config (%APPDATA%\pinebox-desktop\pinebox-desktop.json)
    pinebox_cfg = _appdata_dir() / "pinebox-desktop" / "pinebox-desktop.json"
    if (not cfg["spark_url"] or not cfg["api_key"]) and pinebox_cfg.is_file():
        try:
            pb = json.loads(pinebox_cfg.read_text(encoding="utf-8-sig"))
            if not cfg["spark_url"] and isinstance(pb.get("baseUrl"), str) and pb["baseUrl"].strip():
                cfg["spark_url"] = pb["baseUrl"].strip().rstrip("/")
            if not cfg["api_key"] and isinstance(pb.get("apiKey"), str) and pb["apiKey"].strip():
                cfg["api_key"] = pb["apiKey"].strip()
            if isinstance(pb.get("pinespeakSilenceSeconds"), (int, float)):
                s = float(pb["pinespeakSilenceSeconds"])
                if 0.02 <= s <= 4.0:
                    cfg["silence_seconds"] = s
        except Exception as exc:
            log.warning("Could not read PineBox config %s: %s", pinebox_cfg, exc)

    # Direct PineSpeak service mode (:8179) — bypasses overloaded spark-agent (:8096)
    # whenever pinespeak_url + pinespeak_token are configured so double-tap, Live Link,
    # and local ASR always respond in ~15ms even during heavy TV/LLM load on Spark.
    if cfg["pinespeak_url"] and cfg["pinespeak_token"]:
        cfg["spark_url"] = cfg["pinespeak_url"]
        cfg["api_key"] = cfg["pinespeak_token"]
        cfg["api_prefix"] = "/api/v1/pinespeak"

    cfg["port"] = int(cfg.get("port") or DEFAULT_PORT)
    return cfg


def load_pinebox_signin() -> tuple[str, str] | None:
    """The server and key Pine Box Desktop on this computer is signed in with."""
    try:
        path = _appdata_dir() / "pinebox-desktop" / "pinebox-desktop.json"
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
        base, key = str(saved.get("baseUrl") or "").strip(), str(saved.get("apiKey") or "").strip()
    except (OSError, ValueError, AttributeError):
        return None
    return (base, key) if key and urllib.parse.urlsplit(base).hostname else None


def save_config_values(values: dict[str, Any]) -> None:
    """Add settings to PineLink's config file and keep everything already in it."""
    path = pinelink_data_dir() / "config.json"
    saved: dict[str, Any] = {}
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(saved, dict):
            raise ValueError("PineLink config.json is not an object")
    partial = path.with_suffix(".json.part")
    partial.write_text(json.dumps({**saved, **values}, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, path)


def load_client_instance() -> str:
    """Share PineBox's desktop client_instance when available so Spark recognizes this PC."""
    valid = lambda v: isinstance(v, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{16,128}", v))
    candidates = [
        _appdata_dir() / "pinebox-desktop" / "pinespeak-desktop.json",
        pinelink_data_dir() / "identity.json",
    ]
    for path in candidates:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                cid = data.get("client_instance")
                if valid(cid):
                    return cid
            except Exception:
                pass
    cid = str(uuid.uuid4())
    ident_file = pinelink_data_dir() / "identity.json"
    try:
        ident_file.write_text(json.dumps({"version": 1, "client_instance": cid}) + "\n", encoding="utf-8")
    except Exception:
        pass
    return cid


# ---------------------------------------------------------------------------
# Low-Level Windows Integration (Idle Time, Clipboard, Win32 Paste Daemon)
# ---------------------------------------------------------------------------

class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.wintypes.UINT), ("dwTime", ctypes.wintypes.DWORD)]


class Win32Bridge:
    """Low-level Windows desktop integration: idle presence, clipboard, and SendInput paste."""

    def __init__(self, script_dir: Path):
        self.script_dir = script_dir
        self.is_win = os.name == "nt"
        self._lock = threading.Lock()
        self._exe: Path | None = None
        self._proc: subprocess.Popen | None = None

    def idle_seconds(self) -> float | None:
        if not self.is_win:
            return None
        try:
            lii = _LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                return None
            tick = ctypes.windll.kernel32.GetTickCount64() & 0xFFFFFFFF
            elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
            return elapsed_ms / 1000.0
        except Exception:
            return None

    def can_insert(self) -> bool:
        """False while Windows is locked or shows a secure prompt: nothing can be typed."""
        if not self.is_win:
            return True
        try:
            u32 = ctypes.WinDLL("user32")
            u32.OpenInputDesktop.restype = ctypes.c_void_p
            desk = u32.OpenInputDesktop(0, False, 0x0001)
            if not desk:
                return False
            try:
                name = ctypes.create_unicode_buffer(64)
                u32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
                ok = u32.GetUserObjectInformationW(desk, 2, name, ctypes.sizeof(name), None)
                return bool(ok) and name.value.lower() == "default"
            finally:
                u32.CloseDesktop(ctypes.c_void_p(desk))
        except Exception:
            return False

    @staticmethod
    def _program(pid: int, whole: bool = False) -> str:
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = ctypes.wintypes.HANDLE
        k32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
        k32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        k32.QueryFullProcessImageNameW.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD, ctypes.wintypes.LPWSTR,
                                                   ctypes.POINTER(ctypes.wintypes.DWORD)]
        handle = k32.OpenProcess(0x1000, False, pid)  # only enough to ask for its name
        if not handle:
            return ""
        try:
            buf, size = ctypes.create_unicode_buffer(1024), ctypes.wintypes.DWORD(1024)
            path = buf.value if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
            return path if whole else path.rsplit("\\", 1)[-1]
        finally:
            k32.CloseHandle(handle)

    def foreground_info(self) -> dict[str, Any]:
        if not self.is_win:
            return {"hwnd": 0, "pid": 0, "title": ""}
        try:
            u32 = ctypes.windll.user32
            hwnd = u32.GetForegroundWindow()
            if not hwnd:
                return {"hwnd": 0, "pid": 0, "title": ""}
            pid = ctypes.wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            length = u32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(min(length + 1, 256))
            if length > 0:
                u32.GetWindowTextW(hwnd, buf, len(buf))
            return {"hwnd": int(hwnd), "pid": int(pid.value), "title": buf.value, "exe": self._program(int(pid.value))}
        except Exception:
            return {"hwnd": 0, "pid": 0, "title": ""}

    def set_clipboard(self, text: str) -> bool:
        """Write Unicode text directly to the Windows clipboard via Win32 API."""
        if not self.is_win:
            return False
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.OpenClipboard.argtypes = [ctypes.wintypes.HWND]
        u32.SetClipboardData.argtypes = [ctypes.wintypes.UINT, ctypes.wintypes.HANDLE]
        u32.SetClipboardData.restype = ctypes.wintypes.HANDLE
        k32.GlobalAlloc.argtypes = [ctypes.wintypes.UINT, ctypes.c_size_t]
        k32.GlobalAlloc.restype = ctypes.wintypes.HGLOBAL
        k32.GlobalLock.argtypes = [ctypes.wintypes.HGLOBAL]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [ctypes.wintypes.HGLOBAL]
        k32.GlobalFree.argtypes = [ctypes.wintypes.HGLOBAL]

        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        encoded = (text + "\0").encode("utf-16-le")

        for _ in range(8):
            if u32.OpenClipboard(None):
                try:
                    u32.EmptyClipboard()
                    hmem = k32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
                    if not hmem:
                        return False
                    ptr = k32.GlobalLock(hmem)
                    if not ptr:
                        k32.GlobalFree(hmem)
                        return False
                    try:
                        ctypes.memmove(ptr, encoded, len(encoded))
                    finally:
                        k32.GlobalUnlock(hmem)
                    if not u32.SetClipboardData(CF_UNICODETEXT, hmem):
                        k32.GlobalFree(hmem)
                        return False
                    return True
                finally:
                    u32.CloseClipboard()
            time.sleep(0.02)
        return False

    def _find_or_compile_helper(self) -> Path | None:
        if not self.is_win:
            return None
        if self._exe and self._exe.is_file():
            return self._exe

        # 1. Locate source .cs file
        cs_candidates = [
            self.script_dir / "pinespeak-live-input.cs",
            self.script_dir.parent / "integrations" / "pinespeak-live-input.cs",
            _localappdata_dir() / "PineBoxDesktop" / "runner" / "desktop" / "pinespeak-live-input.cs",
        ]
        source = next((p for p in cs_candidates if p.is_file()), None)

        if source is not None:
            tag = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
            # Check PineBox's already-compiled cache first, then PineLink's own cache
            for cache_dir in (
                _appdata_dir() / "pinebox-desktop" / "pinespeak-native",
                pinelink_data_dir() / "native",
            ):
                exe = cache_dir / f"live-input-{tag}.exe"
                if exe.is_file():
                    self._exe = exe
                    return exe

            # Compile using built-in Windows .NET Framework csc.exe
            windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
            fw = next(
                (
                    windir / "Microsoft.NET" / name / "v4.0.30319"
                    for name in ("Framework64", "Framework")
                    if (windir / "Microsoft.NET" / name / "v4.0.30319" / "csc.exe").is_file()
                ),
                None,
            )
            if fw:
                out_dir = pinelink_data_dir() / "native"
                out_dir.mkdir(parents=True, exist_ok=True)
                local_cs = out_dir / f"live-input-{tag}.cs"
                exe = out_dir / f"live-input-{tag}.exe"
                local_cs.write_bytes(source.read_bytes())
                refs = [
                    "System.Windows.Forms.dll",
                    "System.Web.Extensions.dll",
                    str(Path("WPF") / "UIAutomationClient.dll"),
                    str(Path("WPF") / "UIAutomationTypes.dll"),
                    str(Path("WPF") / "WindowsBase.dll"),
                ]
                cmd = [
                    str(fw / "csc.exe"),
                    "/nologo",
                    "/target:exe",
                    f"/out:{exe}",
                    *[f"/reference:{fw / r}" for r in refs],
                    str(local_cs),
                ]
                res = subprocess.run(
                    cmd, capture_output=True, timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if res.returncode == 0 and exe.is_file():
                    self._exe = exe
                    return exe

        # Fallback: pick newest existing live-input-*.exe from PineBox cache
        pb_native = _appdata_dir() / "pinebox-desktop" / "pinespeak-native"
        if pb_native.is_dir():
            exes = sorted(pb_native.glob("live-input-*.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
            if exes:
                self._exe = exes[0]
                return self._exe
        return None

    def _kill_daemon(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def _helper_request(self, body: dict[str, Any], timeout: float = 5.0) -> dict[str, Any]:
        with self._lock:
            exe = self._find_or_compile_helper()
            if not exe:
                return {"ok": False, "code": "helper_unavailable"}
            payload = (json.dumps(body) + "\n").encode("utf-8")
            # Try persistent --daemon first
            for attempt in range(2):
                if attempt == 0:
                    try:
                        if self._proc is None or self._proc.poll() is not None:
                            self._proc = subprocess.Popen(
                                [str(exe), "--daemon"],
                                stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            )
                        assert self._proc.stdin and self._proc.stdout
                        self._proc.stdin.write(payload)
                        self._proc.stdin.flush()
                        line = self._proc.stdout.readline()
                        if line:
                            return json.loads(line.decode("utf-8", errors="replace").strip())
                    except Exception:
                        self._kill_daemon()
                else:
                    # One-shot fallback
                    try:
                        res = subprocess.run(
                            [str(exe)],
                            input=payload,
                            capture_output=True,
                            timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        if res.returncode == 0 and res.stdout.strip():
                            return json.loads(res.stdout.decode("utf-8", errors="replace").strip())
                    except Exception:
                        pass
            return {"ok": False, "code": "helper_failed"}

    def pictures_in(self, window: int) -> list[dict[str, Any]]:
        """Asked in a process of its own, so that no words wait for it."""
        exe = self._find_or_compile_helper()
        if not exe:
            return []
        done = subprocess.run([str(exe)], input=(json.dumps({"op": "pictures", "window": window}) + "\n").encode(), capture_output=True, timeout=12,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        got = json.loads(done.stdout.decode("utf-8", errors="replace") or "{}")
        return got.get("pictures") or [] if got.get("ok") else []

    def probe_paste_target(self) -> dict[str, Any]:
        return self._helper_request({"op": "probe_paste"}, timeout=4.0)

    def insert_text(self, text: str) -> dict[str, Any]:
        """Probe active foreground window and paste text directly into it."""
        probe = self.probe_paste_target()
        if not (probe.get("ok") and probe.get("editable") and probe.get("target")):
            return {"ok": False, "code": probe.get("code", "no_text_field")}
        return self._helper_request({"op": "paste", "target": probe["target"], "text": text}, timeout=8.0)

    def close(self) -> None:
        with self._lock:
            self._kill_daemon()

    def pc_wifi_info(self) -> dict[str, Any]:
        """Read non-secret Windows Wi-Fi interface & saved profile names."""
        if not self.is_win:
            return {"supported": False, "connected_ssid": None, "band": None, "profiles": []}
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        connected_ssid = None
        connected_profile = None
        band = None
        channel = None
        auth = None
        try:
            r = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True, text=True, timeout=12.0, creationflags=flags,
            )
            if r.returncode == 0:
                in_connected = False
                for raw_line in r.stdout.splitlines():
                    line = raw_line.strip()
                    if ":" not in line:
                        continue
                    k, v = [p.strip() for p in line.split(":", 1)]
                    kl = k.lower()
                    if kl == "state":
                        in_connected = (v.lower() == "connected")
                    elif in_connected:
                        if kl == "ssid" and v:
                            connected_ssid = v
                        elif kl == "profile" and v:
                            connected_profile = v
                        elif kl == "band" and v:
                            band = v
                        elif kl == "channel" and v:
                            channel = v
                        elif kl == "authentication" and v:
                            auth = v
        except Exception as exc:
            log.debug("netsh interfaces error: %s", exc)

        profiles: list[str] = []
        try:
            r2 = subprocess.run(
                ["netsh", "wlan", "show", "profiles"],
                capture_output=True, text=True, timeout=12.0, creationflags=flags,
            )
            if r2.returncode == 0:
                for raw_line in r2.stdout.splitlines():
                    m = re.search(r":\s*(.+?)\s*$", raw_line)
                    if m and "profile" in raw_line.lower():
                        name = m.group(1).strip()
                        if name and name != "<None>" and name not in profiles:
                            profiles.append(name)
        except Exception as exc:
            log.debug("netsh profiles error: %s", exc)

        if connected_profile and connected_profile not in profiles:
            profiles.insert(0, connected_profile)
        return {
            "supported": True,
            "connected_ssid": connected_ssid,
            "connected_profile": connected_profile or connected_ssid,
            "band": band,
            "channel": channel,
            "authentication": auth,
            "profiles": profiles,
        }

    def _read_windows_wifi_key(self, profile_name: str, allowed_profiles: list[str]) -> str | None:
        """Read a single saved Windows Wi-Fi key in memory only (never logged or returned)."""
        if not self.is_win or not profile_name or profile_name not in allowed_profiles:
            return None
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            r = subprocess.run(
                ["netsh", "wlan", "show", "profile", f"name={profile_name}", "key=clear"],
                capture_output=True, text=True, timeout=12.0, creationflags=flags,
            )
            if r.returncode != 0:
                return None
            is_open = False
            for raw_line in r.stdout.splitlines():
                line = raw_line.strip()
                if ":" not in line:
                    continue
                k, v = [p.strip() for p in line.split(":", 1)]
                kl = k.lower()
                if kl == "authentication" and "open" in v.lower():
                    is_open = True
                elif kl == "key content":
                    return v
            return "" if is_open else None
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Spark HTTP Client (Keep-Alive Thread-Safe)
# ---------------------------------------------------------------------------

class SparkClient:
    """Thread-safe keep-alive HTTP client for Spark Agent / PineSpeak API."""

    def __init__(self, base_url: str, api_key: str, prefix: str = "/api/pinespeak"):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.prefix = prefix.rstrip("/")
        self._tls = threading.local()
        self._spare: collections.deque[Any] = collections.deque()  # open connections for fetch, the last used first

    SPARE_SECONDS = 4.0  # Spark closes them after 5

    def use(self, base_url: str, api_key: str, prefix: str) -> None:
        self.base_url, self.api_key, self.prefix = base_url.rstrip("/"), api_key, prefix.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def _conn(self, timeout: float) -> tuple[http.client.HTTPConnection, str]:
        parsed = urllib.parse.urlsplit(self.base_url)
        scheme = parsed.scheme or "http"
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if scheme == "https" else 80)
        key = (scheme, host, port)
        cached = getattr(self._tls, "conn", None)
        if cached and getattr(self._tls, "key", None) == key:
            cached.timeout = timeout
            return cached, parsed.path.rstrip("/")
        if cached:
            try:
                cached.close()
            except Exception:
                pass
        if scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(host, port, timeout=timeout)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        self._tls.conn = conn
        self._tls.key = key
        return conn, parsed.path.rstrip("/")

    def _reset_conn(self) -> None:
        cached = getattr(self._tls, "conn", None)
        self._tls.conn = None
        if cached:
            try:
                cached.close()
            except Exception:
                pass

    def fetch(self, method: str, route: str, body: bytes | None = None, raw_path: bool = False,
              timeout: float = 30) -> tuple[int, bytes, str]:
        """One plain request, with the answer passed on as it came."""
        if method == "GET":  # asking again does no harm, so an open connection is used, which is several times faster
            parsed = urllib.parse.urlsplit(self.base_url)
            kind = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
            place = (parsed.scheme, parsed.hostname, parsed.port)
            while True:
                conn = None
                while self._spare and conn is None:
                    try:
                        where, since, ready = self._spare.pop()
                    except IndexError:
                        break
                    if where == place and time.monotonic() - since < self.SPARE_SECONDS:
                        conn = ready
                    else:
                        ready.close()
                used, conn = conn is not None, conn or kind(parsed.hostname or "127.0.0.1", parsed.port, timeout=timeout)
                try:
                    if used:
                        conn.sock.settimeout(timeout)
                    conn.request("GET", parsed.path.rstrip("/") + (route if raw_path else self.prefix + route), headers={"Authorization": f"Bearer {self.api_key}"})
                    resp = conn.getresponse()
                    raw = resp.read()
                except (http.client.HTTPException, OSError, AttributeError) as exc:
                    conn.close()
                    if used and not isinstance(exc, TimeoutError):
                        continue  # Spark had closed it
                    return 503, b'{"detail":"Spark is not answering"}', "application/json"
                if resp.will_close or len(self._spare) >= 8:
                    conn.close()
                else:
                    self._spare.append((place, time.monotonic(), conn))
                return resp.status, raw, resp.getheader("Content-Type") or "application/json"
        req = urllib.request.Request(self.base_url + (route if raw_path else self.prefix + route), data=body, method=method,
                                     headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as resp:
                return resp.status, resp.read(), resp.headers.get("Content-Type") or "application/json"
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers.get("Content-Type") or "application/json"
        except OSError:
            return 503, b'{"detail":"Spark is not answering"}', "application/json"

    def request(
        self,
        method: str,
        route: str,
        body: dict[str, Any] | None = None,
        timeout: float = 8.0,
        raw_path: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        if not self.configured:
            return 503, {"detail": "Spark connection is not configured."}
        full_route = route if raw_path else (self.prefix + route)
        headers = {"Accept": "application/json", "Connection": "keep-alive"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        last_err = None
        for attempt in range(2):
            try:
                conn, base_path = self._conn(timeout)
                conn.request(method, base_path + full_route, body=payload, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                status = resp.status
                try:
                    data = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    data = {"raw": raw.decode("utf-8", errors="replace")[:500]}
                if not isinstance(data, dict):
                    data = {"data": data}
                return status, data
            except (http.client.HTTPException, OSError, socket.timeout) as exc:
                last_err = exc
                self._reset_conn()
                if attempt == 0:
                    continue
        return 503, {"detail": f"Spark unreachable: {last_err}"}

    @property
    def is_direct_pinespeak(self) -> bool:
        return self.prefix.endswith("/v1/pinespeak")

    def status_route(self) -> str:
        return "/devices" if self.is_direct_pinespeak else "/status"

    def get(self, route: str, timeout: float = 8.0) -> tuple[int, dict[str, Any]]:
        return self.request("GET", route, None, timeout=timeout)

    def get_bytes(self, route: str, timeout: float = 15.0) -> tuple[int, bytes, str]:
        if not self.configured:
            return 503, b"", "application/octet-stream"
        full_route = self.prefix + route
        headers = {"Accept": "*/*", "Connection": "keep-alive"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        for attempt in range(2):
            try:
                conn, base_path = self._conn(timeout)
                conn.request("GET", base_path + full_route, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                ctype = resp.getheader("Content-Type") or "application/octet-stream"
                return resp.status, raw, ctype
            except (http.client.HTTPException, OSError, socket.timeout):
                self._reset_conn()
                if attempt == 0:
                    continue
        return 503, b"", "application/octet-stream"

    def stream(self, method: str, route: str, body: Any = None, headers: dict[str, str] | None = None, timeout: float = 60.0):
        """A request of any size on a connection of its own. Close the answer's `connection` when done."""
        parsed = urllib.parse.urlsplit(self.base_url)
        kind = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        conn = kind(parsed.hostname or "127.0.0.1", parsed.port, timeout=timeout, blocksize=1 << 20)
        try:
            conn.request(method, parsed.path.rstrip("/") + self.prefix + route, body=body,
                         headers={**(headers or {}), "Authorization": f"Bearer {self.api_key}"})
            resp = conn.getresponse()
        except BaseException:
            conn.close()
            raise
        resp.connection = conn
        return resp

    def download(self, route: str, path: Path) -> int:
        """Save an answer of any size to a file. Returns the HTTP status."""
        try:
            resp = self.stream("GET", route)
        except (http.client.HTTPException, OSError):
            return 503
        try:
            if resp.status == 200:
                with path.open("wb") as file:
                    shutil.copyfileobj(resp, file, 1 << 20)
            return resp.status
        except http.client.HTTPException:
            return 503
        finally:
            resp.connection.close()

    def post(self, route: str, body: dict[str, Any] | None = None, timeout: float = 8.0) -> tuple[int, dict[str, Any]]:
        return self.request("POST", route, body if body is not None else {}, timeout=timeout)


# ---------------------------------------------------------------------------
# Dialogue Text Formatter (Competent Prose on Insert / Dictation)
# ---------------------------------------------------------------------------

def format_dialogue(text: str) -> str:
    """Turn raw ASR transcripts into clean, properly capitalized prose without abnormal line gaps."""
    if not isinstance(text, str):
        return ""
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", text)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = re.split(r"\n[ \t]*\n+", s)
    cleaned: list[str] = []
    for para in paragraphs:
        p = re.sub(r"[ \t]*\n[ \t]*", " ", para)
        p = re.sub(r"[ \t]+", " ", p).strip()
        if not p:
            continue
        p = re.sub(r"\s+([,?!;:])", r"\1", p)
        p = re.sub(r"\s+(\.(?!\.))", r"\1", p)
        p = re.sub(r"([?!])([A-Za-z])", r"\1 \2", p)
        p = re.sub(r",([A-Za-z])", r", \1", p)
        p = re.sub(r"([a-z])\.([A-Z])", r"\1. \2", p)
        if not re.match(r"^(?:https?://|www\.|/|\\|--)", p, re.IGNORECASE):
            p = re.sub(r"^([^A-Za-z0-9]*)([a-z])", lambda m: m.group(1) + m.group(2).upper(), p)
        p = re.sub(r"([.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), p)
        p = re.sub(r"\bi\b", "I", p)
        p = re.sub(r"\bi('(m|ve|ll|d))\b", lambda m: "I" + m.group(1), p)
        if len(p.split()) >= 4 and re.search(r"[A-Za-z0-9]$", p):
            p += "."
        cleaned.append(p)
    return "\n\n".join(cleaned)


# ---------------------------------------------------------------------------
# Local ASR Engine Manager (Multi-Provider + Warm Pre-Initialized ONNX)
# ---------------------------------------------------------------------------

class LocalAsrManager:
    """Runs local ONNX transcription in an isolated low-priority subprocess so
    ONNX CPU inference can NEVER starve or block PineLink's HTTP/proxy threads."""

    def __init__(self, script_dir: Path, config: dict[str, Any]):
        self.script_dir = script_dir
        self.config = config
        self.ready = False
        self.loading = False
        self.model: str | None = None
        self.provider: str | None = None
        self.execution_providers: list[str] = []
        self.discovered_models: list[dict[str, Any]] = []
        self.load_ms: float = 0.0
        self.ms_per_audio_sec: float = 400.0
        self.transcriptions_count: int = 0
        self.last_elapsed_ms: float = 0.0
        self.error: str | None = None
        self._proc: subprocess.Popen | None = None
        self._worker_script: Path | None = None
        self._infer_lock = threading.Lock()

    def _find_worker_script(self) -> Path | None:
        candidates = [
            self.script_dir / "pinespeak-local-asr.py",
            self.script_dir.parent / "integrations" / "pinespeak-local-asr.py",
            _localappdata_dir() / "PineBoxDesktop" / "runner" / "desktop" / "pinespeak-local-asr.py",
        ]
        return next((p for p in candidates if p.is_file()), None)

    def _import_local_asr_module(self):
        import importlib.util

        mod_path = self._find_worker_script()
        if mod_path is None:
            return None
        spec = importlib.util.spec_from_file_location("pinespeak_local_asr", str(mod_path))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _kill_proc(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def close(self) -> None:
        with self._infer_lock:
            self._kill_proc()
            self.ready = False

    def discover_all(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        mod = self._import_local_asr_module()
        if mod is not None:
            spec = mod.discover_local_model()
            if spec:
                found.append({
                    "provider": spec["provider"],
                    "model": spec["model"],
                    "engine": spec["engine"],
                    "dir": spec["dir"],
                })
        try:
            import faster_whisper  # noqa: F401
            found.append({"provider": "faster-whisper", "model": "faster-whisper/small.en", "engine": "ctranslate2"})
        except Exception:
            pass
        if self.config.get("local_asr_url"):
            found.append({"provider": "http", "model": self.config["local_asr_url"], "engine": "http-asr"})
        self.discovered_models = found
        return found

    def load_sync(self) -> bool:
        if not self.config.get("local_asr_enabled", True):
            self.error = "disabled_by_config"
            return False
        self.loading = True
        self.error = None
        try:
            self.discover_all()
            script = self._find_worker_script()
            if script is None:
                self.error = "local_asr_module_missing"
                return False
            self._worker_script = script
            py_exe = sys.executable
            if os.name == "nt" and py_exe.lower().endswith("pythonw.exe"):
                cand = Path(py_exe).with_name("python.exe")
                if cand.is_file():
                    py_exe = str(cand)
            flags = 0
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
            t0 = time.perf_counter()
            proc = subprocess.Popen(
                [py_exe, "-u", str(script), "--daemon"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=flags,
            )
            assert proc.stdout is not None
            first_line = proc.stdout.readline()
            if not first_line:
                self._kill_proc()
                self.error = "local_asr_worker_exited"
                return False
            info = json.loads(first_line.strip())
            if not info.get("ready"):
                try:
                    proc.kill()
                except Exception:
                    pass
                self.error = str(info.get("error") or "no_local_model_installed")
                return False
            with self._infer_lock:
                self._kill_proc()
                self._proc = proc
            self.load_ms = round(float(info.get("load_ms") or ((time.perf_counter() - t0) * 1000.0)), 1)
            self.model = str(info.get("model") or "handy/parakeet")
            self.provider = str(info.get("provider") or "handy")
            self.execution_providers = list(info.get("execution_providers") or ["CPUExecutionProvider"])
            bench = info.get("ms_per_audio_sec")
            if isinstance(bench, (int, float)) and bench > 0:
                self.ms_per_audio_sec = round(float(bench), 1)
            self.ready = True
            log.info(
                "PineLink local ASR subprocess ready: model=%s providers=%s speed=%.1fms/s load_ms=%.1f",
                self.model, self.execution_providers, self.ms_per_audio_sec, self.load_ms,
            )
            return True
        except Exception as exc:
            self.error = str(exc)[:240]
            log.warning("PineLink local ASR load failed: %s", self.error)
            return False
        finally:
            self.loading = False

    def transcribe_bytes(self, data: bytes) -> dict[str, Any]:
        if not self.ready:
            return {"ok": False, "error": self.error or "local_asr_not_ready"}
        with self._infer_lock:
            if self._proc is None or self._proc.poll() is not None:
                self.ready = False
                return {"ok": False, "error": "local_asr_subprocess_exited"}
            assert self._proc.stdin is not None and self._proc.stdout is not None
            try:
                req = {"op": "transcribe", "audio_b64": base64.b64encode(data).decode("ascii")}
                self._proc.stdin.write(json.dumps(req) + "\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline()
                if not line:
                    self._kill_proc()
                    self.ready = False
                    return {"ok": False, "error": "local_asr_eof"}
                res = json.loads(line.strip())
            except Exception as exc:
                self._kill_proc()
                self.ready = False
                return {"ok": False, "error": str(exc)[:200]}
        if res.get("ok"):
            if isinstance(res.get("text"), str):
                res["text"] = format_dialogue(res["text"])
            self.transcriptions_count += 1
            self.last_elapsed_ms = float(res.get("elapsed_ms") or 0.0)
            rate = res.get("ms_per_audio_sec")
            if isinstance(rate, (int, float)) and rate > 0:
                self.ms_per_audio_sec = round(self.ms_per_audio_sec * 0.5 + float(rate) * 0.5, 1)
        return res

    def snapshot(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "loading": self.loading,
            "model": self.model,
            "provider": self.provider,
            "execution_providers": self.execution_providers,
            "load_ms": self.load_ms,
            "ms_per_audio_sec": self.ms_per_audio_sec,
            "transcriptions_count": self.transcriptions_count,
            "last_elapsed_ms": self.last_elapsed_ms,
            "discovered_models": self.discovered_models,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# SSE Event Hub
# ---------------------------------------------------------------------------

class EventHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: list[queue.Queue] = []

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=128)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        item = {"event": event, "at": time.time(), "data": payload}
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(item)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(item)
                except Exception:
                    pass


# ---------------------------------------------------------------------------
class WindowsSpeakers:
    """Mute state of Windows playback devices, by device ID. Use from one thread."""

    def __init__(self) -> None:
        self._ole = ctypes.WinDLL("ole32")
        self._ole.CoInitializeEx(None, 0)
        self._ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self._enum = ctypes.c_void_p()
        self._check(self._ole.CoCreateInstance(
            self._guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 23,
            self._guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), ctypes.byref(self._enum)))

    def close(self) -> None:
        enum, self._enum = self._enum, ctypes.c_void_p()
        self._release(enum)

    @staticmethod
    def _guid(text: str):
        return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)

    @staticmethod
    def _check(result: int) -> None:
        if result < 0:
            raise OSError(f"Windows audio error 0x{result & 0xFFFFFFFF:08X}")

    def _call(self, obj: ctypes.c_void_p, slot: int, types: list, *args: Any) -> None:
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        self._check(ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[slot])(obj, *args))

    def _release(self, obj: ctypes.c_void_p) -> None:
        if obj:
            table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)

    def ids(self) -> list[str]:
        """Every output that is on, the one Windows uses first: headphones, the jack, a mixer, a monitor. Not the virtual
        cable: what goes in there is what others hear in place of your voice."""
        first, found = self.default_id(), self._active(0)
        if set(found) != getattr(self, "_known", None):
            self._cables = {d["id"].lower() for d in sound_devices("Render") if StandIn.VIRTUAL.search(d["maker"])}
            self._known = set(found)
        return [d for d in dict.fromkeys([first, *found]) if d.lower() not in self._cables]

    def _active(self, flow: int) -> list[str]:
        """The devices in use, 0 for playing and 1 for recording."""
        found, count, names = ctypes.c_void_p(), ctypes.c_uint(), []
        self._call(self._enum, 3, [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p], flow, 1, ctypes.byref(found))
        try:
            self._call(found, 3, [ctypes.c_void_p], ctypes.byref(count))
            for n in range(count.value):
                device, name = ctypes.c_void_p(), ctypes.c_void_p()
                self._call(found, 4, [ctypes.c_uint, ctypes.c_void_p], n, ctypes.byref(device))
                try:
                    self._call(device, 5, [ctypes.c_void_p], ctypes.byref(name))
                    names.append(ctypes.wstring_at(name.value))
                    self._ole.CoTaskMemFree(name)
                finally:
                    self._release(device)
        finally:
            self._release(found)
        return names

    def default_id(self) -> str:
        device, name = ctypes.c_void_p(), ctypes.c_void_p()
        self._call(self._enum, 4, [ctypes.c_int, ctypes.c_int, ctypes.c_void_p], 0, 0, ctypes.byref(device))
        try:
            self._call(device, 5, [ctypes.c_void_p], ctypes.byref(name))
            try:
                return ctypes.wstring_at(name.value)
            finally:
                self._ole.CoTaskMemFree(name)
        finally:
            self._release(device)

    def _volume(self, device_id: str, slot: int, types: list, *args: Any) -> None:
        device, volume = ctypes.c_void_p(), ctypes.c_void_p()
        self._call(self._enum, 5, [ctypes.c_wchar_p, ctypes.c_void_p], device_id, ctypes.byref(device))
        try:
            self._call(device, 3, [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p],
                       self._guid("5CDF2C82-841E-4546-9722-0CF74078229A"), 23, None, ctypes.byref(volume))
            self._call(volume, slot, types, *args)
        finally:
            self._release(volume)
            self._release(device)

    def muted(self, device_id: str) -> bool:
        value = ctypes.c_int()
        self._volume(device_id, 15, [ctypes.c_void_p], ctypes.byref(value))
        return bool(value.value)

    def set_muted(self, device_id: str, muted: bool) -> None:
        self._volume(device_id, 14, [ctypes.c_int, ctypes.c_void_p], int(muted), None)


class WindowsMicrophones(WindowsSpeakers):
    """The same for every microphone of this PC, so that no program hears it: Discord, a call, a recorder."""

    def ids(self) -> list[str]:
        return self._active(1)

    def _query(self, obj: ctypes.c_void_p, kind: str) -> ctypes.c_void_p:
        other = ctypes.c_void_p()
        self._call(obj, 0, [ctypes.c_void_p, ctypes.c_void_p], self._guid(kind), ctypes.byref(other))
        return other

    def listeners(self, device_id: str) -> set[int]:
        """The processes that are listening to this microphone right now."""
        found: set[int] = set()
        held: list[ctypes.c_void_p] = []

        def out(call: Any) -> ctypes.c_void_p:
            value = ctypes.c_void_p()
            call(ctypes.byref(value))
            held.append(value)
            return value
        try:
            device = out(lambda v: self._call(self._enum, 5, [ctypes.c_wchar_p, ctypes.c_void_p], device_id, v))
            manager = out(lambda v: self._call(device, 3, [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p],
                                               self._guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), 23, None, v))
            sessions = out(lambda v: self._call(manager, 5, [ctypes.c_void_p], v))
            count = ctypes.c_int()
            self._call(sessions, 3, [ctypes.c_void_p], ctypes.byref(count))
            for n in range(count.value):
                session = out(lambda v: self._call(sessions, 4, [ctypes.c_int, ctypes.c_void_p], n, v))
                state, pid = ctypes.c_int(), ctypes.c_ulong()
                self._call(session, 3, [ctypes.c_void_p], ctypes.byref(state))
                if state.value == 1:  # active
                    more = self._query(session, "bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")
                    held.append(more)
                    self._call(more, 14, [ctypes.c_void_p], ctypes.byref(pid))
                    found.add(pid.value)
        finally:
            for obj in reversed(held):
                self._release(obj)
        return found

    def _policy(self) -> ctypes.c_void_p:
        """What Windows' own Sound settings use."""
        policy = ctypes.c_void_p()
        self._check(self._ole.CoCreateInstance(self._guid("870af99c-171d-4f9e-af0d-e63df40c2bc9"), None, 23,
                                               self._guid("f8679f50-850a-41cf-9c72-430f290290c8"), ctypes.byref(policy)))
        return policy

    def match_format(self, like: str, device_id: str) -> bool:
        """Gives a device the format of another one. Says whether that changed anything."""
        policy, held = self._policy(), []

        def form(device: str) -> bytes:
            at = ctypes.c_void_p()
            self._call(policy, 4, [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p], device, 0, ctypes.byref(at))
            held.append(at)
            return ctypes.string_at(at.value, 18 + struct.unpack_from("<H", ctypes.string_at(at.value, 18), 16)[0])
        try:
            want = form(like)
            if form(device_id)[:16] == want[:16]:
                return False
            _, channels, rate = struct.unpack_from("<HHI", want)
            mixed = struct.pack("<HHIIHHHHI", 0xFFFE, channels, rate, rate * channels * 4, channels * 4, 32, 22, 32, 4 if channels == 1 else 3)
            mixed += uuid.UUID("00000003-0000-0010-8000-00aa00389b71").bytes_le
            self._call(policy, 6, [ctypes.c_wchar_p, ctypes.c_char_p, ctypes.c_char_p], device_id, want, mixed)
            return True
        finally:
            for at in held:
                self._ole.CoTaskMemFree(at)
            self._release(policy)

    def default_of(self, flow: int, role: int) -> str | None:
        """The device programs get that do not ask for a certain one. flow: 0 playing, 1 recording."""
        device, name = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            self._call(self._enum, 4, [ctypes.c_int, ctypes.c_int, ctypes.c_void_p], flow, role, ctypes.byref(device))
            self._call(device, 5, [ctypes.c_void_p], ctypes.byref(name))
            return ctypes.wstring_at(name.value)
        except OSError:
            return None
        finally:
            if name:
                self._ole.CoTaskMemFree(name)
            self._release(device)

    def set_default(self, device_id: str, role: int) -> None:
        policy = self._policy()
        try:
            self._call(policy, 13, [ctypes.c_wchar_p, ctypes.c_int], device_id, role)
        finally:
            self._release(policy)

    def switch_on(self, device_ids: list[str]) -> None:
        """Enable sound devices, as in Windows' Sound settings. Which ones are the defaults stays as it was."""
        policy, default = self._policy(), self.default_of
        try:
            places = [(flow, role) for flow in (0, 1) for role in (0, 1, 2)]
            before = {p: default(*p) for p in places}
            for device_id in device_ids:
                self._call(policy, 14, [ctypes.c_wchar_p, ctypes.c_int], device_id, 1)
            time.sleep(0.8)
            for (flow, role), was in before.items():
                if was and default(flow, role) != was:
                    self._call(policy, 13, [ctypes.c_wchar_p, ctypes.c_int], was, role)
        finally:
            self._release(policy)


def natural_sound() -> None:
    """Makes a virtual microphone pass on what it gets. Windows can boost it by 30 dB, which turns every sound into
    noise. And Steam's hands its sound on without converting it: when its two sides have different formats, everything
    comes out slow and deep."""
    mics = WindowsMicrophones()
    try:
        for d in sound_devices("Capture"):
            if d["on"] and StandIn.VIRTUAL.search(d["maker"]):
                now = ctypes.c_float()
                mics._volume(d["id"], 8, [ctypes.c_void_p], ctypes.byref(now))
                if now.value > 0.1:
                    mics._volume(d["id"], 6, [ctypes.c_float, ctypes.c_void_p], 0.0, None)
                    log.info("The virtual microphone was boosted by %.0f dB; it is at 0 dB now", now.value)
                speaker = next((r for r in sound_devices("Render") if r["on"] and r["maker"] == d["maker"]), None)
                if speaker and "steam" in d["maker"].lower() and mics.match_format(speaker["id"], d["id"]):
                    log.info("The virtual microphone has the format of its speaker side now")
    except OSError as exc:
        log.warning("The level of the virtual microphone could not be set: %s", exc)
    finally:
        mics.close()


def sound_devices(kind: str) -> list[dict[str, Any]]:
    """Every sound device Windows knows of, also those that are switched off. kind: Capture or Render."""
    import winreg
    base, found = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\\" + kind, []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
        for n in range(winreg.QueryInfoKey(root)[0]):
            guid = winreg.EnumKey(root, n)
            try:
                with winreg.OpenKey(root, guid) as key, winreg.OpenKey(key, "Properties") as about:
                    state = int(winreg.QueryValueEx(key, "DeviceState")[0])
                    name = str(winreg.QueryValueEx(about, "{a45c254e-df1c-4efd-8020-67d146a850e0},2")[0])
                    maker = str(winreg.QueryValueEx(about, "{b3f8fa53-0004-438e-9003-51a46e139bfc},6")[0])
            except OSError:
                continue
            found.append({"id": ("{0.0.1.00000000}." if kind == "Capture" else "{0.0.0.00000000}.") + guid, "name": f"{name} ({maker})", "maker": maker,
                          "on": state & 15 == 1 and not state & 0x10000000, "there": state & 15 in (1, 2)})
    return found


def program_of(pid: int) -> str:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        size, name = ctypes.c_ulong(1024), ctypes.create_unicode_buffer(1024)
        kernel.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.c_void_p]
        return Path(name.value).stem if kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)) else ""
    finally:
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle(handle)


class StandIn:
    """What others hear in place of your voice while the pendant or Nabu records.

    PineSpeak's window program passes your microphone on to a virtual one, which Discord listens to, and swaps
    the sound during a recording. This keeps the choices, says when something is recorded, and hands out songs."""

    MADE = ("radio", "wah", "brr", "robot", "melody", "chorus", "tinkle", "chord", "lofi", "hiphop", "dubstep", "violin")
    STYLES = ("off", "random", *MADE, "songs", "file", "silence")
    REST = 6.5  # after a recording its sound still fades; only then is the next one drawn
    # What can be adjusted about a sound, and how it is until somebody does. 1 is the speed it was made for.
    TUNES = {"melody": {"speed": 1.0}, "chorus": {"speed": 1.0}, "tinkle": {"speed": 1.0},
             "lofi": {"speed": 1.0, "drums": 1.0}, "hiphop": {"speed": 1.0, "drums": 1.0}, "dubstep": {"speed": 1.0, "drums": 1.0},
             "violin": {"speed": 1.0, "drums": 0.35, "vibrato": 0.5, "tone": 0.45, "room": 0.55}}
    SONGS = r"\\10.89.1.125\QuickSwap\PineBoxRecordings\Live Events"
    VIRTUAL = re.compile(r"steam streaming microphone|vb-audio|voicemeeter", re.I)
    KINDS = {".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac"}

    def __init__(self, saved: Any, launch: Any = None) -> None:
        self.settings = self.clean(saved if isinstance(saved, dict) else {}, {"style": "off", "volume": 0.5, "level": 1.0, "follow": True, "everywhere": True, "talkback": False, "tinkle": False, "mic": "", "folder": self.SONGS, "file": "", "tune": self.TUNES})
        self.real = ""  # the microphone Windows had as its default before the virtual one took that place
        self.launch = launch
        self._change = threading.Condition()
        self._holds: dict[str, float] = {}
        self._turn, self._preview, self._trying = 1, 0, 0.0
        self.status: dict[str, Any] = {}
        self.seen_at = self._launched = 0.0
        self._songs: tuple[str, float, list[str]] = ("", 0.0, [])
        self.anxiety: Any = None  # the sound for this computer alone, while a silence runs out: the same page plays it
        self._cue: dict[str, Any] = {"n": 0, "do": "stop"}
        self._last = self._playing = ""
        self._drawn: tuple[str, str] | None = None  # with Random: the sound for the next recording, and its file
        self._bag: list[tuple[str, str]] = []  # those that have not had their turn yet
        self._heard, self._draw_at, self._folder_there = False, 0.0, False
        self.opened: Any = None  # called when the virtual microphone comes into use
        self.show: Any = None  # called with what others hear now, and with "" when it ends

    @classmethod
    def clean(cls, asked: dict[str, Any], old: dict[str, Any]) -> dict[str, Any]:
        new = dict(old)
        if asked.get("style") in cls.STYLES:
            new["style"] = asked["style"]
        for key in ("volume", "level"):  # level: 1 is as loud as the voice it replaces. volume is what came before it, for an older window
            if isinstance(asked.get(key), (int, float)) and not isinstance(asked[key], bool) and asked[key] == asked[key]:
                new[key] = round(min(1.0, max(0.0, float(asked[key]))), 3)
        for key in ("follow", "everywhere", "talkback", "tinkle"):
            if isinstance(asked.get(key), bool):
                new[key] = asked[key]
        for key in ("mic", "folder", "file"):
            if isinstance(asked.get(key), str):
                new[key] = asked[key].strip().strip('"')[:500]
        new["folder"] = new["folder"] or cls.SONGS
        tune = asked.get("tune") if isinstance(asked.get("tune"), dict) else {}
        new["tune"] = {style: dict(values) for style, values in old["tune"].items()}
        for style, usual in cls.TUNES.items():
            if style in tune and tune[style] is None:  # as it was made
                new["tune"][style] = dict(usual)
            for key, value in (tune[style].items() if isinstance(tune.get(style), dict) else ()):
                if key in usual and isinstance(value, (int, float)) and not isinstance(value, bool) and value == value:
                    low, high = (0.5, 1.6) if key == "speed" else (0.0, 1.0)
                    new["tune"][style][key] = round(min(high, max(low, float(value))), 3)
        return new

    def change(self, asked: dict[str, Any]) -> None:
        with self._change:
            self.settings = self.clean(asked, self.settings)
            self._turn += 1
            if asked.get("style") == "random":
                self._drawn = None
            if asked.get("preview") is True:
                self._preview = self._turn
            if isinstance(asked.get("trying"), bool):  # the settings of a sound are open, and it plays until they close
                self._trying = time.monotonic() + 8 if asked["trying"] else 0.0
            self._change.notify_all()
        self.keep_running(asked.get("preview") is True or asked.get("trying") is True)

    # ---- Random: another sound for every recording. Each has its turn, in an order by chance, before one comes again.
    def _sounds(self) -> list[tuple[str, str]]:
        clips = [str(self.anxiety.path(s["id"]) or "") for s in self.anxiety.sounds] if self.anxiety else []
        files = [f for f in dict.fromkeys([*clips, self.settings["file"]]) if Path(f).suffix.lower() in self.KINDS]
        return [*((style, "") for style in self.MADE), *([("songs", "")] if self._folder_there else []), *(("file", f) for f in files)]

    def _look_for_songs(self) -> None:
        self._folder_there = os.path.isdir(self.settings["folder"])  # on the network this can take seconds

    def _draw(self) -> None:
        threading.Thread(target=self._look_for_songs, daemon=True).start()
        there, last = self._sounds(), self._drawn
        self._bag = [s for s in self._bag if s in there]
        if not self._bag:
            self._bag = random.sample(there, len(there))
            if self._bag[-1] == last:
                self._bag.reverse()
        self._drawn, self._draw_at = self._bag.pop(), 0.0

    def _another(self, was: tuple[str, str]) -> None:
        """The one that was drawn cannot be played right now."""
        with self._change:
            if self.settings["style"] == "random" and self._drawn == was:
                self._draw()
                self._turn += 1
                self._change.notify_all()

    def _turns(self, on: bool) -> None:
        if self.settings["style"] != "random":
            self._heard, self._draw_at = False, 0.0
        elif on:
            self._heard, self._draw_at = True, 0.0
        elif self._heard:
            self._heard, self._draw_at = False, time.monotonic() + self.REST
        elif self._draw_at and time.monotonic() >= self._draw_at:
            self._draw()
            self._turn += 1

    @property
    def sounding(self) -> dict[str, Any]:
        """The settings with the sound that really plays: with Random, the one that was drawn."""
        with self._change:
            if self.settings["style"] != "random":
                return self.settings
            if self._drawn is None:
                self._draw()
            style, file = self._drawn
            return {**self.settings, "style": style, "file": file or self.settings["file"]}

    # The same calls as CaptureMute, which passes every recording on.
    def hold(self, source: str, seconds: float) -> None:
        with self._change:
            fresh = not self.recording
            self._holds[source] = time.monotonic() + seconds
            if fresh:
                self._change.notify_all()

    def release(self, source: str) -> None:
        with self._change:
            if self._holds.pop(source, None) is not None:
                self._change.notify_all()

    @property
    def recording(self) -> bool:
        now = time.monotonic()
        return any(until > now for until in list(self._holds.values()))

    def wait(self, known: str, seconds: float = 20.0) -> dict[str, Any]:
        """Answers when something changed. `known` is what the last answer said."""
        until = time.monotonic() + seconds
        turn, _, was = known.partition("-")
        with self._change:
            while True:
                on = self.recording
                self._turns(on)
                if known != f"{self._turn}-{int(on)}-{self._cue['n']}" or time.monotonic() >= until:
                    break
                ends = max(self._holds.values(), default=0) if on else self._draw_at or until
                self._change.wait(max(0.01, min(until, ends) - time.monotonic()))
            preview = self._preview == self._turn and turn != str(self._turn)
            return {"known": f"{self._turn}-{int(on)}-{self._cue['n']}", "anxiety": self.anxiety.chosen() if self.anxiety else None, "cue": dict(self._cue), "recording": on, "settings": {**(now := self.sounding), "mic": now["mic"] or self.real, "file": self._version(now["file"])}, "preview": preview, "trying": self._trying > time.monotonic()}

    def cue(self, do: str, volume: float = 1.0, music: float | None = None, back: float | None = None, fade: float | None = None) -> None:
        with self._change:
            self._cue = {"n": self._cue["n"] + 1, "do": do, "volume": round(volume, 3), **({} if music is None else {"music": round(music, 3)}), **({} if back is None else {"back": back}), **({} if fade is None else {"fade": fade})}
            self._change.notify_all()

    def told(self, status: dict[str, Any]) -> None:
        opened = status.get("live") is True and self.status.get("live") is not True
        first, self.status, self.seen_at = not self.seen_at, status, time.monotonic()
        if opened and self.opened:
            threading.Thread(target=self.opened, daemon=True).start()
        if self._drawn == ("radio", "") and not self.recording and "radio is not answering" in str(status.get("trouble")):
            self._another(("radio", ""))
        name = status.get("playing")
        name = re.sub(r"\.(?:mp3|wav|ogg|opus|m4a|flac)$", "", name, flags=re.I)[:300] if isinstance(name, str) else ""
        if name != self._playing or first:
            self._playing = name
            if self.show:
                self.show(name)

    @property
    def talks_back(self) -> bool:
        return self.settings["talkback"] and self.settings["style"] not in ("off", "silence") and self.status.get("live") is True

    @property
    def running(self) -> bool:
        return bool(self.seen_at) and time.monotonic() - self.seen_at < 6

    @property
    def live(self) -> bool:
        return self.running and self.settings["style"] != "off" and self.status.get("live") is True

    def keep_running(self, now: bool = False) -> None:
        if self.launch and (self.settings["style"] != "off" or now or self.anxiety and self.anxiety.chosen()) and not self.running and (now or time.monotonic() - self._launched > 30):
            self._launched = time.monotonic()
            self.launch()

    @staticmethod
    def _version(file: str) -> str:
        """The page fetches a sound again when this changes, as it does when another part of it was cut out."""
        try:
            return f"{file}|{Path(file).stat().st_mtime_ns}" if file else ""
        except OSError:
            return file

    def named(self, path: Path) -> str:
        """The name of a sound that was cut out of a link."""
        return next((s["name"] for s in self.anxiety.sounds if self.anxiety.path(s["id"]) == path), "") if self.anxiety else ""

    def song(self) -> dict[str, str] | None:
        now, drawn = self.sounding, self._drawn
        found = self._song(now)
        if found is None and drawn:
            self._another(drawn)
        return found

    def _song(self, now: dict[str, Any]) -> dict[str, str] | None:
        """A song by chance, not the same twice in a row. Finished mixes, not single inputs."""
        if now["style"] == "file":
            path = Path(now["file"])
            return {"path": str(path), "name": self.named(path) or path.name} if path.suffix.lower() in self.KINDS and path.is_file() else None
        folder, at, songs = self._songs
        if folder != self.settings["folder"] or time.monotonic() - at > 1800 or not songs:
            folder, songs = self.settings["folder"], []
            for where, _, names in os.walk(folder):
                songs += [os.path.join(where, n) for n in names if os.path.splitext(n)[1].lower() in self.KINDS]
                if len(songs) > 5000:
                    break
            # Not the single tracks and inputs a mix was made of, nor a second copy of it.
            songs = [s for s in songs if not re.search(r"_input\.\w+$|\\\d+-Track |\\retro-(?:capture|broadcast)-", s, re.I)] or songs
            self._songs = (folder, time.monotonic(), songs)
        for path in random.sample(songs, min(8, len(songs))):
            try:
                if 200_000 < os.path.getsize(path) < 80_000_000 and (path != self._last or len(songs) == 1):
                    self._last = path
                    return {"path": path, "name": os.path.basename(path)}
            except OSError:
                continue
        return None


def can_write(data: bytes) -> bool:
    """Does this font have the letters of a name? One with only signs, or without quotation marks, does not."""
    try:
        if data[:4] not in (b"\0\1\0\0", b"OTTO", b"true"):
            return False
        tables = {data[12 + i * 16:16 + i * 16]: struct.unpack_from(">II", data, 20 + i * 16) for i in range(struct.unpack_from(">H", data, 4)[0])}
        if b"OS/2" in tables and data[tables[b"OS/2"][0] + 32] == 5:  # its maker calls it a font of pictures
            return False
        cmap = tables[b"cmap"][0]
        for i in range(struct.unpack_from(">H", data, cmap + 2)[0]):
            system, kind, at = struct.unpack_from(">HHI", data, cmap + 4 + i * 8)
            at += cmap
            if (system, kind) != (3, 1) and system != 0 or struct.unpack_from(">H", data, at)[0] != 4:
                continue
            n = struct.unpack_from(">H", data, at + 6)[0] // 2
            ends, starts = struct.unpack_from(f">{n}H", data, at + 14), struct.unpack_from(f">{n}H", data, at + 16 + n * 2)
            return all(any(a <= ord(c) <= b for a, b in zip(starts, ends)) for c in 'AGPZaegnqz019":-')
    except (struct.error, KeyError, IndexError):
        pass
    return False


class OtherSounds(WindowsMicrophones):
    """What the other programs play, each by the name it has in Windows' volume mixer, so that one sound of ours can be
    heard while the rest of this computer stays quiet."""
    OWN = False  # PineSpeak itself is left out

    def _each(self, do: Any) -> None:
        for device_id in WindowsSpeakers.ids(self):
            held: list[ctypes.c_void_p] = []

            def out(call: Any) -> ctypes.c_void_p:
                value = ctypes.c_void_p()
                call(ctypes.byref(value))
                held.append(value)
                return value
            try:
                device = out(lambda v: self._call(self._enum, 5, [ctypes.c_wchar_p, ctypes.c_void_p], device_id, v))
                manager = out(lambda v: self._call(device, 3, [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p],
                                                   self._guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), 23, None, v))
                sessions = out(lambda v: self._call(manager, 5, [ctypes.c_void_p], v))
                count = ctypes.c_int()
                self._call(sessions, 3, [ctypes.c_void_p], ctypes.byref(count))
                for n in range(count.value):
                    session = out(lambda v: self._call(sessions, 4, [ctypes.c_int, ctypes.c_void_p], n, v))
                    state, name = ctypes.c_int(), ctypes.c_void_p()
                    self._call(session, 3, [ctypes.c_void_p], ctypes.byref(state))
                    if state.value == 2:  # over
                        continue
                    more = self._query(session, "bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")
                    held.append(more)
                    self._call(more, 12, [ctypes.c_void_p], ctypes.byref(name))
                    known = ctypes.wstring_at(name.value)
                    self._ole.CoTaskMemFree(name)
                    if ("\\pinespeak.exe%" in known.lower()) != self.OWN:
                        continue
                    volume = self._query(session, "87CE5498-68D6-44E5-9215-6DA47EF883D8")
                    held.append(volume)
                    do(known, state.value == 1, volume)
            except OSError as exc:  # a device or program that just went away
                log.debug("A program's sound could not be read: %s", exc)
            finally:
                for obj in reversed(held):
                    self._release(obj)

    def ids(self) -> list[str]:
        self._quiet: dict[str, bool] = {}

        def look(name: str, playing: bool, volume: ctypes.c_void_p) -> None:
            if playing:
                value = ctypes.c_int()
                self._call(volume, 6, [ctypes.c_void_p], ctypes.byref(value))
                self._quiet[name] = self._quiet.get(name, True) and bool(value.value)
        self._each(look)
        return list(self._quiet)

    def muted(self, name: str) -> bool:
        return self._quiet[name]

    def set_muted(self, name: str, muted: bool) -> None:
        found = []

        def turn(known: str, playing: bool, volume: ctypes.c_void_p) -> None:
            if known == name:
                self._call(volume, 5, [ctypes.c_int, ctypes.c_void_p], int(muted), None)
                found.append(known)
        self._each(turn)
        if not found:  # Windows remembers it for the program, so it is put right once that plays again
            raise OSError("The program is closed")


class OwnSounds(OtherSounds):
    """PineSpeak's own place in the volume mixer, and the output it plays on."""
    OWN = True

    def output(self) -> tuple[str, bool]:
        first = self.default_id()
        return first, WindowsSpeakers.muted(self, first)

    def set_output(self, device: str, muted: bool) -> None:
        WindowsSpeakers.set_muted(self, device, muted)

    def levels(self) -> dict[str, list[Any]]:
        found: dict[str, list[Any]] = {}

        def look(name: str, playing: bool, volume: ctypes.c_void_p) -> None:
            quiet, loud = ctypes.c_int(), ctypes.c_float()
            self._call(volume, 6, [ctypes.c_void_p], ctypes.byref(quiet))
            self._call(volume, 4, [ctypes.c_void_p], ctypes.byref(loud))
            found[name] = [bool(quiet.value), round(loud.value, 4)]
        self._each(look)
        return found

    def set_levels(self, wanted: dict[str, list[Any]]) -> None:
        def turn(name: str, playing: bool, volume: ctypes.c_void_p) -> None:
            if name in wanted:
                self._call(volume, 3, [ctypes.c_float, ctypes.c_void_p], float(wanted[name][1]), None)
                self._call(volume, 5, [ctypes.c_int, ctypes.c_void_p], int(wanted[name][0]), None)
        self._each(turn)


class Audible:
    """The anxiety sound is heard even when this computer is muted, or PineSpeak is turned down in Windows' volume mixer.
    How it was is on disk before anything is changed, and comes back afterwards, also after a crash."""
    LEAST = 0.5  # of the mixer's volume; the sound's own volume is chosen in its window

    def __init__(self, marker: Path, kind: Any = OwnSounds) -> None:
        self.marker, self._kind, self._mixer = marker, kind, None
        self._work: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def _run(self) -> None:
        while True:
            task, done = self._work.get()
            try:
                if self._mixer is None:
                    self._mixer = self._kind()
                task()
            except Exception as exc:
                log.warning("The anxiety sound could not be made audible, or its volume not put back: %s", exc)
            finally:
                done.set()

    def _do(self, task: Any, seconds: float) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="pinelink-audible", daemon=True)
            self._thread.start()
        done = threading.Event()
        self._work.put((task, done))
        done.wait(seconds)

    def muted(self) -> bool:
        """Is the output off that PineSpeak plays on?"""
        found: list[bool] = []
        self._do(lambda: found.append(self._mixer.output()[1]), 0.4)
        return bool(found and found[0])

    def lift(self) -> None:
        def task() -> None:
            if self.marker.exists():
                return  # already so, and what it was is known
            device, quiet = self._mixer.output()
            levels = {k: v for k, v in self._mixer.levels().items() if v[0] or v[1] < self.LEAST}
            if not quiet and not levels:
                return
            partial = self.marker.with_suffix(".part")
            partial.write_text(json.dumps({"output": device if quiet else None, "levels": levels}), encoding="utf-8")
            os.replace(partial, self.marker)
            self._mixer.set_levels({k: [False, max(v[1], self.LEAST)] for k, v in levels.items()})
            if quiet:
                self._mixer.set_output(device, False)
        self._do(task, 0.5)

    def restore(self) -> None:
        def task() -> None:
            try:
                was = json.loads(self.marker.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return
            except (OSError, ValueError):
                was = {}
            if was.get("output"):
                self._mixer.set_output(was["output"], True)
            if was.get("levels"):
                self._mixer.set_levels(was["levels"])
            self.marker.unlink(missing_ok=True)
        if self.marker.exists():
            self._do(task, 1.0)


class AnxietySound:
    """Music for whoever dictates: it starts as they fall silent, runs until their words are there, and stops the moment
    they speak on or press the button. The sounds are parts of videos, cut out here."""

    WAIT = 2.0  # speech goes on after a pause of 1 s in half of the recordings, after 2 s in one of ten
    TALKED = 1.5
    LONGEST = 900
    LEAST_PATIENT, MOST_PATIENT = 45.0, 120.0
    OVERS = ("roll", "drums", "buzzer", "bell", "none")  # made by the page; one of the sounds can be chosen as well
    VIDEO = re.compile(r"^https?://(?:www\.|m\.|music\.)?(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|embed/|live/))([\w-]{11})(?![\w-])", re.I)

    def __init__(self, folder: Path, saved: Any, look: Any, cue: Any, room: Any = lambda on: None, expect: Any = lambda after, source: None, spark: Any = None) -> None:
        self.folder, self.look, self.cue, self.room, self.expect, self.spark = folder, look, cue, room, expect, spark
        saved = saved if isinstance(saved, dict) else {}
        self.settings: dict[str, Any] = {"sound": "", "volume": 0.6, "over": "none", "over_volume": 0.8, "long": 1.4, "done": "roll", "at_end": True, "end_only": True, "begin": "auto", "back": 6.0, "wait": self.WAIT, "fade": 0.9}
        if "over_volume" not in saved and saved.get("over") == "drums":  # what it was before there was a drumroll
            saved = {**saved, "over": "roll"}
        if saved and "at_end" not in saved:  # it marked the end of the recording; now it plays as the words are typed
            saved = {**saved, "over": "none", "done": saved.get("over", "roll") if saved.get("done", "none") == "none" else saved["done"]}
        if saved and "end_only" not in saved and saved.get("over") in ("roll", "drums"):  # drums belong to the words, not to the recording's end
            saved = {**saved, "over": "none"}
        try:
            self.sounds = [s for s in json.loads((folder / "sounds.json").read_text("utf-8")) if (folder / f"{s['id']}.mp3").is_file()]
        except (OSError, ValueError, KeyError, TypeError):
            self.sounds = []
        self.draft: dict[str, Any] | None = None
        self.step = self.error = ""
        self.lock = threading.Lock()
        self._held: dict[str, float] = {}
        self.source = "pendant"
        self._following = False
        self.change(saved)
        self.fresh()

    # ---- the choices
    def change(self, asked: dict[str, Any]) -> None:
        if isinstance(asked.get("sound"), str) and (not asked["sound"] or any(s["id"] == asked["sound"] for s in self.sounds)):
            self.settings["sound"] = asked["sound"]
        if isinstance(asked.get("volume"), (int, float)) and not isinstance(asked["volume"], bool):
            self.settings["volume"] = round(min(1.0, max(0.0, float(asked["volume"]))), 3)
        for key, least, most in (("over_volume", 0.0, 1.0), ("long", 0.4, 1.5), ("back", 0.5, 120.0), ("wait", 0.5, 3.0), ("fade", 0.0, 3.0)):
            if isinstance(asked.get(key), (int, float)) and not isinstance(asked[key], bool):
                self.settings[key] = round(min(most, max(least, float(asked[key]))), 3)
        if asked.get("begin") in ("auto", "fixed", "start"):  # where in the music: so that it ends with the words, a fixed time before its end, or its beginning
            self.settings["begin"] = asked["begin"]
        for key in ("over", "done"):  # as the recording stops, and when the words are there
            if isinstance(asked.get(key), str) and (asked[key] in self.OVERS or any(s["id"] == asked[key] for s in self.sounds)):
                self.settings[key] = asked[key]

    def chosen(self) -> dict[str, Any] | None:
        sound = next((s for s in self.sounds if s["id"] == self.settings["sound"]), None)
        return sound and {"mark": f"{sound['id']}:{sound['at']}", "over": self.settings["over"], "done": self.settings["done"], "long": self.settings["long"],
                          "clips": {s["id"]: s["at"] for s in self.sounds if s["id"] in (self.settings["over"], self.settings["done"])}}

    def state(self) -> dict[str, Any]:
        return {"settings": self.settings, "sounds": self.sounds, "draft": self.draft, "step": self.step, "error": self.error}

    def path(self, key: str, whole: bool = False) -> Path | None:
        if not re.fullmatch(r"[0-9a-f]{12}", key or ""):
            return None
        path = self.folder / (f"{key}.whole.mp3" if whole else f"{key}.mp3")
        return path if path.is_file() else None

    # ---- from a video to a sound
    @staticmethod
    def _run(command: list[str], seconds: float) -> subprocess.CompletedProcess:
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=seconds, creationflags=0x08000000 if os.name == "nt" else 0,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})

    def fetch(self, url: str) -> None:
        url = url.strip()
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or "." not in parts.hostname or re.search(r"[\s\x00-\x1f]", url) or len(url) > 4000:
            raise ValueError("Paste the address of a video or a sound")
        video = self.VIDEO.match(url)  # without the list it was found in
        url = "https://www.youtube.com/watch?v=" + video[1] if video else url
        with self.lock:
            if self.step:
                raise ValueError("Another sound is still being fetched")
            self.step, self.error, self.draft = "Fetching the sound", "", None
        threading.Thread(target=self._fetch, args=(url,), name="pinelink-anxiety-fetch", daemon=True).start()

    def _fetch(self, url: str) -> None:
        key = uuid.uuid4().hex[:12]
        raw = self.folder / f"{key}.raw"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            for old in self.folder.glob("*.whole.mp3"):  # looked at once, and never kept
                if not any(old.name.startswith(s["id"]) for s in self.sounds):
                    old.unlink(missing_ok=True)
            title = self._download(url, raw)
            self.step = "Making an MP3 of it"
            self._make(["-t", str(self.LONGEST), "-i", str(raw)], self.folder / f"{key}.whole.mp3")
            self.draft = {"id": key, "name": title[:200] or urllib.parse.urlsplit(url).hostname, "url": url}
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.error = str(exc) if not isinstance(exc, subprocess.TimeoutExpired) else "The site took too long. Try again"
            log.warning("The sound of a video could not be fetched: %s", exc)
        finally:
            raw.unlink(missing_ok=True)
            self.step = ""

    def _download(self, url: str, to: Path) -> str:
        """The sound of anything on the internet, and its title. Spark fetches it with a downloader that keeps itself up to date;
        should that fail, this computer tries by itself, and brings its own up to date first when it has to."""
        try:
            return self._from_spark(url, to)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            problem = str(exc) or "Spark did not answer"
            log.info("Spark could not fetch the sound (%s): this computer tries", problem)
        self.step = "Trying it from this computer"
        try:
            return self._from_here(url, to)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log.info("Nor could this computer: %s", exc)
            raise ValueError(problem) from exc

    def _from_spark(self, url: str, to: Path) -> str:
        if self.spark is None or not self.spark.configured:
            raise ValueError("Spark is not connected")
        until = time.monotonic() + 1800
        status, job = self.spark.post("/notebook/videos/get", {"url": url, "what": "sound"}, timeout=30.0)
        while True:
            if status != 200:
                raise ValueError(str(job.get("detail") or "Spark did not answer"))
            if job["state"] == "failed":
                raise ValueError(job.get("error") or "It could not be fetched")
            if job["state"] == "done":
                break
            if time.monotonic() > until:
                raise ValueError("It took too long")
            self.step = job["step"] if job.get("step") else "Fetching the sound" + (f", {job['part']}%" if job.get("part") else "")
            time.sleep(0.7)
            status, job = self.spark.get("/notebook/videos/get/" + job["id"], timeout=20.0)
        resp = self.spark.stream("GET", "/notebook/videos/file/" + job["id"], None, {}, timeout=120.0)
        try:
            if resp.status != 200:
                raise ValueError("Spark did not hand the sound out")
            with to.open("wb") as file:
                shutil.copyfileobj(resp, file, 1 << 18)
        finally:
            resp.connection.close()
        return str(job.get("title") or "")

    def _from_here(self, url: str, to: Path) -> str:
        import importlib.util
        own, updated = importlib.util.find_spec("yt_dlp") is not None, False
        while True:
            program = [sys.executable, "-m", "yt_dlp"] if own else [shutil.which("yt-dlp") or ""]
            said = ""
            for more in ([], ["--js-runtimes", "node"]) if program[0] else ():
                got = self._run([*program, "--ignore-config", "--no-playlist", "--playlist-items", "1", "--no-progress", "--force-overwrites", "--no-part", *more, "--match-filters", "!is_live",
                                 "-f", "bestaudio/best", "--max-filesize", "1G", "-o", str(to), "--print", "after_move:%(title)s", "--", url], 600)
                if to.is_file():
                    return got.stdout.decode("utf-8", "replace").strip().splitlines()[-1] if got.stdout.strip() else ""
                said = got.stderr.decode("utf-8", "replace")
            if updated:
                problem = next((x for x in reversed(said.splitlines()) if x.startswith("ERROR")), "").removeprefix("ERROR:").strip()
                raise ValueError(problem[:300] or "The site did not hand it out")
            self.step = "Updating the downloader"
            self._run([sys.executable, "-m", "pip", "install", "-q", "--no-input", "--disable-pip-version-check", "--upgrade", "yt-dlp[default]"], 240)
            importlib.invalidate_caches()
            own, updated = importlib.util.find_spec("yt_dlp") is not None, True
            self.step = "Trying it from this computer"

    def _make(self, what: list[str], to: Path) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise ValueError("ffmpeg is needed for this. Install it with: winget install ffmpeg")
        part = to.with_name(to.name + ".part")
        try:
            done = self._run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *what, "-vn", "-ac", "2", "-ar", "44100", "-b:a", "192k", "-f", "mp3", str(part)], 180)
            if done.returncode or not part.is_file() or part.stat().st_size < 500:
                raise ValueError("The sound could not be made: " + done.stderr.decode("utf-8", "replace")[-200:].strip())
            part.replace(to)
        finally:
            part.unlink(missing_ok=True)

    def cut(self, asked: dict[str, Any]) -> None:
        key, start, end = str(asked.get("id")), asked.get("start"), asked.get("end")
        whole = self.path(key, True)
        known = next((s for s in self.sounds if s["id"] == key), None) or (self.draft if self.draft and self.draft["id"] == key else None)
        if not whole or not known:
            raise ValueError("Fetch the video again")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= self.LONGEST + 5 for x in (start, end)) or end - start < 0.2:
            raise ValueError("The part has to end after it begins")
        self._make(["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(whole)], self.folder / f"{key}.mp3")
        kept = {"id": key, "name": str(asked.get("name") or known["name"]).strip()[:200] or known["name"], "url": known["url"], "start": round(start, 3), "end": round(end, 3), "at": int(time.time() * 1000)}
        self.sounds = [kept if s["id"] == key else s for s in self.sounds] if any(s["id"] == key for s in self.sounds) else [*self.sounds, kept]
        self.draft = None
        if asked.get("use") != "others":  # that one is for the people in a call
            self.settings[asked["use"] if asked.get("use") in ("over", "done") else "sound"] = key
        self._keep()

    def remove(self, key: str) -> None:
        if not any(s["id"] == key for s in self.sounds):
            raise ValueError("That sound is no longer there")
        self.sounds = [s for s in self.sounds if s["id"] != key]
        self._keep()
        if self.settings["sound"] == key:
            self.settings["sound"] = ""
        for which, instead in (("over", "none"), ("done", "roll")):
            if self.settings[which] == key:
                self.settings[which] = instead
        for name in (f"{key}.mp3", f"{key}.whole.mp3"):
            (self.folder / name).unlink(missing_ok=True)

    def _keep(self) -> None:
        part = self.folder / "sounds.part"
        part.write_text(json.dumps(self.sounds, ensure_ascii=False, indent=1), "utf-8")
        part.replace(self.folder / "sounds.json")

    def hear(self, which: str) -> None:
        """Play one of the two short sounds now, the way it will be heard."""
        if not self.chosen():
            raise ValueError("Choose an anxiety sound first. While it is off, nothing is played")
        if self.playing:
            raise ValueError("It is playing for a recording just now")
        self.cue("try-done" if which == "done" else "try-over", self.settings["over_volume"])

    # ---- during a recording. The same calls as CaptureMute.
    def hold(self, source: str, seconds: float) -> None:
        with self.lock:
            if source not in self._held:
                self.source = source  # the one spoken to last
            self._held[source] = time.monotonic() + seconds
            if self._following or not self.chosen():
                return
            self._following = True
        threading.Thread(target=self._follow, name="pinelink-anxiety", daemon=True).start()

    def release(self, source: str) -> None:
        with self.lock:
            self._held.pop(source, None)

    def hush(self) -> None:
        """Silent at once, whatever the pendant is said to be doing."""
        with self.lock:
            self._held.clear()
            self.over = True  # what follows the recording ends with its next look
        self.playing = False
        self.cue("stop", 0)

    def _recording(self) -> bool:
        return any(until > time.monotonic() for until in list(self._held.values()))

    def fresh(self) -> None:
        self.playing = self.begun = self.over = self.switched = False
        self.quiet_at = self.stopped_at = self.fed_at = None
        self.played = self.rolling = False
        self.talked = self.burst = 0.0  # seconds spoken since it played, and in this stretch

    def _follow(self) -> None:
        while True:
            self._follow_one()
            with self.lock:
                if not (self._recording() and self.chosen()):
                    self._following = False
                    return
            time.sleep(0.3)  # the next one began while the last words were still on their way

    def _follow_one(self) -> None:
        self.fresh()
        source = self.source
        began = heard = time.monotonic()
        told = None
        try:
            while not self.over:
                now = time.monotonic()
                if told is None or now - told > 25:  # the pendant hears the music as well, and must not take it for speech
                    told = now
                    self.expect(self.settings["wait"], source)
                pendant = self.look(source)
                if pendant:
                    heard = now
                    self.feed(pendant, now)
                if not self.begun and now - began > 6 and not self._recording() or now - heard > 4 or now - began > 3600:
                    break
                time.sleep(0.1)
        except Exception:
            log.exception("The anxiety sound stopped")
        finally:
            if self.playing:
                self.cue("stop", 0)
            self.expect(None, source)
            rest = time.monotonic() + (min(4.0, self.settings["long"] + 1.0) if self.switched and (self.settings["over"], self.settings["done"]) != ("none", "none") else 0)
            while time.monotonic() < rest and not self._recording():  # the last sound rings out
                time.sleep(0.05)
            self.room(False)

    def back(self, pendant: dict[str, Any], left: float | None = None) -> float | None:
        """How long before its end the music has to begin: what is left of the silence, and what writing the words down usually takes."""
        if self.settings["begin"] != "auto":
            return self.settings["back"] if self.settings["begin"] == "fixed" else None
        number = lambda value, instead: float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else instead
        return round((number(pendant.get("left"), 1.0) if left is None else left) + number(pendant.get("takes"), 4.0), 2)

    def _play(self, pendant: dict[str, Any], left: float | None = None) -> None:
        if self.playing or not self.again():
            return
        self.playing = self.played = True
        self.talked = 0.0
        self.room(True)
        self.cue("play", self.settings["volume"], back=self.back(pendant, left), fade=min(0.15, self.settings["fade"]) if left == 0 else self.settings["fade"])

    def again(self) -> bool:
        """Once in a silence. A noise that passed for speech does not start it a second time: only going on to talk does."""
        return not self.played or self.talked >= self.TALKED

    def patience(self, pendant: dict[str, Any]) -> float:
        """How long the music waits for words. Far longer than they ever take, and never for minutes: then something is wrong."""
        takes = pendant.get("takes")
        usual = float(takes) if isinstance(takes, (int, float)) and not isinstance(takes, bool) else 4.0
        return min(self.MOST_PATIENT, max(self.LEAST_PATIENT, usual * 4))

    def _stop(self, do: str = "stop") -> None:
        if self.playing:
            self.playing = False
            self.cue(do, self.settings["volume"])
            if do == "stop":
                self.room(None)

    def _switch(self, pendant: dict[str, Any], music: bool) -> None:
        """The recording has stopped, and the words are being written down: its own sound, over the music, which goes on."""
        self.switched = True
        music = music and (self.playing or self.again())
        if self.settings["over"] == "none":
            return self._play(pendant, 0.0) if music else None
        self.room(True)
        self.playing, self.played = self.playing or music, self.played or music
        self.cue("switch", self.settings["over_volume"], self.settings["volume"] if music else 0.0, back=self.back(pendant, 0.0))

    def feed(self, pendant: dict[str, Any], now: float) -> None:
        step = pendant.get("step")
        since, self.fed_at = 0.0 if self.fed_at is None else max(0.0, min(1.0, now - self.fed_at)), now
        if step in ("listening", "pause"):
            self.begun, self.stopped_at, self.switched = True, None, False
        elif not self.begun:
            return  # still about the recording before
        if step == "listening":
            self.burst += since
            self.quiet_at = None
            self._stop()
        elif step == "pause":
            if self.quiet_at is None:
                self.quiet_at = now
                if self.burst >= 0.35:  # shorter is a click, or the music itself
                    self.talked += self.burst
                self.burst = 0.0
            # Its own count is what holds: it stands still while a weak link brings nothing. The button may have ended the
            # recording long before that is heard of here, and then nothing may play.
            told = pendant.get("quiet")
            quiet = float(told) if isinstance(told, (int, float)) and not isinstance(told, bool) else now - self.quiet_at
            # Long pauses are for thinking, and speech goes on after them more often: at least half of the silence is waited for.
            if quiet >= max(self.settings["wait"], (quiet + (pendant.get("left") or 0.0)) / 2) - 0.01:
                self._play(pendant)
        elif step == "transcribing":
            if self.stopped_at is None:
                self.stopped_at = now
            if pendant.get("ran_out"):
                if not self.switched:
                    self._switch(pendant, True)
                # The drumroll leads up to the words, and its last stroke falls as they are typed.
                if self.settings["done"] == "roll" and not self.rolling and isinstance(pendant.get("soon"), (int, float)) and pendant["soon"] <= self.settings["long"]:
                    self.rolling = True
                    self.room(True)
                    self.cue("roll", self.settings["over_volume"])
            elif now - self.stopped_at > 0.3 or not self.playing:  # the button ended it: nothing to be anxious about
                self._stop()
                self.over = True
            if not self.over and now - self.stopped_at > self.patience(pendant):
                log.warning("The words of a recording did not come within %.0f s: the music stops", now - self.stopped_at)
                if self.rolling and not self.playing:
                    self.cue("stop", 0)
                self._stop()
                self.over = True
        else:  # the words are there, or never will be
            if step == "done" and pendant.get("ran_out") and not self.switched:
                if self.settings["done"] == "none":
                    self._switch(pendant, False)  # written down before it was seen to have stopped
                else:
                    self.switched = True
                    self.room(True)
            if step == "done" and self.switched:
                if self.settings["done"] != "none":
                    self.playing = False
                    self.cue("over", self.settings["over_volume"])
                self._stop("end")
            if self.rolling and not self.playing and step != "done":
                self.cue("stop", 0)  # no words came
            self._stop()
            self.over = True


class StandInMicrophones(WindowsMicrophones):
    """Leaves open what the stand-in needs: the virtual microphone, and the real one while only PineSpeak listens to it."""

    def __init__(self, stand_in: StandIn) -> None:
        super().__init__()
        self.stand_in = stand_in

    def ids(self) -> list[str]:
        every = super().ids()
        if not self.stand_in.live:
            return every
        virtual = {d["id"].lower() for d in sound_devices("Capture") if StandIn.VIRTUAL.search(d["maker"])}
        heard = any(self._names(d) - {"", "pinespeak"} for d in every if d.lower() in virtual)
        return [d for d in every if d.lower() not in virtual and not self._needed(d, heard)]

    # Programs in which other people listen. One of them on the real microphone would pass your own words on.
    CALLS = re.compile(r"discord|zoom|teams|slack|skype|webex|telegram|whatsapp|signal|chrome|edge|firefox|brave|opera|obs", re.I)

    def _names(self, device_id: str) -> set[str]:
        try:
            return {program_of(pid).lower() for pid in self.listeners(device_id)}
        except OSError:
            return set()

    def _needed(self, device_id: str, heard: bool) -> bool:
        """The stand-in is made from your voice. Once someone hears it, the microphone it comes from stays open, also
        when a program of your own (a recorder, a meter) listens to it as well."""
        names = self._names(device_id)
        return "pinespeak" in names and (names == {"pinespeak"} or heard and not any(self.CALLS.search(n) for n in names))


class EveryProgram:
    """While a stand-in is chosen, the virtual microphone is Windows' own microphone: every program that does not ask for
    a certain one gets it, also one that is started later. What was the default is on disk before it is changed, and
    comes back when the stand-in is switched off, stops working, or PineLink ends."""

    def __init__(self, stand_in: StandIn, marker: Path, kind: Any = WindowsMicrophones, devices: Any = sound_devices) -> None:
        self.stand_in, self.marker, self._kind, self._devices = stand_in, marker, kind, devices
        self._audio: Any = None
        self._began = time.monotonic()
        self.active = False
        self.before: dict[int, str] = {}
        try:
            self.before = {int(k): v for k, v in json.loads(marker.read_text(encoding="utf-8")).items() if isinstance(v, str)}
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        self._name()

    def _name(self) -> None:
        """The stand-in is made from the microphone that was the default, unless a certain one was chosen for it."""
        first = self.before.get(2) or self.before.get(0) or ""
        if first:
            self.stand_in.real = next((d["name"] for d in self._devices("Capture") if d["id"].lower() == first.lower()), "")

    def _remember(self) -> None:
        if self.before:
            partial = self.marker.with_suffix(".part")
            partial.write_text(json.dumps(self.before), encoding="utf-8")
            os.replace(partial, self.marker)
        else:
            self.marker.unlink(missing_ok=True)

    def step(self, ending: bool = False) -> None:
        s = self.stand_in
        wanted = not ending and s.settings["everywhere"] and s.settings["style"] != "off"
        if not (wanted and s.live or self.before):
            self.active = False
            return
        if self._audio is None:
            self._audio = self._kind()
        virtual = [d for d in self._devices("Capture") if d["on"] and StandIn.VIRTUAL.search(d["maker"])]
        ours = {d["id"].lower() for d in virtual}
        if wanted and s.live and virtual:
            # All are read before any is changed: Windows changes the first two together.
            defaults = {role: self._audio.default_of(1, role) for role in (0, 1, 2)}
            others = {role: now for role, now in defaults.items() if not now or now.lower() not in ours}
            if any(others.values()):
                self.before.update({role: now for role, now in others.items() if now})
                self._remember()
                self._name()
            for role in others:
                self._audio.set_default(virtual[0]["id"], role)
                log.info("Programs get the virtual microphone now (%s)", ("console", "multimedia", "communications")[role])
            self.active = True
            return
        if wanted and time.monotonic() - self._began < 25:
            return  # PineLink has just started: the window program reports in a moment
        self.active = False
        for role, was in list(self.before.items()):
            now = self._audio.default_of(1, role)
            if now is None or now.lower() in ours:
                try:
                    self._audio.set_default(was, role)
                except OSError:
                    continue  # unplugged: again until it is back
                log.info("Programs get their own microphone again")
            del self.before[role]
        self._remember()

    def run(self, stop: threading.Event) -> None:
        failed = False
        while not stop.wait(1.0):
            try:
                self.step()
                failed = False
            except Exception as exc:
                if not failed:
                    log.warning("The microphone for every program could not be changed: %s", exc)
                failed = True
        try:
            self.step(ending=True)
        except Exception as exc:
            log.warning("The microphone for every program could not be put back: %s", exc)


def _pixels(wide: int, high: int, draw: Any) -> bytes:
    """What `draw` puts on an empty picture, as rows of blue-green-red-unused. It is given the picture and the screen."""
    w = ctypes.wintypes
    u32, g32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    u32.GetDC.argtypes, u32.GetDC.restype, u32.ReleaseDC.argtypes = [w.HWND], w.HDC, [w.HWND, w.HDC]
    g32.CreateCompatibleDC.argtypes, g32.CreateCompatibleDC.restype = [w.HDC], w.HDC
    g32.CreateDIBSection.argtypes = [w.HDC, ctypes.c_void_p, w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD]
    g32.CreateDIBSection.restype = w.HBITMAP
    g32.SelectObject.argtypes, g32.SelectObject.restype = [w.HDC, w.HGDIOBJ], w.HGDIOBJ
    g32.DeleteObject.argtypes, g32.DeleteDC.argtypes = [w.HGDIOBJ], [w.HDC]
    head = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, wide, -high, 1, 32, 0, 0, 0, 0, 0, 0), 40)
    screen, bits = u32.GetDC(None), ctypes.c_void_p()
    memory = g32.CreateCompatibleDC(screen)
    bitmap = g32.CreateDIBSection(screen, head, 0, ctypes.byref(bits), None, 0)
    try:
        if not bitmap:
            raise OSError("no room for the picture")
        before = g32.SelectObject(memory, bitmap)
        done = draw(memory, screen)
        g32.GdiFlush()
        raw = ctypes.string_at(bits, wide * high * 4) if done else b""
        g32.SelectObject(memory, before)
    finally:
        if bitmap:
            g32.DeleteObject(bitmap)
        g32.DeleteDC(memory)
        u32.ReleaseDC(None, screen)
    if not raw:
        raise OSError("the screen could not be read")
    return raw


def grab_region(left: int, top: int, wide: int, high: int) -> tuple[int, int, int, int, bytes]:
    w, g32 = ctypes.wintypes, ctypes.WinDLL("gdi32")
    _whole_pixels(ctypes.WinDLL("user32"))
    g32.BitBlt.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD]
    # with see-through windows
    return left, top, wide, high, _pixels(wide, high, lambda memory, screen: g32.BitBlt(memory, 0, 0, wide, high, screen, left, top, 0x40CC0020))


def grab_screen() -> tuple[int, int, int, int, bytes]:
    """The screen the mouse is on, as (left, top, width, height, rows of blue-green-red-unused)."""
    w, u32 = ctypes.wintypes, ctypes.WinDLL("user32")

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("all", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]

    _whole_pixels(u32)
    u32.MonitorFromPoint.argtypes, u32.MonitorFromPoint.restype = [w.POINT, w.DWORD], ctypes.c_void_p
    u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MonitorInfo)]
    at, info = w.POINT(), MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    u32.GetCursorPos(ctypes.byref(at))
    if not u32.GetMonitorInfoW(u32.MonitorFromPoint(at, 2), ctypes.byref(info)):
        raise OSError("no screen")
    r = info.all
    return grab_region(r.left, r.top, r.right - r.left, r.bottom - r.top)


_NAMES: dict[str, str] = {}


def program_name(path: str) -> str:
    """What a program calls itself, such as "Visual Studio Code" for Code.exe."""
    if path not in _NAMES:
        name = Path(path).stem
        try:
            ver = ctypes.WinDLL("version")
            size = ver.GetFileVersionInfoSizeW(ctypes.c_wchar_p(path), None)
            data, at, n = ctypes.create_string_buffer(size or 1), ctypes.c_void_p(), ctypes.c_uint()
            if size and ver.GetFileVersionInfoW(ctypes.c_wchar_p(path), 0, size, data):
                if ver.VerQueryValueW(data, ctypes.c_wchar_p("\\VarFileInfo\\Translation"), ctypes.byref(at), ctypes.byref(n)) and n.value >= 4:
                    lang, page = struct.unpack("<HH", ctypes.string_at(at, 4))
                    if ver.VerQueryValueW(data, ctypes.c_wchar_p(f"\\StringFileInfo\\{lang:04x}{page:04x}\\FileDescription"), ctypes.byref(at), ctypes.byref(n)) and n.value > 1:
                        name = ctypes.wstring_at(at).strip()[:80] or name
        except (OSError, ValueError, struct.error):
            pass
        _NAMES[path] = name
    return _NAMES[path]


def open_windows() -> list[dict[str, Any]]:
    """The windows that can be seen, the front one first, in real pixels and without their invisible borders."""
    w, u32, dwm = ctypes.wintypes, ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")
    _whole_pixels(u32)
    proc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    u32.EnumWindows.argtypes = [proc, w.LPARAM]
    for name in ("IsWindowVisible", "IsIconic"):
        getattr(u32, name).argtypes = [w.HWND]
    u32.GetWindowLongW.argtypes, u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.c_int], [w.HWND, ctypes.c_void_p]
    u32.GetWindowTextW.argtypes = u32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    dwm.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]
    found: list[dict[str, Any]] = []

    def each(hwnd: Any, _more: int) -> bool:
        hidden, r, pid, title, kind = ctypes.c_int(), w.RECT(), w.DWORD(), ctypes.create_unicode_buffer(300), ctypes.create_unicode_buffer(80)
        if not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd) or u32.GetWindowLongW(hwnd, -20) & 0xA0 or not u32.GetWindowTextW(hwnd, title, 300):
            return True  # hidden, minimized, a tool window, or one the mouse goes through
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(hidden), 4)
        u32.GetClassNameW(hwnd, kind, 80)
        if hidden.value or kind.value in ("Progman", "WorkerW") or dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)):
            return True
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        path = Win32Bridge._program(pid.value, True)
        mine = Path(path).stem.lower() == "pinespeak" and not (title.value.startswith("PineNote") and title.value != "PineNote entries")
        if r.right - r.left >= 80 and r.bottom - r.top >= 60 and not mine:
            found.append({"hwnd": int(hwnd), "path": path, "title": title.value, "left": r.left, "top": r.top, "width": r.right - r.left, "height": r.bottom - r.top})
        return True
    u32.EnumWindows(proc(each), 0)
    return visible_sides(found[:80])


def visible_sides(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Which sides (left, top, right, bottom) of each window are not wholly behind the ones before it."""
    for n, one in enumerate(windows):
        l, t, r, b = one["left"], one["top"], one["left"] + one["width"] - 1, one["top"] + one["height"] - 1
        along = lambda a, z: [a + (z - a) * k / 24 for k in range(1, 24)]
        free = lambda points: any(not any(o["left"] <= x < o["left"] + o["width"] and o["top"] <= y < o["top"] + o["height"] for o in windows[:n]) for x, y in points)
        one["sides"] = [free([(l, y) for y in along(t, b)]), free([(x, t) for x in along(l, r)]), free([(r, y) for y in along(t, b)]), free([(x, b) for x in along(l, r)])]
    return windows


def window_borders(left: int, top: int, wide: int, high: int) -> list[list[int]]:
    """Where windows lie in a screenshot, as [left, top, right, bottom, sides that are seen], for a crop to snap to. No names."""
    out = []
    for o in open_windows():
        l, t = o["left"] - left, o["top"] - top
        r, b = l + o["width"], t + o["height"]
        if any(o["sides"]) and r > 0 and b > 0 and l < wide and t < high:
            out.append([l, t, r, b, sum(1 << k for k, s in enumerate(o["sides"]) if s)])
    return out[:40]


def find_window(area: dict[str, Any], windows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The window a capture is locked on to. When it was closed, the largest one of the same program."""
    windows = open_windows() if windows is None else windows
    same = [o for o in windows if o["path"].lower() == str(area.get("path") or "").lower()]
    exact = next((o for o in same if o["hwnd"] == area.get("hwnd")), None)
    if exact or not same:
        return exact
    if minimized(area.get("hwnd"), str(area.get("path") or "")):
        return None
    return max(same, key=lambda o: (o["title"] == area.get("title"), o["width"] * o["height"]))


def minimized(hwnd: Any, path: str) -> bool:
    w, u32 = ctypes.wintypes, ctypes.WinDLL("user32")
    u32.IsWindow.argtypes = u32.IsIconic.argtypes = [w.HWND]
    u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.c_void_p]
    pid = w.DWORD()
    if not isinstance(hwnd, int) or not u32.IsWindow(hwnd) or not u32.IsIconic(hwnd):
        return False
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return Win32Bridge._program(pid.value, True).lower() == path.lower()


def grab_window(one: dict[str, Any]) -> tuple[int, int, int, int, bytes]:
    """Only this window, also where others lie over it."""
    w, u32 = ctypes.wintypes, ctypes.WinDLL("user32")
    _whole_pixels(u32)
    u32.GetWindowRect.argtypes, u32.PrintWindow.argtypes = [w.HWND, ctypes.POINTER(w.RECT)], [w.HWND, w.HDC, w.UINT]
    r, left, top, wide, high = w.RECT(), one["left"], one["top"], one["width"], one["height"]
    if not u32.GetWindowRect(one["hwnd"], ctypes.byref(r)):
        raise OSError("that window is gone")
    row = (r.right - r.left) * 4
    x, y = max(0, left - r.left), max(0, top - r.top)
    wide, high = min(wide, r.right - r.left - x), min(high, r.bottom - r.top - y)
    raw = _pixels(r.right - r.left, r.bottom - r.top, lambda memory, _screen: u32.PrintWindow(one["hwnd"], memory, 2))
    raw = b"".join(raw[(y + n) * row + x * 4:(y + n) * row + (x + wide) * 4] for n in range(high))
    if not any(raw[k::4096 + 4].strip(b"\0") for k in range(3)):  # a program that does not draw itself for others
        return grab_region(left, top, wide, high)
    return left, top, wide, high, raw


def clean_area(asked: Any) -> dict[str, Any] | None:
    """What a repeated capture is locked on to: a window by its number, or a region of the screens."""
    if not isinstance(asked, dict):
        return None
    if asked.get("kind") == "region":
        box = [asked.get(k) for k in ("left", "top", "width", "height")]
        if all(isinstance(n, int) and not isinstance(n, bool) and abs(n) < 100000 for n in box) and 16 <= box[2] <= 20000 and 16 <= box[3] <= 20000:
            return {"kind": "region", **dict(zip(("left", "top", "width", "height"), box))}
    elif asked.get("kind") == "window" and isinstance(asked.get("hwnd"), int):
        if asked.get("path"):  # kept from before
            return {"kind": "window", "hwnd": asked["hwnd"], "path": str(asked["path"])[:1000], "title": str(asked.get("title") or "")[:300]}
        one = next((o for o in open_windows() if o["hwnd"] == asked["hwnd"]), None)
        return {"kind": "window", **{k: one[k] for k in ("hwnd", "path", "title")}} if one else None
    return None


def area_name(area: dict[str, Any] | None) -> str:
    return "" if not area else "the same region" if area["kind"] == "region" else program_name(area["path"])


def _whole_pixels(u32: Any) -> None:
    """This thread counts in real pixels, whatever size Windows draws things at."""
    try:
        u32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        pass


def screen_png(wide: int, high: int, raw: bytes, borders: list[list[int]] | None = None) -> bytes:
    rgb = bytearray(wide * high * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = raw[2::4], raw[1::4], raw[0::4]
    row = wide * 3
    lines = b"".join(b"\0" + rgb[y * row:(y + 1) * row] for y in range(high))
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress(lines, 4))
            + (part(b"tEXt", b"PineSpeak windows\0" + json.dumps(borders).encode()) if borders else b"") + part(b"IEND", b""))


def png_as_dib(png: bytes) -> bytes:
    """A picture made by screen_png, the way Windows keeps pictures on the clipboard."""
    wide, high = struct.unpack(">II", png[16:24])
    size = struct.unpack(">I", png[33:37])[0]
    lines, row = zlib.decompress(png[41:41 + size]), wide * 3 + 1
    pad, out = b"\0" * (-wide * 3 % 4), []
    for y in range(high - 1, -1, -1):
        rgb = lines[y * row + 1:(y + 1) * row]
        bgr = bytearray(rgb)
        bgr[0::3], bgr[2::3] = rgb[2::3], rgb[0::3]
        out += (bytes(bgr), pad)
    body = b"".join(out)
    return struct.pack("<IiiHHIIiiII", 40, wide, high, 1, 24, 0, len(body), 0, 0, 0, 0) + body


def flash_screen(left: int, top: int, wide: int, high: int) -> None:
    """One short white flash. It takes neither the keyboard nor the mouse."""
    w, u32 = ctypes.wintypes, ctypes.WinDLL("user32")
    _whole_pixels(u32)
    u32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    u32.CreateWindowExW.restype = w.HWND
    u32.SetLayeredWindowAttributes.argtypes = [w.HWND, w.DWORD, w.BYTE, w.DWORD]
    u32.ShowWindow.argtypes, u32.DestroyWindow.argtypes, u32.UpdateWindow.argtypes = [w.HWND, ctypes.c_int], [w.HWND], [w.HWND]
    # See-through to the mouse, above the rest, never the active window, a plain white rectangle.
    window = u32.CreateWindowExW(0x080800A8, "Static", "", 0x80000006, left, top, wide, high, None, None, None, None)
    if not window:
        return
    try:
        message = w.MSG()
        for step in range(9):
            u32.SetLayeredWindowAttributes(window, 0, 150 - step * 18, 2)
            if not step:
                u32.ShowWindow(window, 4)
                u32.UpdateWindow(window)
            while u32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                u32.DispatchMessageW(ctypes.byref(message))
            time.sleep(0.018)
    finally:
        u32.DestroyWindow(window)


# The files of an entry, with its words, and a single picture as a picture as well.
WHOLE_TO_CLIPBOARD = """$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$files = ConvertFrom-Json $env:PINELINK_FILES
$all = New-Object System.Collections.Specialized.StringCollection
foreach ($f in $files) { [void]$all.Add([string]$f) }
$put = New-Object System.Windows.Forms.DataObject
$put.SetFileDropList($all)
if ($env:PINELINK_TEXT) { $put.SetText($env:PINELINK_TEXT) }
if ($all.Count -eq 1 -and $all[0] -match '\\.(png|jpe?g|gif|bmp|tiff?)$') {
  try {
    $picture = [System.Drawing.Image]::FromFile($all[0])
    $png = New-Object System.IO.MemoryStream
    $picture.Save($png, [System.Drawing.Imaging.ImageFormat]::Png)
    $put.SetData('PNG', $false, $png)
    $put.SetImage($picture)
  } catch {}
}
[System.Windows.Forms.Clipboard]::SetDataObject($put, $true, 10, 50)
"""


def picture_to_clipboard(png: bytes) -> bool:
    w, u32, k32 = ctypes.wintypes, ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    u32.OpenClipboard.argtypes = [w.HWND]
    u32.SetClipboardData.argtypes, u32.SetClipboardData.restype = [w.UINT, w.HANDLE], w.HANDLE
    u32.RegisterClipboardFormatW.argtypes, u32.RegisterClipboardFormatW.restype = [w.LPCWSTR], w.UINT
    k32.GlobalAlloc.argtypes, k32.GlobalAlloc.restype = [w.UINT, ctypes.c_size_t], w.HGLOBAL
    k32.GlobalLock.argtypes, k32.GlobalLock.restype = [w.HGLOBAL], ctypes.c_void_p
    k32.GlobalUnlock.argtypes, k32.GlobalFree.argtypes = [w.HGLOBAL], [w.HGLOBAL]
    forms = [(8, png_as_dib(png)), (u32.RegisterClipboardFormatW("PNG"), png)]
    for _ in range(15):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return False
    try:
        u32.EmptyClipboard()
        put = 0
        for form, data in forms:
            memory = k32.GlobalAlloc(2, len(data))
            place = k32.GlobalLock(memory) if memory else None
            if not place:
                continue
            ctypes.memmove(place, data, len(data))
            k32.GlobalUnlock(memory)
            if u32.SetClipboardData(form, memory):
                put += 1
            else:
                k32.GlobalFree(memory)
        return put > 0
    finally:
        u32.CloseClipboard()


def names_in(drop: Any) -> list[str]:
    """The paths in what Windows keeps for copied or dragged files."""
    w, shell = ctypes.wintypes, ctypes.WinDLL("shell32")
    shell.DragQueryFileW.argtypes, shell.DragQueryFileW.restype = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT], w.UINT
    found = []
    for n in range(shell.DragQueryFileW(drop, 0xFFFFFFFF, None, 0) if drop else 0):
        text = ctypes.create_unicode_buffer(shell.DragQueryFileW(drop, n, None, 0) + 1)
        shell.DragQueryFileW(drop, n, text, len(text))
        found.append(text.value)
    return [p for p in found if p]


def copied_files() -> list[str]:
    """The files and folders somebody copied, for example in Explorer. Empty when something else is on the clipboard."""
    if os.name != "nt":
        return []
    w, u32 = ctypes.wintypes, ctypes.WinDLL("user32")
    u32.OpenClipboard.argtypes = [w.HWND]
    u32.GetClipboardData.argtypes, u32.GetClipboardData.restype = [w.UINT], w.HANDLE
    if not u32.IsClipboardFormatAvailable(15):
        return []
    for _ in range(15):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        raise OSError("the clipboard is in use")
    try:
        return names_in(u32.GetClipboardData(15))
    finally:
        u32.CloseClipboard()


def press_paste(window: int) -> bool:
    """Ctrl+V once, and only into the window the words went into, with no key held down."""
    u32 = ctypes.WinDLL("user32")
    u32.GetForegroundWindow.restype = ctypes.wintypes.HWND
    u32.GetAsyncKeyState.restype = ctypes.c_short
    until = time.monotonic() + 2.0
    while any(u32.GetAsyncKeyState(k) < 0 for k in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        if time.monotonic() > until:
            return False
        time.sleep(0.03)
    if not window or int(u32.GetForegroundWindow() or 0) != window:
        return False
    for key, up in ((0x11, 0), (0x56, 0), (0x56, 2), (0x11, 2)):
        u32.keybd_event(key, 0, up, 0)
    return True


class Shot:
    def __init__(self, source: str, began: float | None = None, mark: int | None = None) -> None:
        self.source, self.at = source, time.time() if began is None else began  # when the recording began
        self.mark = mark  # the press on the pendant's button it was taken for
        self.name = "Screenshot " + time.strftime("%Y-%m-%d %H.%M.%S") + ".png"
        self.png = b""
        self.ready, self.ended, self.delivered = threading.Event(), threading.Event(), threading.Event()


class Snapshots:
    """A picture of the screen for each thing said: taken as the recording starts, or at each press
    on the pendant's button while it records, and kept with its words.

    A picture finds its words by when the recording began, as Spark counted it.
    One whose recording had no words is forgotten, and never leaves this PC."""

    THEN = ("keep", "paste", "copy", "draw")
    WHEN = ("start", "press")
    NEAR = 8.0  # seconds between Spark's start of a recording and this PC hearing of it
    PATIENCE = 600.0

    def __init__(self, on: bool, then: Any, ask: Any, upload: Any, show: Any, allowed: Any = lambda source: True) -> None:
        self.on, self.then = on, then if then in self.THEN else "paste"
        self.ask, self.upload, self.show, self.allowed = ask, upload, show, allowed
        self.when = "start"
        self.presses: Any = lambda: None
        self.look = 0.25
        self.area: dict[str, Any] | None = None  # what every picture is of; without it, the screen the mouse is on
        self.borders = window_borders
        self.grab, self.flash, self.clip, self.paste = self._grab, flash_screen, picture_to_clipboard, press_paste
        self.pause, self.settle = 1.5, 0.6
        self._holds: dict[str, float] = {}
        self._shots: list[Shot] = []
        self._lock = threading.Lock()

    def hold(self, source: str, seconds: float) -> None:
        with self._lock:
            now = time.monotonic()
            running = any(until > now for until in self._holds.values())  # two programs may tell of the same recording
            self._holds[source] = now + seconds
            if running or not self.on or not self.allowed(source):
                return
            if self.when == "press":
                threading.Thread(target=self._watch, args=(source, time.time()), name="pinelink-presses", daemon=True).start()
                return
            shot = Shot(source)
            self._shots = self._shots[-3:] + [shot]
        threading.Thread(target=self._take, args=(shot,), name="pinelink-screenshot", daemon=True).start()

    def _watch(self, source: str, began: float) -> None:
        """One picture for each press while this recording runs."""
        taken, last = 0, False
        while True:
            try:
                told = self.presses() or {}
            except Exception:
                told = {}
            # Presses of the recording before are older than this one. The pendant's start is heard of a moment late.
            ours = [a for a in told.get("ages") or [] if isinstance(a, (int, float)) and a <= time.time() - began + 1.0]
            for mark in range(taken + 1, len(ours) + 1):
                shot = Shot(source, began, mark)
                with self._lock:
                    if not self.on or self.when != "press":
                        return
                    self._shots = self._shots[-11:] + [shot]
                threading.Thread(target=self._take, args=(shot,), name="pinelink-screenshot", daemon=True).start()
            taken = max(taken, len(ours))
            if last:
                return
            last = not self._recording()  # a press just before the end is looked for once more
            time.sleep(self.look)

    def release(self, source: str) -> None:
        with self._lock:
            self._holds.pop(source, None)

    def _recording(self) -> bool:
        with self._lock:
            return any(until > time.monotonic() for until in self._holds.values())

    def _grab(self) -> tuple[int, int, int, int, bytes]:
        area = self.area
        if not area:
            return grab_screen()
        if area["kind"] == "region":
            return grab_region(area["left"], area["top"], area["width"], area["height"])
        one = find_window(area)
        if one is None:  # never something else instead
            raise OSError("the window it is locked on to is closed or minimized")
        return grab_window(one)

    def locked(self) -> dict[str, Any] | None:
        area = self.area
        if not area or area["kind"] == "region":
            return area
        one = find_window(area)
        return {"kind": "window", "name": program_name(area["path"]), "lost": one is None}

    def _take(self, shot: Shot) -> None:
        try:
            left, top, wide, high, raw = self.grab()
        except Exception as exc:
            log.warning("No screenshot: %s", exc)
            self._forget(shot)
            shot.ready.set()
            return
        threading.Thread(target=self.flash, args=(left, top, wide, high), daemon=True).start()
        try:
            borders = self.borders(left, top, wide, high)
        except Exception:
            borders = []
        shot.png = screen_png(wide, high, raw, borders)
        del raw
        shot.ready.set()
        try:
            self._attach(shot)
        except Exception as exc:
            log.warning("The screenshot was not kept: %s", exc)
        finally:
            self._forget(shot)

    def _forget(self, shot: Shot) -> None:
        with self._lock:
            if shot in self._shots:
                self._shots.remove(shot)

    def _attach(self, shot: Shot) -> None:
        while self._recording() and shot.at == self._shots[-1].at:
            time.sleep(self.pause / 5)
        until, found = time.monotonic() + self.PATIENCE, None
        while time.monotonic() < until:
            got = self.ask({"ago": round(time.time() - shot.at, 2), **({"mark": shot.mark} if shot.mark else {})})
            if got.get("page"):
                found = found or time.monotonic()
                pc = str(got.get("pc") or "")
                if "@" in pc and pc.split("@")[-1].lower() != socket.gethostname().lower():
                    return  # the words went to another computer, which has its own picture
                # Where the words went is told a moment after they are kept.
                if pc or shot.delivered.is_set() or time.monotonic() - found > 5 * self.pause:
                    made = self.upload(shot.name, got["page"], shot.png)
                    with self._lock:
                        latest = not any(s.at == shot.at and (s.mark or 0) > (shot.mark or 0) for s in self._shots)
                    if made and self.then == "draw" and latest:
                        shot.delivered.wait(3 * self.pause)
                        time.sleep(self.settle)
                        self.show(got["page"], made)
                    return
            time.sleep(self.pause)

    def delivered(self, session: str, mode: str, window: int) -> str:
        """The words of a recording are where they belong. Says what was done with its pictures."""
        with self._lock:
            waiting = [s for s in self._shots if not s.delivered.is_set()]
        if not waiting or not session:
            return "none"
        came, ago = time.monotonic(), self.ask({"session": session}).get("ago")
        if not isinstance(ago, (int, float)):
            return "none"
        shot = min(waiting, key=lambda s: abs(time.time() - s.at - ago))
        if abs(time.time() - shot.at - ago) > self.NEAR:
            return "none"
        done, all_of_it = "none", sorted((s for s in waiting if s.at == shot.at), key=lambda s: s.mark or 0)
        for n, shot in enumerate(all_of_it):
            if self.then == "copy" and n < len(all_of_it) - 1:  # the clipboard holds one: the last
                shot.delivered.set()
                continue
            done = self._follow(shot, mode, window, came if not n else time.monotonic())
        return done

    def _follow(self, shot: Shot, mode: str, window: int, came: float) -> str:
        done = "kept"
        try:
            # Words that found no text field are on the clipboard themselves and stay there.
            if self.then in ("paste", "copy") and "inserted" in mode and shot.ready.wait(5) and shot.png:
                # The program reads the words from the clipboard first.
                time.sleep(max(0.0, self.settle - (time.monotonic() - came)))
                if self.then == "copy":
                    done = "copied" if self.clip(shot.png) else "kept"
                elif window and self.front() == window and self.clip(shot.png):
                    done = "pasted" if self.paste(window) else "copied"
        finally:
            shot.delivered.set()
        return done

    @staticmethod
    def front() -> int:
        u32 = ctypes.WinDLL("user32")
        u32.GetForegroundWindow.restype = ctypes.wintypes.HWND
        return int(u32.GetForegroundWindow() or 0)


class Together:
    """Several that follow the same recordings."""

    def __init__(self, *all: Any) -> None:
        self.all = all

    def hold(self, source: str, seconds: float) -> None:
        for one in self.all:
            one.hold(source, seconds)

    def release(self, source: str) -> None:
        for one in self.all:
            one.release(source)


class CaptureMute:
    """Mutes this PC's speakers, or its microphones, while something is being recorded.

    Every hold expires by itself, so a lost "stopped" cannot leave the PC silent.
    What was muted is on disk before it is muted, so a restart undoes it. Sound
    the user had already muted is left alone."""

    def __init__(self, marker: Path, enabled: bool, speakers: Any = None, kind: Any = WindowsSpeakers, partner: Any = None) -> None:
        self.marker = marker
        self._kind = kind
        self.partner = partner  # another one that follows the same recordings
        self.enabled = enabled
        self._speakers = speakers
        self._holds: dict[str, float] = {}
        self._wake = threading.Condition()
        self._steps = 0
        self._changed = False  # a signal sent while the worker is busy is not lost
        self._closing = False
        self.unless: Any = lambda: False  # true while a recording is to leave the sound on
        self._seen: set[str] = set()
        self._ours: set[str] = set()
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
            self._ours = {d for d in saved if isinstance(d, str)}
        except (OSError, ValueError, TypeError):
            pass

    def _signal(self) -> None:
        self._changed = True
        self._wake.notify()

    def hold(self, source: str, seconds: float) -> None:
        if self.partner:
            self.partner.hold(source, seconds)
        with self._wake:
            fresh = source not in self._holds
            self._holds[source] = time.monotonic() + seconds
            if fresh:
                self._signal()

    def release(self, source: str) -> None:
        if self.partner:
            self.partner.release(source)
        with self._wake:
            if self._holds.pop(source, None) is not None:
                self._signal()

    def set_enabled(self, enabled: bool) -> None:
        with self._wake:
            self.enabled = enabled
            self._signal()

    def nudge(self) -> None:
        with self._wake:
            self._signal()

    def settled(self, seconds: float) -> None:
        """Waits until the last change was carried out, but not for ever."""
        until, seen = time.monotonic() + seconds, self._steps
        while time.monotonic() < until and (self._changed or self._steps == seen):
            time.sleep(0.01)

    def _remember(self) -> None:
        if self._ours:
            partial = self.marker.with_suffix(".part")
            partial.write_text(json.dumps(sorted(self._ours)), encoding="utf-8")
            os.replace(partial, self.marker)
        else:
            self.marker.unlink(missing_ok=True)

    def step(self) -> float | None:
        """Bring the speakers in line; returns how long until the next look."""
        with self._wake:
            now = time.monotonic()
            self._holds = {k: v for k, v in self._holds.items() if v > now}
            held = bool(self.enabled and self._holds and not self._closing)
        wanted = held and not self.unless()
        if wanted:
            problem = None
            for device in self._speakers.ids():
                if device in self._seen:  # once each: the user may unmute meanwhile
                    continue
                try:
                    if not self._speakers.muted(device):
                        self._ours.add(device)
                        self._remember()
                        self._speakers.set_muted(device, True)
                except OSError as exc:  # one that cannot be muted does not keep the others open
                    problem = exc
                    continue
                self._seen.add(device)
            if problem and not self._seen:
                raise problem
            return 0.25
        self._seen.clear()
        for device in list(self._ours):
            try:
                self._speakers.set_muted(device, False)
            except OSError:
                continue  # unplugged: try again until it is back
            self._ours.discard(device)
        self._remember()
        return 0.25 if held else 3.0 if self._ours else None

    def run(self) -> None:
        failures = 0
        while True:
            try:
                if self._speakers is None:
                    self._speakers = self._kind()
                wait = self.step()
                self._steps += 1
                failures = 0
            except Exception as exc:
                failures += 1
                if failures == 1:
                    log.warning("Could not change the %s: %s", "speakers" if self._kind is WindowsSpeakers else "microphones", exc)
                wait = min(5.0, 0.5 * failures)
            with self._wake:
                if self._closing:
                    return
                self._wake.wait_for(lambda: self._changed, wait)
                self._changed = False

    def close(self) -> None:
        with self._wake:
            self._closing = True
            self._signal()


# ---------------------------------------------------------------------------
# Core PineLink Service Orchestrator
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# "Send to Pine": the right-click menus of Windows, Edge and Chrome
# ---------------------------------------------------------------------------
# The key gives the extension the same id on every PC, so that PineLink can tell it from web pages.
EXTENSION_ORIGIN = "chrome-extension://lghcideemffpijofcmagbkjjlemgjgmk"
_EXTENSION = {
    "manifest.json": json.dumps({
        "manifest_version": 3, "name": "Send to Pine", "version": "1.0", "description": "Right-click text, links, pictures, films or a page to put it on the PineSpeak PineShare.",
        "key": "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAs0r/QMBznHUhqLddKvWIRZmCKiU5MisulDL5UVbKs+WkDls/NJ0VklcQgtzO8FnE18b1O9cPbmuAUjYvQzdLezqXG9LK0ZWJ/HEaUMODZLLNsxASG+ySmpIHgFcNbskRgBcrDiR2qBSsLYQbRPImbf59G97HqRvL6MTdh+XJ/x+ss/tkQb1p2ZDTfPXwQ+NZXRaE1fxG1k1SPzQs2gRY4+hpeBaGBlMpbhF40LBPSPBZwcYfbbw8NL226Hm4pwLm3uZWj0aVfCFaQdbQP8j9qRY9HmeT29+5SKGPdH4rkHCmTNGoFmVqsNx3+nh8ZtY8JxxO5VKGgLLi9DN8NeIXFQIDAQAB",
        "permissions": ["contextMenus"], "host_permissions": ["<all_urls>"], "background": {"service_worker": "send.js"}, "action": {"default_title": "Send this page to Pine"}}, indent=1),
    "send.js": r'''// Everything goes to PineLink on this computer, which hands it to Spark.
const PINE = 'http://127.0.0.1:8189/send';
chrome.runtime.onInstalled.addListener(() => chrome.contextMenus.removeAll(() => {
  chrome.contextMenus.create({id: 'send', title: 'Send to Pine', contexts: ['selection', 'link', 'image', 'video', 'audio', 'page']});
  chrome.contextMenus.create({id: 'link', title: 'Send to Pine as a link', contexts: ['image', 'video', 'audio']});
}));
async function post(path, body, type) {
  const r = await fetch(PINE + path, {method: 'POST', headers: {'Content-Type': type || 'application/json'}, body});
  if (!r.ok) throw Error('PineLink answered ' + r.status);
}
function fileName(url, type) {
  let name = '';
  try { if (/^https?:/.test(url)) name = decodeURIComponent(new URL(url).pathname.split('/').pop()); } catch {}
  const end = {'image/jpeg': 'jpg', 'image/svg+xml': 'svg', 'audio/mpeg': 'mp3', 'video/quicktime': 'mov'}[type] || (/^(image|video|audio)\\/([a-z0-9]+)/.exec(type) || [])[2] || '';
  if (!/\\.[a-z0-9]{2,5}$/i.test(name)) name = (name || 'From the web') + (end ? '.' + end : '');
  return name.slice(-200);
}
async function send(info, tab) {
  const from = {from: info.frameUrl || info.pageUrl || tab?.url || '', from_title: tab?.title || ''};
  const link = (url, title) => post('', JSON.stringify({url, title, ...(url === from.from ? {} : from)}));
  if (info.mediaType && info.srcUrl) {
    if (info.menuItemId === 'link' && /^https?:/.test(info.srcUrl)) return link(info.srcUrl, '');
    if (info.menuItemId !== 'link' && !info.srcUrl.startsWith('blob:')) {
      try {
        const r = await fetch(info.srcUrl, {credentials: 'include'});
        if (r.ok) { const b = await r.blob(); return await post('/file?' + new URLSearchParams({name: fileName(info.srcUrl, b.type.split(';')[0]), ...from}), b, 'application/octet-stream'); }
      } catch (e) { console.warn(e); }
    }
    return link(from.from, from.from_title);  // a stream that is not a file: its page
  }
  if (info.selectionText) return post('', JSON.stringify({text: info.selectionText, ...from}));
  if (info.linkUrl) return link(info.linkUrl, '');
  return link(from.from, from.from_title);
}
function run(info, tab) {
  send(info, tab).then(() => chrome.action.setBadgeText({text: ''}), e => {
    console.error(e); chrome.action.setBadgeBackgroundColor({color: '#b3432f'}); chrome.action.setBadgeText({text: '!'}); chrome.action.setTitle({title: 'Not sent: is PineLink running?'});
  });
}
chrome.contextMenus.onClicked.addListener(run);
chrome.action.onClicked.addListener(tab => run({menuItemId: 'send', pageUrl: tab.url}, tab));
'''.replace("\\\\", "\\"),
}


def write_extension(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in _EXTENSION.items():
        if not (folder / name).is_file() or (folder / name).read_text(encoding="utf-8") != text:
            (folder / name).write_text(text, encoding="utf-8")


class AppFetcher:
    """PineNote for a Mac: Spark makes it, this computer fetches it into Downloads and shows where it is."""
    NAMES = {"net": "PineNote for Mac.zip", "own": "PineNote for Mac, own notebook.zip"}

    def __init__(self, spark: Any, show: Any, folder: Path | None = None):
        self.spark, self.show, self.folder = spark, show, folder or Path.home() / "Downloads"
        self.lock, self.now = threading.Lock(), {"busy": False, "step": "", "error": "", "file": ""}

    def start(self, kind: str) -> dict[str, Any]:
        if kind not in self.NAMES:
            raise ValueError("There is no such program")
        with self.lock:
            if not self.now["busy"]:
                self.now = {"busy": True, "step": "Asking Spark", "error": "", "file": ""}
                threading.Thread(target=self._run, args=(kind,), name="pinelink-export", daemon=True).start()
            return dict(self.now)

    def _run(self, kind: str) -> None:
        now, draft = self.now, None
        try:
            for turn in range(300):
                status, got = self.spark.post(f"/notebook/apps/{kind}", {}) if turn == 0 else self.spark.get("/notebook/apps")
                if status != 200:
                    raise OSError("Spark has not updated to this yet. Press F5 first" if status in (404, 405) else str(got.get("detail") or f"Spark answered {status}"))
                got = got if turn == 0 else got["kinds"][kind]
                if got["ready"]:
                    break
                if got["error"] and not got["busy"]:
                    raise OSError(got["error"])
                now["step"] = got["step"] or "Spark is making it"
                time.sleep(1)
            else:
                raise OSError("Spark needed too long")
            now["step"] = "Fetching it"
            self.folder.mkdir(parents=True, exist_ok=True)
            whole = self.folder / self.NAMES[kind]
            draft = whole.with_name(whole.name + ".part")
            status = self.spark.download(f"/notebook/apps/{kind}", draft)
            if status != 200 or draft.stat().st_size != got["size"]:
                raise OSError("It did not arrive whole. Try again")
            draft.replace(whole)
            now["file"] = str(whole)
            self.show(whole)
        except Exception as exc:
            now["error"] = str(exc) or type(exc).__name__
        finally:
            if draft is not None:
                draft.unlink(missing_ok=True)
            now["busy"] = False


class StageFrightWords:
    """Brings what was said in StageFright's recordings to Spark, where it stays when the files here are deleted.

    VidBox puts one Markdown file per recording in the outbox: a few lines about it between two lines of ---, then the
    words. A file leaves the outbox once Spark has it. VidBox keeps its own copy beside the video.
    """

    EVERY = 5.0
    LONGEST = 4_000_000

    def __init__(self, spark: Any, outbox: Path):
        self.spark, self.outbox = spark, outbox
        self.refused: dict[str, str] = {}

    @staticmethod
    def read(path: Path, raw: str) -> dict[str, Any]:
        raw, about = raw.lstrip("\ufeff").replace("\r\n", "\n"), {}
        head = re.match(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", raw, re.S)
        if head:
            raw = raw[head.end():]
            for line in head[1].split("\n"):
                name, colon, value = line.partition(":")
                if colon:
                    about[name.strip().lower()] = value.strip().strip("\"'")
        recorded = seconds = None
        try:
            recorded = datetime.fromisoformat(about["recorded"].replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError, OSError, OverflowError):
            try:
                recorded = path.stat().st_mtime
            except OSError:
                pass
        try:
            seconds = float(about["duration"])
        except (KeyError, ValueError):
            pass
        more = {}
        if takes := [int(n) for n in re.findall(r"\d{1,8}", about.get("takes", ""))][:20000]:
            more["takes"] = takes  # a whole moment
        if about.get("title"):
            more["title"] = about["title"][:1000]
        return {**more, "key": (about.get("id") or path.stem)[:200], "text": raw.strip(), "video": about.get("video", "")[:300],
                "pc": socket.gethostname()[:100], "recorded": recorded if recorded and recorded > 0 else None,
                "seconds": seconds if seconds is not None and 0 <= seconds <= 864000 else None}

    @staticmethod
    def _mark(path: Path) -> str:
        about = path.stat()
        return f"{about.st_size}:{about.st_mtime_ns}"

    def look(self) -> int:
        """Send what waits, the newest first. Returns how many arrived. What Spark did not take stays for the next time."""
        try:
            waiting = sorted((p for p in self.outbox.iterdir() if p.suffix.lower() == ".md"), key=lambda p: p.name, reverse=True)
        except OSError:
            return 0  # VidBox made none yet
        arrived = 0
        for path in waiting:
            try:
                mark = self._mark(path)
                if self.refused.get(path.name) == mark:
                    continue
                item = self.read(path, path.read_text("utf-8", errors="replace")) if path.stat().st_size <= self.LONGEST else None
            except OSError:
                continue
            status = 200
            if item is None or item["text"]:
                status = self.spark.post("/notebook/stagefright", item, timeout=30.0)[0] if item else 422
                if status == 422:  # it stays where it is, and is not asked about again until it changes
                    log.warning("What was said in %s could not be kept", path.name)
                    self.refused[path.name] = mark
                    continue
                if status != 200:
                    return arrived
                arrived += 1
            try:
                if self._mark(path) == mark:  # written anew meanwhile: that one is still to be sent
                    path.unlink()
            except OSError:
                pass
        return arrived

    def run(self, stop: threading.Event) -> None:
        stop.wait(4)
        while not stop.is_set():
            try:
                if self.spark.configured:
                    self.look()
            except Exception:
                log.exception("StageFright's transcripts could not be read")
            stop.wait(self.EVERY)


class Films:
    """A StageFright recording of this computer as one MP4 with its sound, small enough for a page.

    VidBox keeps the picture and each microphone in files of their own, and removes them when it likes. What a page gets
    is a copy that PineSpeak keeps.
    """

    MOST = 20_000_000

    def __init__(self, spark: Any, settings: Path, usual: Path, api: Path | None = None):
        self.spark, self.settings, self.usual, self.api = spark, settings, usual, api  # `api`: where VidBox writes how it can be asked
        self._one = threading.Lock()

    def find(self, key: str) -> tuple[Path, dict[str, Any]]:
        """The folder and the record of one take, by the name VidBox gave its transcript."""
        got = re.fullmatch(r"([A-Za-z0-9-]{1,80})-(\d{1,8})", key)
        roots = [self.usual]
        try:
            roots.insert(0, Path(json.loads(self.settings.read_text("utf-8"))["config"]["outputDir"]))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        for root in roots if got else ():
            folder = root / ".sessions" / got[1]
            try:
                takes = json.loads((folder / "session.json").read_text("utf-8"))["segments"]
                take = next(t for t in takes if t.get("index") == int(got[2]))
                if (folder / "segments" / Path(take["videoPath"]).name).is_file():
                    return folder / "segments", take
            except (OSError, ValueError, KeyError, TypeError, StopIteration):
                continue
        raise ValueError("vidBox no longer has this recording")

    @staticmethod
    def plan(seconds: float, most: int) -> tuple[int, int]:
        """Bits per second for the picture, and its greatest height: a long film gets a smaller picture, not a blurred one."""
        rate = int(max(60_000, min(8_000_000, most * 8 * 0.94 / max(seconds, 0.5) - 128_000)))
        room = next(h for least, h in ((5_000_000, 1440), (2_400_000, 1080), (1_100_000, 720), (450_000, 480), (0, 360)) if rate >= least)
        return rate, room

    def command(self, ffmpeg: str, folder: Path, take: dict[str, Any], out: Path, rate: int, height: int) -> list[str]:
        seconds = max(0.1, (float(take.get("durationMs") or 0) - float(take.get("trimTailMs") or 0)) / 1000)
        began = float(take.get("videoStartedAt") or take.get("startedAt") or 0)
        sounds = [(m.get("path"), m.get("startedAt")) for m in take.get("micAudioPaths") or []]
        sounds.append((take.get("systemAudioPath"), take.get("systemAudioStartedAt")))
        inputs, chains = ["-i", str(folder / Path(take["videoPath"]).name)], []
        for path, at in sounds:
            if not path or not (folder / Path(path).name).is_file():
                continue
            n, lead = len(chains) + 1, (began - float(at or take.get("startedAt") or began)) / 1000
            inputs += ["-i", str(folder / Path(path).name)]
            place = f"atrim=start={lead:.3f},asetpts=PTS-STARTPTS" if lead > 0 else f"adelay={round(-lead * 1000)}:all=1"
            chains.append(f"[{n}:a:0]aresample=48000:async=1:first_pts=0,{place}[a{n}]")
        # Takes of older builds carry the wrong colour label; see VidBox's own export.
        old = "" if take.get("made") == "card" else "setparams=colorspace=bt470bg,"
        graph = [f"[0:v:0]{old}scale=-2:'trunc(min(ih,{height})/2)*2':out_color_matrix=bt709,format=yuv420p[v]", *chains]
        if chains:
            graph.append("".join(f"[a{n + 1}]" for n in range(len(chains))) + f"amix=inputs={len(chains)}:duration=longest:normalize=0,alimiter=limit=0.97,apad[a]")
        return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[v]",
                *(["-map", "[a]", "-c:a", "aac", "-b:a", "128k", "-ac", "2"] if chains else []), "-t", f"{seconds:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-maxrate", str(rate), "-bufsize", str(rate * 2), "-colorspace", "bt709",
                "-map_metadata", "-1", "-movflags", "+faststart", "-f", "mp4", str(out)]

    def whole(self, key: str) -> bytes | None:
        """The finished film of the whole moment, as VidBox makes it: both sides, with its sound settings. None without VidBox."""
        if self.api is None:
            return None
        try:
            about = json.loads(self.api.read_text("utf-8"))
            port, token = int(about.get("port") or urllib.parse.urlsplit(str(about.get("url") or about.get("address") or "")).port or 0), str(about["token"])
            ask = urllib.request.Request(f"http://127.0.0.1:{port}/v1/stagefright/film", json.dumps({"id": key}).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + token})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(ask, timeout=900) as reply:
                made = json.loads(reply.read(100_000))
            film = Path(made["path"])
            if film.suffix.lower() != ".mp4" or not film.is_file():
                return None
            return film.read_bytes() if film.stat().st_size <= self.MOST else self._fit(film, float(made.get("seconds") or 0))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.info("VidBox did not make the film (%s): it is made here", exc)
            return None

    def _fit(self, film: Path, seconds: float) -> bytes:
        def command(ffmpeg: str, out: Path, rate: int, height: int) -> list[str]:
            return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(film), "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"scale=-2:'trunc(min(ih,{height})/2)*2',format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-maxrate", str(rate), "-bufsize", str(rate * 2), "-c:a", "aac", "-b:a", "128k", "-ac", "2",
                    "-map_metadata", "-1", "-movflags", "+faststart", "-f", "mp4", str(out)]
        return self._small(command, seconds)

    def make(self, folder: Path, take: dict[str, Any]) -> bytes:
        return self._small(lambda ffmpeg, out, rate, height: self.command(ffmpeg, folder, take, out, rate, height), float(take.get("durationMs") or 0) / 1000)

    def _small(self, command: Any, seconds: float) -> bytes:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise ValueError("ffmpeg is needed for this. Install it with: winget install ffmpeg")
        seconds, most = max(0.1, seconds), self.MOST
        with self._one, tempfile.TemporaryDirectory(prefix="pinelink-film-") as work:
            out = Path(work) / "film.mp4"
            for _ in range(3):
                rate, height = self.plan(seconds, most)
                done = subprocess.run(command(ffmpeg, out, rate, height), capture_output=True, timeout=3000,
                                      creationflags=0x08004000 if os.name == "nt" else 0)  # no window, and after everything else
                if done.returncode or not out.is_file():
                    log.warning("A recording did not become an MP4: %s", done.stderr.decode("utf-8", "replace")[-300:])
                    raise ValueError("This recording could not be made into an MP4")
                if out.stat().st_size <= self.MOST:
                    return out.read_bytes()
                most = int(most * self.MOST / out.stat().st_size * 0.95)
        raise ValueError("This recording is too long to fit into 20 MB")

    def of(self, page: str) -> tuple[str, bytes]:
        """(name, MP4) of the recording an entry was written down from."""
        status, about = self.spark.get("/notebook/stagefright/" + urllib.parse.quote(page, safe=""), timeout=15.0)
        if status != 200:
            raise ValueError("Spark does not know which recording this is")
        if str(about["pc"]).casefold() != socket.gethostname()[:100].casefold():
            raise ValueError(f"The recording is on {about['pc']}. Drag it from PineNote on that computer")
        return Path(about["video"]).stem[:120] + ".mp4", self.whole(about["key"]) or self.make(*self.find(about["key"]))


class ProgramServer:
    """One program's MCP server on this computer: started when it is needed, one JSON message per line."""

    def __init__(self, command: list[str], env: dict[str, str] | None = None):
        self._answers: dict[int, queue.Queue[dict[str, Any] | None]] = {}
        self._number, self._lock, self.used, self.recording = 0, threading.Lock(), time.monotonic(), False
        self._proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                      creationflags=0x08000000 if os.name == "nt" else 0)
        threading.Thread(target=self._read, name="pinelink-program", daemon=True).start()
        try:
            self.ask("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "PineLink", "version": "1"}}, 65)
            self._say({"method": "notifications/initialized"})
        except BaseException:
            self.close()
            raise

    @property
    def alive(self) -> bool:
        return self._proc.poll() is None

    @property
    def busy(self) -> bool:
        return bool(self._answers) or self.recording

    def _say(self, message: dict[str, Any]) -> None:
        with self._lock:
            assert self._proc.stdin is not None
            self._proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            self._proc.stdin.flush()

    def _read(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            try:
                message = json.loads(line)
                number = message.get("id")
            except (ValueError, AttributeError):
                continue  # something the program printed
            if "method" in message:  # it asks us something, for example whether we are still here
                if number is not None:
                    try:
                        self._say({"id": number, "result": {}} if message["method"] == "ping" else
                                  {"id": number, "error": {"code": -32601, "message": "Not available"}})
                    except OSError:
                        break
                continue
            waiting = self._answers.get(number)
            if waiting:
                waiting.put(message)
        for waiting in list(self._answers.values()):
            waiting.put(None)

    def ask(self, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        with self._lock:
            self._number += 1
            number = self._number
        waiting: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._answers[number] = waiting
        try:
            self._say({"id": number, "method": method, "params": params})
            if not self.alive:
                raise OSError("It has ended")
            message = waiting.get(timeout=timeout)
        except queue.Empty:
            try:
                self._say({"method": "notifications/cancelled", "params": {"requestId": number, "reason": "It took too long"}})
            except OSError:
                pass
            raise TimeoutError(f"no answer within {timeout:.0f} seconds") from None
        finally:
            self._answers.pop(number, None)
            self.used = time.monotonic()
        if message is None:
            raise OSError("It ended before it answered")
        if message.get("error"):
            raise ValueError(str((message["error"] or {}).get("message") or "It refused the command")[:400])
        return message.get("result") or {}

    def close(self) -> None:
        """Its input ends, which is how these servers are asked to stop."""
        try:
            assert self._proc.stdin is not None
            self._proc.stdin.close()
            self._proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self._proc.kill()


class Programs:
    """Lets Spark run the commands of programs on this computer: DocBox, vidBox, fBox and those named in the settings.

    PineLink asks Spark for work, so nothing here is open to the network. A program is offered as long as its server's
    file is there. "programs" in config.json adds others: {"id": "...", "name": "...", "command": ["...", "..."]}.
    """

    IDLE = 600.0
    MOST = 200_000

    def __init__(self, spark: Any, config: Any, idle: Any, kept: Path, roots: list[Path] | None = None, report: ComputerReport | None = None, models: Any = None):
        self.spark, self.config, self.idle, self.kept, self.report = spark, config, idle, kept, report
        self.models = models
        self.roots, self.boot = roots, uuid.uuid4().hex
        self._servers: dict[str, tuple[float, ProgramServer]] = {}
        self._locks: collections.defaultdict[str, threading.Lock] = collections.defaultdict(threading.Lock)

    def offered(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {"pinelink": {"name": "PineLink", "command": [], "window": False}} if self.report else {}
        if self.models:
            out["pinenote-models"] = {"name": "PineNote 3D models", "command": [], "window": False}
        node = shutil.which("node") or next((p for p in (r"C:\Program Files\nodejs\node.exe",) if Path(p).is_file()), None)
        roots = self.roots if self.roots is not None else [Path(f"{d}:/_tools") for d in "CDE"]
        for root in roots if node else ():
            fbox = root / "fBox/system/distribution/artifacts/win-unpacked"
            for key, name, script, more, window in (
                ("docbox", "DocBox", root / "docBox/system/scripts/docbox-mcp.mjs", [], False),
                ("vidbox", "vidBox", root / "vidBox/source/packages/mcp/dist/server.js", [], False),
                ("btok", "bTok", root / "btok/app/tools/btok-noca-mcp.mjs", [], False),
                ("btok-watcher", "bTok Watcher", root / "btok/app/tools/btok-screenshare-mcp.mjs", [], False),
                ("fbox", "fBox", fbox / "resources/fm1box/mcp-launcher.mjs", [fbox / "fbox.exe"], True),
            ):
                if key not in out and all(p.is_file() for p in (script, *more)):
                    out[key] = {"name": name, "command": [node, str(script), *map(str, more)], "window": window}
        for more in self.config.get("programs") or []:
            try:
                key, command = str(more["id"]), [str(c) for c in more["command"]]
                if re.match(r"^[a-z][a-z0-9-]{0,30}$", key) and command:
                    out[key] = {"name": str(more.get("name") or key)[:60], "command": command, "window": bool(more.get("window"))}
            except (KeyError, TypeError):
                log.warning("An entry of \"programs\" in config.json is not complete")
        return out

    @staticmethod
    def _version(command: list[str]) -> float:
        """Changes when the program is replaced: the newest file beside those it is started with."""
        newest = 0.0
        for part in command[1:] or command:
            try:
                path = Path(part)
                if path.is_file():
                    newest = max([newest, *(f.stat().st_mtime for f in path.parent.iterdir() if f.is_file())])
            except OSError:
                pass
        return newest

    def _server(self, key: str, about: dict[str, Any]) -> ProgramServer:
        with self._locks[key]:
            version, (had, server) = self._version(about["command"]), self._servers.get(key, (0.0, None))
            if server and server.alive and (had == version or server.busy):
                return server
            if server:
                server.close()
            server = ProgramServer(about["command"])
            self._servers[key] = version, server
            return server

    def tools(self, key: str, about: dict[str, Any], timeout: float) -> dict[str, Any]:
        """The program's commands. One that opens a window is only started for this when it was replaced."""
        if key == "pinenote-models" and self.models:
            return self.models.tools()
        if key == "pinelink" and self.report:
            return self.report.tools()
        if not about["window"]:
            return self._all(self._server(key, about), timeout)
        path, version = self.kept / f"{key}.json", self._version(about["command"])
        try:
            kept = json.loads(path.read_text("utf-8"))
            if kept["version"] == version:
                return {"tools": kept["tools"]}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        # fBox shows its window without taking the keyboard when it is told that nobody is using it.
        server = ProgramServer(about["command"], {**os.environ, "FM1BOX_E2E": "1"})
        try:
            found = self._all(server, timeout)
        finally:
            server.close()
        self.kept.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": version, **found}), "utf-8")
        return found

    @staticmethod
    def _all(server: ProgramServer, timeout: float) -> dict[str, Any]:
        tools, after = [], None
        for _ in range(50):
            page = server.ask("tools/list", {"cursor": after} if after else {}, timeout)
            tools += page.get("tools") or []
            after = page.get("nextCursor")
            if not after:
                break
        return {"tools": [{k: t[k] for k in ("name", "title", "description", "inputSchema") if t.get(k) is not None} for t in tools]}

    def call(self, key: str, about: dict[str, Any], params: dict[str, Any], timeout: float) -> dict[str, Any]:
        if key == "pinenote-models" and self.models:
            return self.models.call(params)
        if key == "pinelink" and self.report:
            return self.report.call(params)
        server = self._server(key, about)
        result = server.ask("tools/call", params, timeout)
        if not result.get("isError"):  # a recording lives in the program's server: it has to stay until the recording ends
            tool = str(params.get("name"))
            server.recording = True if tool.endswith("record_start") else False if tool.endswith("record_stop") else server.recording
        words = "\n".join(str(c["text"]) for c in result.get("content") or [] if isinstance(c, dict) and c.get("text"))
        if not words and result.get("structuredContent") is not None:
            words = json.dumps(result["structuredContent"], ensure_ascii=False)
        return {"content": [*([{"type": "text", "text": words[:self.MOST]}] if words else []), *self._pictures(result, words)], "isError": bool(result.get("isError"))}

    _PICTURE = re.compile(r"[A-Za-z]:[\\/][^\"'<>|*?\r\n]+?\.(?:png|jpe?g|webp|gif)\b", re.I)

    def _pictures(self, result: dict[str, Any], words: str) -> list[dict[str, Any]]:
        """Pictures in an answer, and those of this computer it only gave the path of."""
        found = [{"type": "image", "data": c["data"], "mimeType": str(c.get("mimeType") or "image/png")} for c in result.get("content") or []
                 if isinstance(c, dict) and c.get("type") == "image" and isinstance(c.get("data"), str)]
        for name in [] if found else dict.fromkeys(m.replace("\\\\", "\\") for m in self._PICTURE.findall(words)):
            path = Path(name)
            try:
                if path.is_file() and path.stat().st_size <= 8_000_000:
                    found.append({"type": "image", "data": base64.b64encode(path.read_bytes()).decode("ascii"), "mimeType": "image/png"})
            except OSError:
                pass
        kept, size = [], 0
        for one in found[:4]:
            size += len(one["data"])
            if size > 16_000_000:
                break
            kept.append(one)
        return kept

    def work(self, pc: str, job: dict[str, Any]) -> None:
        """Run what Spark asked for, and bring the answer back."""
        answer: dict[str, Any] = {"pc": pc, "job": job["job"]}
        about = self.offered().get(str(job.get("program")))
        name, timeout = (about or {}).get("name", "This program"), float(job.get("timeout") or 600)
        try:
            if not about:
                raise ValueError("It is not on this computer any more")
            answer["result"] = (self.tools(job["program"], about, timeout) if job.get("method") == "tools/list"
                                else self.call(job["program"], about, job.get("params") or {}, timeout))
        except Exception as exc:
            log.info("%s could not do it: %s", name, exc)
            answer["error"] = f"{name}: {exc}"[:500]
        for pause in (1, 3, 6, None):
            status = self.spark.post("/commands/programs/answer", answer, timeout=20.0)[0]
            if status not in (0, 502, 503, 504) or pause is None:
                break
            time.sleep(pause)

    def rest(self) -> None:
        """Servers nobody used for a while end. One with a window is the user's to close."""
        offered = self.offered()
        for key, (_, server) in list(self._servers.items()):
            if server.alive and not server.busy and not (offered.get(key) or {}).get("window") and time.monotonic() - server.used > self.IDLE:
                with self._locks[key]:
                    if not server.busy:
                        server.close()
                        self._servers.pop(key, None)

    def step(self) -> float:
        """Ask Spark for work once. Returns how long to wait before asking again."""
        pc, idle = _program_pc(), self.idle()
        status, job = self.spark.post("/commands/programs/poll", {
            "pc": pc, "pc_name": socket.gethostname()[:100], "boot": self.boot, "idle": idle if idle is not None else 1e9,
            "programs": [{"id": k, "name": v["name"]} for k, v in self.offered().items()]}, timeout=12.0)
        if status == 200 and job.get("job"):
            threading.Thread(target=self.work, args=(pc, job), name="pinelink-program-work", daemon=True).start()
        self.rest()
        return 0.0 if status == 200 else 5.0 if status in (0, 502, 503, 504) else 60.0

    def run(self, stop: threading.Event) -> None:
        stop.wait(3)
        while not stop.is_set():
            pause = 5.0
            try:
                if self.spark.configured:
                    pause = self.step()
            except Exception:
                log.exception("The commands of this computer's programs could not be offered")
            stop.wait(pause)


class ComputerReport:
    """What the programs on this computer take, what stands out, and what can be done about it.

    It only looks. Nothing is closed or changed until somebody chooses it in the window, and Windows' own parts
    and PineSpeak itself are never offered."""

    SYSTEM = frozenset("system registry idle csrss wininit winlogon services lsass lsaiso smss dwm svchost explorer fontdrvhost sihost taskhostw runtimebroker ctfmon "
                       "startmenuexperiencehost shellexperiencehost searchhost searchindexer textinputhost audiodg conhost dllhost wudfhost spoolsv msmpeng nissrv "
                       "securityhealthservice securityhealthsystray applicationframehost systemsettings memcompression lockapp secure logonui taskmgr".split())
    OURS = frozenset(("pinespeak", "pinelinktray", "pinelinkservice"))
    TOOL = {"name": "computer_report", "title": "Computer report", "inputSchema": {"type": "object", "properties": {}},
            "description": "Shows in a window of its own what the programs on this computer take, what stands out, and what can be done about it."}
    PAGES = {"storage": "ms-settings:storagesense", "startup": "ms-settings:startupapps", "tasks": "taskmgr.exe"}

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: tuple[float, float, float, dict[int, dict[str, Any]]] | None = None
        self._paths: dict[tuple[int, int], str] = {}
        self._gpu: tuple[float, list[dict[str, Any]]] = (0.0, [])
        self._busy: collections.deque[tuple[float, float]] = collections.deque(maxlen=60)
        self._asked = 0.0

    # -- looking
    @staticmethod
    def processes() -> dict[int, dict[str, Any]]:
        """Every process with its own memory and the processor time it has used, in one question to Windows."""
        size, got = 1 << 20, ctypes.c_ulong()
        while True:
            data = ctypes.create_string_buffer(size)
            said = ctypes.WinDLL("ntdll").NtQuerySystemInformation(5, data, size, ctypes.byref(got)) & 0xFFFFFFFF
            if said != 0xC0000004:  # too small
                break
            size = max(size * 2, got.value + 65536)
        if said:
            raise OSError(f"Windows did not list its programs ({said:#x})")
        out, at, base = {}, 0, ctypes.addressof(data)
        while True:
            step, _, private = struct.unpack_from("<IIq", data, at)
            made, user, kernel = struct.unpack_from("<qqq", data, at + 32)
            length = struct.unpack_from("<H", data, at + 56)[0]
            place = struct.unpack_from("<Q", data, at + 64)[0]
            pid, session = struct.unpack_from("<Q", data, at + 80)[0], struct.unpack_from("<I", data, at + 100)[0]
            if pid and base <= place < base + size:
                out[pid] = {"pid": pid, "exe": ctypes.wstring_at(place, length // 2), "memory": max(0, private), "time": (user + kernel) / 1e7, "made": made, "session": session}
            if not step:
                return out
            at += step

    @staticmethod
    def spent() -> tuple[float, float]:
        """Seconds the processors have been idle, and all of them."""
        idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        ctypes.WinDLL("kernel32").GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        return idle.value / 1e7, (kernel.value + user.value) / 1e7  # the kernel's time holds the idle time

    @staticmethod
    def memory() -> dict[str, int]:
        data = ctypes.create_string_buffer(struct.pack("<IIQQQQQQQ", 64, 0, 0, 0, 0, 0, 0, 0, 0), 64)
        ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(data)
        _, _, whole, free, limit, left, *_ = struct.unpack("<IIQQQQQQQ", data.raw)
        return {"total": whole, "used": whole - free, "promised": limit - left, "limit": limit}

    @staticmethod
    def drives() -> list[dict[str, Any]]:
        out, k32 = [], ctypes.WinDLL("kernel32")
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if k32.GetDriveTypeW(ctypes.c_wchar_p(letter + ":\\")) != 3:  # built in, not a stick or a network place that may sleep
                continue
            try:
                whole, _, free = shutil.disk_usage(letter + ":\\")
                out.append({"name": letter + ":", "total": whole, "free": free})
            except OSError:
                pass
        return out

    def graphics(self) -> list[dict[str, Any]]:
        if time.monotonic() - self._gpu[0] > 5 or not self._gpu[0]:
            cards, tool = [], shutil.which("nvidia-smi")
            try:
                said = subprocess.run([tool, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                      timeout=5, creationflags=0x08000000).stdout if tool else ""
                for line in said.splitlines():
                    name, *numbers = (part.strip() for part in line.split(","))
                    busy, used, whole, heat = (float(n) if re.fullmatch(r"[\d.]+", n) else None for n in numbers)
                    cards.append({"name": name, "busy": busy, "used": used and used * 1048576, "total": whole and whole * 1048576, "heat": heat})
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            self._gpu = time.monotonic(), cards
        return self._gpu[1]

    @staticmethod
    def windows() -> dict[int, list[tuple[int, bool]]]:
        """{process: its windows that can be seen or are minimized, and whether each has stopped answering}"""
        w, u32, out = ctypes.wintypes, ctypes.WinDLL("user32"), {}
        proc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for name in ("IsWindowVisible", "IsHungAppWindow", "GetWindowTextLengthW"):
            getattr(u32, name).argtypes = [w.HWND]
        u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]

        def one(hwnd, _):
            if u32.IsWindowVisible(hwnd) and u32.GetWindowTextLengthW(hwnd):
                pid = w.DWORD()
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                out.setdefault(pid.value, []).append((int(hwnd), bool(u32.IsHungAppWindow(hwnd))))
            return True
        u32.EnumWindows(proc(one), 0)
        return out

    def path(self, p: dict[str, Any]) -> str:
        key = (p["pid"], p["made"])
        if key not in self._paths:
            k32, w = ctypes.WinDLL("kernel32"), ctypes.wintypes
            k32.OpenProcess.restype, k32.CloseHandle.argtypes = w.HANDLE, [w.HANDLE]
            k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
            handle, text, n = k32.OpenProcess(0x1000, False, p["pid"]), ctypes.create_unicode_buffer(1024), w.DWORD(1024)
            if handle:
                if not k32.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(n)):
                    text.value = ""
                k32.CloseHandle(handle)
            self._paths[key] = text.value
        return self._paths[key]

    def _own(self, group: dict[str, Any]) -> bool:
        """Windows' own, PineSpeak's own, or this very process: left alone."""
        stem = group["key"].rsplit(".", 1)[0] if group["key"].endswith(".exe") else group["key"]
        return stem in self.SYSTEM or stem in self.OURS or os.getpid() in group["pids"] or not group["mine"]

    def groups(self) -> tuple[list[dict[str, Any]], float]:
        """The programs, the largest first, with the share of the whole computer's processors each of them takes."""
        def sample():
            idle, whole = self.spent()
            return time.monotonic(), idle, whole, self.processes()
        if self._last is None or time.monotonic() - self._last[0] > 30:
            self._last = sample()
            time.sleep(.6)
        now, before = sample(), self._last
        if now[0] - before[0] >= .5:
            self._last = now
        whole = max(.01, now[2] - before[2])
        busy = max(0.0, min(100.0, 100 * (1 - (now[1] - before[1]) / whole)))
        session = now[3].get(os.getpid(), {}).get("session")
        out: dict[str, dict[str, Any]] = {}
        for pid, p in now[3].items():
            was = before[3].get(pid)
            used = p["time"] - was["time"] if was and was["made"] == p["made"] else p["time"] if before[3] and p["time"] < whole else 0.0
            key = p["exe"].lower() or "system"
            g = out.setdefault(key, {"key": key, "name": "", "memory": 0, "busy": 0.0, "pids": [], "mine": False, "_big": -1, "_p": p})
            g["memory"] += p["memory"]
            g["busy"] += max(0.0, 100 * used / whole)
            g["pids"].append(pid)
            g["mine"] |= p["session"] == session
            if p["memory"] > g["_big"]:
                g["_big"], g["_p"] = p["memory"], p
        self._paths = {k: v for k, v in self._paths.items() if k[0] in now[3]}
        for g in out.values():
            path = self.path(g["_p"])
            g["name"] = (program_name(path) if path else "") or re.sub(r"\.exe$", "", g["_p"]["exe"], flags=re.I) or "System"
            del g["_big"], g["_p"]
        return sorted(out.values(), key=lambda g: -g["memory"]), busy

    def look(self) -> dict[str, Any]:
        with self._lock:
            programs, busy = self.groups()
            self._asked = time.monotonic()
            seen, memory, drives, cards = self.windows(), self.memory(), self.drives(), self.graphics()
            self._busy.append((time.monotonic(), busy))
            for g in programs:
                windows = [w for pid in g["pids"] for w in seen.get(pid, [])]
                g["windows"], g["stuck"] = len(windows), any(stuck for _, stuck in windows)
                own = self._own(g)
                g["kind"], g["can"] = "windows" if own else "program", [] if own else [*(["close"] if windows else []), "gentle", "normal"]
                g["count"] = len(g.pop("pids"))
                del g["mine"]
                g["busy"] = round(min(100.0, g["busy"]), 1)
            up = ctypes.WinDLL("kernel32")
            up.GetTickCount64.restype = ctypes.c_ulonglong
            seconds = up.GetTickCount64() / 1000
            recent = [b for at, b in self._busy if time.monotonic() - at < 15]
            return {"at": time.time(), "computer": socket.gethostname(), "cores": os.cpu_count(), "busy": round(busy, 1), "memory": memory, "drives": drives, "graphics": cards, "up": seconds,
                    "programs": programs, "findings": self.findings(programs, memory, drives, cards, sum(recent) / len(recent), seconds)}

    @staticmethod
    def findings(programs, memory, drives, cards, busy, up) -> list[dict[str, Any]]:
        """What stands out, the most pressing first. Each says why, and what can be chosen."""
        gb = lambda n: f"{n / 1073741824:.1f} GB"
        out: list[dict[str, Any]] = []
        add = lambda level, title, text, options=(), about=None: out.append({"level": level, "title": title, "text": text, "options": list(options), "program": about})
        choose = lambda g: [{"do": d, "program": g["key"]} for d in g["can"] if d in ("close", "gentle")]
        for g in programs:
            if g["stuck"]:
                add("high", f"{g['name']} does not answer", "Windows has had no answer from its window for some seconds. It may still be working; closing it can lose what was not saved.",
                    [o for o in choose(g) if o["do"] == "close"], g["key"])
        share = memory["used"] / max(1, memory["total"])
        theirs = [g for g in programs if g["can"]]
        if share > .85:
            most = theirs[:3]
            add("high" if share > .93 else "middle", f"Memory is {share:.0%} full", "Windows then uses the drive instead, and everything gets slower. " + (
                "Most is used by " + ", ".join(f"{g['name']} ({gb(g['memory'])})" for g in most) + "." if most else ""), [o for g in most for o in choose(g) if o["do"] == "close"])
        elif memory["promised"] / max(1, memory["limit"]) > .9:
            add("middle", "Little memory can still be promised", f"Programs have reserved {gb(memory['promised'])} of {gb(memory['limit'])}. Past that, programs stop with an error. Closing the largest one helps.",
                [o for g in theirs[:1] for o in choose(g) if o["do"] == "close"])
        if busy > 85:
            top = max(programs, key=lambda g: g["busy"])
            add("middle", f"The processor is {busy:.0f}% busy", f"{top['name']} takes the largest part: {top['busy']:.0f}%. With a lower priority, other programs go first.", [o for o in choose(top) if o["do"] == "gentle"], top["key"])
        else:
            for g in sorted(theirs, key=lambda g: -g["busy"])[:2]:
                if g["busy"] > 30:
                    add("low", f"{g['name']} takes {g['busy']:.0f}% of the processor", "That is right when it is making something. If it is not, a lower priority lets other programs go first.", [o for o in choose(g) if o["do"] == "gentle"], g["key"])
        for g in theirs[:3] if share <= .85 else ():
            if g["memory"] > .25 * memory["total"]:
                add("low", f"{g['name']} uses {gb(g['memory'])} of memory", "There is still room for it now.", [o for o in choose(g) if o["do"] == "close"], g["key"])
        for d in drives:
            part = d["free"] / max(1, d["total"])
            if part < .1 and d["free"] < 100 * 1073741824:
                add("high" if d["free"] < 10 * 1073741824 else "middle", f"Drive {d['name']} is almost full", f"{gb(d['free'])} of {gb(d['total'])} is free. Windows' storage page shows what takes the room.", [{"do": "open", "what": "storage"}])
        for c in cards:
            if c["total"] and c["used"] and c["used"] / c["total"] > .92:
                add("middle", f"The memory of {c['name']} is {c['used'] / c['total']:.0%} full", f"{gb(c['used'])} of {gb(c['total'])}. Games and AI models then get slower or do not start.", [{"do": "open", "what": "tasks"}])
            if c["heat"] and c["heat"] >= 85:
                add("middle", f"{c['name']} is {c['heat']:.0f} \u00b0C", "It slows itself down to stay below its limit. Check that air can reach it.")
        if up > 14 * 86400:
            add("low", f"Windows has been on for {up / 86400:.0f} days", "A restart gives back memory that programs did not return, and finishes waiting updates.")
        return sorted(out, key=lambda f: ("high", "middle", "low").index(f["level"]))

    # -- doing, only when it was chosen
    def do(self, asked: dict[str, Any]) -> dict[str, Any]:
        what = asked.get("do")
        if what == "open":
            page = self.PAGES.get(str(asked.get("what")))
            if not page:
                raise ValueError("That cannot be opened")
            os.startfile(page)
            return {"said": "Opened"}
        with self._lock:
            group = next((g for g in self.groups()[0] if g["key"] == str(asked.get("program")).lower()), None)
        if group is None:
            raise ValueError("That program is not running any more")
        if self._own(group):  # asked again here: a page could have been open for a long time
            raise ValueError("Windows needs this, so it is left alone")
        if what == "close":
            if asked.get("sure") is not True:
                raise ValueError("Confirm it first")
            seen = self.windows()
            hwnds = [hwnd for pid in group["pids"] for hwnd, _ in seen.get(pid, [])]
            if not hwnds:
                raise ValueError(f"{group['name']} has no window that can be closed")
            for hwnd in hwnds:
                self._close(hwnd)
            log.info("Computer report: asked %s to close", group["key"])
            return {"said": f"{group['name']} was asked to close. If something is not saved, it asks you."}
        if what in ("gentle", "normal"):
            done = sum(self._priority(pid, 0x4000 if what == "gentle" else 0x20) for pid in group["pids"])
            if not done:
                raise ValueError(f"Windows does not let PineLink change {group['name']}")
            log.info("Computer report: %s now has %s priority", group["key"], what)
            return {"said": f"{group['name']} now lets other programs go first" if what == "gentle" else f"{group['name']} has its normal priority again"}
        raise ValueError("That cannot be done here")

    @staticmethod
    def _close(hwnd: int) -> None:
        u32 = ctypes.WinDLL("user32")
        u32.PostMessageW.argtypes = [ctypes.wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        u32.PostMessageW(hwnd, 0x0010, 0, 0)  # the same as its own X

    @staticmethod
    def _priority(pid: int, to: int) -> bool:
        k32, w = ctypes.WinDLL("kernel32"), ctypes.wintypes
        k32.OpenProcess.restype, k32.CloseHandle.argtypes, k32.SetPriorityClass.argtypes = w.HANDLE, [w.HANDLE], [w.HANDLE, w.DWORD]
        handle = k32.OpenProcess(0x0200, False, pid)
        if not handle:
            return False
        try:
            return bool(k32.SetPriorityClass(handle, to))
        finally:
            k32.CloseHandle(handle)

    # -- as a command that can be spoken
    def show(self) -> None:
        program = Path(__file__).resolve().parent / "window" / "PineSpeak.exe"
        if not program.is_file():
            raise ValueError("PineSpeak's window is not installed on this computer")
        subprocess.Popen([str(program), "--report"], cwd=str(program.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x00000208)

    def tools(self) -> dict[str, Any]:
        return {"tools": [self.TOOL]}

    def call(self, params: dict[str, Any]) -> dict[str, Any]:
        if params.get("name") != self.TOOL["name"]:
            raise ValueError("PineLink has no such command")
        self.show()
        r = self.look()
        found = [f["title"] for f in r["findings"]]
        words = f"The report is open on {r['computer']}. Memory {r['memory']['used'] / r['memory']['total']:.0%}, processor {r['busy']:.0f}%. " + (". ".join(found) + "." if found else "Nothing stands out.")
        return {"content": [{"type": "text", "text": words}], "isError": False}


def _program_pc() -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", socket.gethostname())[:80] or "pc"


class BoardSender:
    """Puts what was right-clicked in PineShare and tells the tray how it is going."""

    TOGETHER = 0.7  # Windows starts one program per chosen file; those that arrive together are one entry
    MOST = 20000

    def __init__(self, spark: Any, publish: Any, wake: Any = lambda: None):
        self.spark, self.publish, self.wake = spark, publish, wake
        self._lock, self._waiting, self._timer = threading.Lock(), [], None

    def paths(self, paths: list[str]) -> None:
        with self._lock:
            self._waiting += [Path(p) for p in paths]
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(self.TOGETHER, self._flush)
            self._timer.daemon = True
            self._timer.start()

    def _flush(self) -> None:
        with self._lock:
            paths, self._waiting, self._timer = list(dict.fromkeys(self._waiting)), [], None
        if paths:
            self._job(paths[0].name if len(paths) == 1 else f"{len(paths)} items", lambda key: self._files(key, paths))

    def words(self, asked: dict[str, Any]) -> None:
        def text(name: str, most: int = 2_000_000) -> str:
            return str(asked.get(name) or "").strip()[:most]
        said, url, title = text("text"), text("url", 8000), text("title", 200)
        if not url and re.fullmatch(r"https?://\S+", said):
            url = said
        if not said and not url:
            raise ValueError("There is nothing to send")
        if url:
            if not re.match(r"https?://", url, re.I):
                raise ValueError("Only web links can be sent as links")
            title = title or re.sub(r"^https?://(www\.)?", "", url)[:120]
            page = f'<p><a href="{html.escape(url)}">{html.escape(url)}</a></p>'
        else:
            page = self.paragraphs(said)
        page += self.source(asked)
        self._job(title or said[:60], lambda key: self._page(page, title))

    @staticmethod
    def paragraphs(text: str) -> str:
        return "".join("<p>" + html.escape(p).replace("\n", "<br>") + "</p>" for p in re.split(r"\n{2,}", text.replace("\r", "")) if p.strip())

    @staticmethod
    def source(asked: dict[str, Any]) -> str:
        url = str(asked.get("from") or "")
        if not re.match(r"https?://", url, re.I):
            return ""
        return f'<p>From <a href="{html.escape(url[:8000])}">{html.escape(str(asked.get("from_title") or url)[:200])}</a></p>'

    def file(self, body: Any, length: int, name: str, asked: dict[str, Any]) -> dict[str, Any]:
        """One file as it arrives from the browser."""
        key = uuid.uuid4().hex
        self.publish("send.started", {"key": key, "label": name})
        try:
            page = self._upload(body, length, name)
            source = self.source(asked)
            if source:
                page = self._post("/notebook/pages/" + urllib.parse.quote(page["id"]), {"page": source})
        except Exception as exc:
            self.publish("send.failed", {"key": key, "error": str(exc)[:300]})
            raise
        self.wake()
        self.publish("send.done", {"key": key, "id": page["id"], "title": page["title"]})
        return page

    def details(self, asked: dict[str, Any]) -> dict[str, Any]:
        """What was filled in afterwards: a title, tags, a note, and whether it is an idea."""
        page_id = str(asked.get("id"))
        if not re.fullmatch(r"note:[A-Za-z0-9_-]{1,80}", page_id):
            raise ValueError("Unknown page")
        route = "/notebook/pages/" + urllib.parse.quote(page_id)
        st, page = self.spark.get(route, timeout=8.0)
        if st != 200:
            raise RuntimeError("Spark did not find that entry")
        change: dict[str, Any] = {}
        if str(asked.get("title") or "").strip():
            change["title"] = str(asked["title"]).strip()[:200]
        tags = [t.strip() for t in str(asked.get("tags") or "").split(",") if t.strip()]
        if tags:
            change["tags"] = list(dict.fromkeys([*page["tags"], *tags]))[:60]
        if asked.get("idea"):
            change["idea"] = True
        if str(asked.get("note") or "").strip():
            change["page"] = (page["page"] or "") + self.paragraphs(str(asked["note"])[:200_000])
        return self._post(route, change) if change else page

    # -- the work -----------------------------------------------------------
    def _job(self, label: str, work: Any) -> None:
        key = uuid.uuid4().hex

        def run() -> None:
            self.publish("send.started", {"key": key, "label": label})
            try:
                page = work(key)
                self.wake()
                self.publish("send.done", {"key": key, "id": page["id"], "title": page["title"], "missed": page.get("missed", 0)})
            except Exception as exc:
                log.warning("Send to Pine failed: %s", type(exc).__name__)
                self.publish("send.failed", {"key": key, "error": str(exc)[:300]})
        threading.Thread(target=run, daemon=True, name="pinelink-send").start()

    def _post(self, route: str, body: dict[str, Any]) -> dict[str, Any]:
        st, answer = self.spark.post(route, body, timeout=30.0)
        if st != 200:
            raise RuntimeError(self._why(st, answer))
        return answer

    @staticmethod
    def _why(status: int, answer: Any) -> str:
        if status in (404, 405, 422):
            return "Spark is not on the version with PineShare yet"
        why = answer.get("detail") if isinstance(answer, dict) else None
        return why if isinstance(why, str) else f"Spark answered {status}"

    def _page(self, page: str, title: str) -> dict[str, Any]:
        return self._post("/notebook/pages", {"page": page, "title": title or None, "board": True})

    def _upload(self, body: Any, length: int, name: str, page: str | None = None, folder: str = "") -> dict[str, Any]:
        query = {"name": name[-400:], **({"page": page} if page else {}), **({"folder": folder} if folder else {})}
        try:
            resp = self.spark.stream("POST", "/notebook/board?" + urllib.parse.urlencode(query), body,
                                     {"Content-Length": str(length), "Content-Type": "application/octet-stream"}, timeout=120.0)
        except (http.client.HTTPException, OSError) as exc:
            raise RuntimeError("Spark did not take the file: it is not answering, or the file cannot be read") from exc
        try:
            answer = json.loads(resp.read() or b"{}")
        except (ValueError, http.client.HTTPException, OSError):
            answer = {}
        finally:
            resp.connection.close()
        if resp.status != 200:
            raise RuntimeError(self._why(resp.status, answer))
        return answer

    def _files(self, key: str, paths: list[Path]) -> dict[str, Any]:
        found = []  # (file, its folder on the page)
        for path in paths:
            if path.is_dir():
                if path.parent == path:
                    raise ValueError("A whole drive cannot be sent. Choose folders in it.")
                for at, folders, files in os.walk(path):
                    folders[:] = [f for f in folders if not os.path.islink(os.path.join(at, f)) and not getattr(os.path, "isjunction", lambda p: False)(os.path.join(at, f))]
                    inside = Path(at).relative_to(path).parts
                    found += [(Path(at, f), "/".join((path.name, *inside))) for f in files]
                    if len(found) > self.MOST:
                        raise ValueError("That folder holds more than 20,000 files. Zip it first.")
            elif path.is_file():
                found.append((path, ""))
        if not found:
            raise ValueError("There is nothing in it to send")
        if len(found) == 1 and found[0][0].suffix.lower() == ".url":  # a saved web link is a link
            link = re.search(r"(?mi)^URL=(https?://\S+)", found[0][0].read_text(encoding="utf-8", errors="replace"))
            if link:
                return self._page(f'<p><a href="{html.escape(link[1])}">{html.escape(link[1])}</a></p>', found[0][0].stem)
        total = sum(f.stat().st_size for f, _ in found if f.exists()) or 1
        sent, last, page, missed, why = 0, 0.0, None, 0, None
        for file, folder in found:
            try:
                size = file.stat().st_size
                with file.open("rb") as body:
                    def parts():
                        nonlocal sent, last
                        left = size
                        while left > 0:
                            part = body.read(min(left, 1 << 20))
                            if not part:
                                raise OSError("the file became shorter while it was read")
                            left -= len(part)
                            yield part
                            sent += len(part)
                            if time.monotonic() - last > .25:
                                last = time.monotonic()
                                self.publish("send.progress", {"key": key, "part": min(1.0, sent / total)})
                    page = self._upload(parts(), size, file.name, page and page["id"], folder)
            except (OSError, RuntimeError) as exc:
                missed, why = missed + 1, exc
                if page is None and missed >= 3:
                    break
        if page is None:
            raise why
        return {**page, "missed": missed}


class PineLinkService:
    def __init__(self, script_dir: Path, config: dict[str, Any]):
        self.script_dir = script_dir
        self.config = config
        self.client_instance = load_client_instance()
        self.started_at = time.time()
        self.spark = SparkClient(
            config.get("spark_url", ""),
            config.get("api_key", ""),
            config.get("api_prefix", "/api/pinespeak"),
        )
        self.win32 = Win32Bridge(script_dir)
        self.asr = LocalAsrManager(script_dir, config)
        self.events = EventHub()
        self._stop = threading.Event()

        # PineBox Desktop handoff state
        self._state_lock = threading.Lock()
        self.pinebox_heartbeat_at: float = 0.0
        self.pinebox_active: bool = False
        self.pinebox_busy: bool = False
        self.pinebox_client_instance: str | None = None

        # Standalone Live Link state (active when PineBox is closed)
        self.standalone_enabled: bool = bool(config.get("standalone_live_link", True))
        self.lease_id: str | None = None
        self.lease_cursor: int = 0
        self.lease_state: str = "idle"
        self.lease_busy: bool = False
        self.last_heartbeat_at: float = 0.0
        self.last_claim_at: float = 0.0
        self.last_transcript: dict[str, Any] | None = None
        self.user_was_idle: bool = False
        self.transferred_away_at: float = 0.0

        # Real-Time RTC Stream state (0ms post-speech BLE wait!)
        self.rtc_lease_id: str | None = None
        self.rtc_state: str = "idle"
        self.rtc_error: str | None = None
        self.rtc_cursor: int = 0
        self.rtc_silence: float = float(config.get("rtc_silence_seconds", 0.9))
        self.auto_walkup_rtc: bool = bool(config.get("auto_walkup_rtc", False))
        self.rtc_idle_pause_seconds: float = max(15.0, float(config.get("rtc_idle_pause_seconds", 45.0)))
        self._rtc_auto_started: bool = False
        self._rtc_manual_pause_until: float = 0.0
        self._rtc_retry_after: float = 0.0
        self._rtc_stop_ev = threading.Event()
        self._rtc_thread: threading.Thread | None = None

        # Optional Direct Local PC Bluetooth LE bridge
        self.local_ble = self._init_local_ble()
        self.library_backup = self._init_library_backup()
        self.exports = AppFetcher(self.spark, self._show_in_explorer)
        self.stagefright = StageFrightWords(self.spark, _localappdata_dir() / "vidBox" / "pinenote-outbox")
        self.films = Films(self.spark, _appdata_dir() / "videoboard" / "stagefright-last-config.json", Path.home() / "Videos" / "vidBox" / "Stagefright", _appdata_dir() / "videoboard" / "control-api.json")
        self.report = ComputerReport() if self.win32.is_win else None
        self.sender = BoardSender(self.spark, self.events.publish, lambda: self.library_backup and self.library_backup.wake.set())
        self.models = self._init_models()
        self.programs = Programs(self.spark, self.config, self.win32.idle_seconds, pinelink_data_dir() / "programs", report=self.report, models=self.models)
        try:
            write_extension(pinelink_data_dir() / "send-to-pine")
        except OSError as exc:
            log.warning("The browser extension could not be written: %s", exc)
        # Speaking into the pendant or Nabu is not for the people in a call.
        self.stand_in = StandIn(config.get("stand_in"), self._start_voice)
        self.stand_in.show = self._show_playing
        if self.win32.is_win:
            self.stand_in.opened = natural_sound
        self._next_font: dict[str, str] | None = None
        self._nabu_here = False
        self._active_pc_checked_at = 0.0
        self._notebook_ready = False
        self._notebook_session_lock = threading.Lock()
        self.snapshots = Snapshots(
            config.get("screenshot") is True and self.win32.is_win, config.get("screenshot_then"),
            self._spoken, self._keep_screenshot, self._draw_on_screenshot,
            # A question to Nabu is not a prompt, and a dictation is for one computer.
            lambda source: source != "nabu" or self.nabu_mode == "dictation" and self._nabu_here)
        self.snapshots.when = config.get("screenshot_when") if config.get("screenshot_when") in Snapshots.WHEN else "start"
        self.snapshots.presses = self._presses
        self.snapshots.area = clean_area(config.get("screenshot_area")) if self.win32.is_win else None
        self.anxiety = AnxietySound(pinelink_data_dir() / "anxiety", config.get("anxiety"), self._pendant_now, self.stand_in.cue, self._room_for_anxiety, self._expect_music, self.spark)
        self.stand_in.anxiety = self.anxiety
        self._anxious = False
        self.other_sounds = CaptureMute(pinelink_data_dir() / "programs-muted.json", False, kind=OtherSounds)
        self.audible = Audible(pinelink_data_dir() / "anxiety-volume.json")
        self.every_program = EveryProgram(self.stand_in, pinelink_data_dir() / "microphone-before.json")
        self.mic_mute = CaptureMute(pinelink_data_dir() / "microphones-muted.json", config.get("mute_microphone") is not False,
                                    kind=lambda: StandInMicrophones(self.stand_in), partner=Together(self.stand_in, self.snapshots, self.anxiety))
        self.capture_mute = CaptureMute(
            pinelink_data_dir() / "speakers-muted.json", config.get("mute_while_recording") is True, partner=self.mic_mute)
        # Talkback is heard on the very speakers that would go quiet.
        self.capture_mute.unless = lambda: self.stand_in.talks_back or self._anxious
        self._mute_thread: threading.Thread | None = None
        self._every_thread: threading.Thread | None = None

        # Native 0ms Tray Clipboard History overlay clients & gesture watcher
        self._overlay_clients: int = 0
        self._gesture_cursor: int | None = None
        self._gesture_boot_id: str | None = None
        self._seen_gestures: set[str] = set()
        self._last_gesture_at: float = 0.0
        self._last_gesture_sync_at: float = 0.0

        # Nabu Voice PE triple-press dictation mode & active-PC delivery loop
        self.nabu_mode: str = "assistant"
        self._ext_dictation_cursor: int = 0
        self._nabu_activity_seq: int | None = None
        self._seen_ext_ids: set[str] = set()
        self._programs_shown: set[tuple[str, str]] = set()
        self._people: dict[str, dict[str, Any]] = {}  # name: their picture, and when it was last looked for
        self._speaking_to: str | None = None

        self._threads: list[threading.Thread] = []

    def _init_models(self):
        """3D assets live on Spark; OS and Blender clipboards belong to this PC."""
        import importlib.util
        path = self.script_dir / "blender_assets.py"
        if not path.is_file():
            return None
        spec = importlib.util.spec_from_file_location("pinelink_blender_assets", str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.ModelBridge(self.spark, self.config, pinelink_data_dir() / "models", self._files_to_clipboard, self.sender.paths)

    def _init_library_backup(self):
        if not self.config.get("backup_dir"):
            return None
        try:
            import importlib.util
            path = self.script_dir / "library_backup.py"
            spec = importlib.util.spec_from_file_location("pinelink_library_backup", str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.LibraryBackup(self.spark, self.config["backup_dir"], pinelink_data_dir() / "backup", log)
        except Exception as exc:
            log.error("Library backup could not start: %s", exc)
            return None

    def _report_history_use(self, history_id: str, mode: str) -> None:
        if history_id.startswith("recording:"):
            threading.Thread(target=self.spark.post, daemon=True, args=(
                "/profiler/delivery", {"session_id": history_id[10:], "delivery_mode": mode}, 5.0)).start()

    def _init_local_ble(self):
        try:
            import importlib.util
            mod_path = self.script_dir / "local_ble.py"
            if mod_path.is_file():
                spec = importlib.util.spec_from_file_location("pinelink_local_ble", str(mod_path))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    return mod.LocalBleBridge(on_phrase=self._on_local_ble_phrase)
        except Exception as exc:
            log.debug("LocalBleBridge unavailable: %s", exc)
        return None

    def name_window(self, body: Any) -> None:
        """Pine Box Desktop reports a delivery right after it pastes: say in full which window that was."""
        if not isinstance(body, dict) or not body.get("client_name"):
            return
        front, said = self.win32.foreground_info(), str(body.get("target_app") or "")
        same = not said or str(front.get("title") or "").strip().startswith(said)
        name = window_name(front if same else {"title": said})
        if name:
            body["target_app"] = name
            if same:
                self.show_program(front, name)
                self.show_person(front, name)

    def _went_to(self, front: dict[str, Any]) -> str | None:
        """The name of the window words went to. Its program's icon is added to the library on the side."""
        name = window_name(front) or None
        if name:
            self.show_program(front, name)
            self.show_person(front, name)
        return name

    # ---- who the words are for
    LOOK_AGAIN, LOOK_SOON = 86400.0, 60.0  # seconds until a picture is taken anew, or looked for again when there was none

    def _meet(self, front: dict[str, Any] | None = None) -> None:
        """Somebody began to speak: the bubble says to whom, with their picture as soon as there is one."""
        try:  # whatever goes wrong here, the recording goes on as it is
            front = front or self.win32.foreground_info()
            title = window_name(front)
            person = person_in(title)
            name = person[1] if person else None
            if name != self._speaking_to:
                self._speaking_to = name
                self._tell_person(person)
            if person:
                self.show_person(front, title)
        except Exception as exc:
            log.debug("Who this is for is not known: %s", type(exc).__name__)

    def _tell_person(self, person: tuple[str, str] | None) -> None:
        self.events.publish("voice.person", {"name": person[1], "app": person[0], "icon": (self._people.get(person[1]) or {}).get("icon")} if person else {"name": ""})

    def show_person(self, front: dict[str, Any], title: str) -> None:
        """Cut the picture of the person out of the chat window and give it to the library, about once a day."""
        person = person_in(title)
        if not person or not front.get("hwnd"):
            return
        app, name = person
        known = self._people.setdefault(name, {"icon": None, "next": 0.0})
        now = time.monotonic()
        if now < known["next"]:
            return
        known["next"] = now + self.LOOK_SOON

        def look() -> None:
            try:
                if not known["icon"]:  # taken on another day, or by the other computer
                    status, got = self.spark.get("/notebook/people", timeout=5.0)
                    known["icon"] = (got.get("items") or {}).get(name) if status == 200 and isinstance(got, dict) else None
                    if known["icon"] and self._speaking_to == name:
                        self._tell_person(person)
                png = None
                for wait in (0.0, 0.8, 1.5):  # a program may only begin to say what it shows when it is asked
                    time.sleep(wait)
                    png = self._portrait(int(front["hwnd"]), title, name)
                    if png:
                        break
                if not png:
                    return
                icon = base64.b64encode(png).decode()
                if self.spark.post("/notebook/people", {"window": title, "icon": icon}, timeout=8.0)[0] == 200:
                    known["next"] = time.monotonic() + self.LOOK_AGAIN
                fresh, known["icon"] = icon != known["icon"], icon
                if fresh and self._speaking_to == name:
                    self._tell_person(person)
            except Exception as exc:
                log.debug("No picture of who this is for: %s", type(exc).__name__)

        threading.Thread(target=look, daemon=True).start()

    def _portrait(self, window: int, title: str, name: str) -> bytes | None:
        u32, r = ctypes.WinDLL("user32"), ctypes.wintypes.RECT()
        _whole_pixels(u32)
        u32.GetWindowRect.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
        if not u32.GetWindowRect(window, ctypes.byref(r)):
            return None
        title_now = ctypes.create_unicode_buffer(512)
        for spot in portraits_of(name, self.win32.pictures_in(window), r.top)[:5]:
            _, _, wide, high, raw = grab_window({"hwnd": window, **{k: spot[k] for k in ("left", "top", "width", "height")}})
            u32.GetWindowTextW(ctypes.wintypes.HWND(window), title_now, 512)
            if (person_in(title_now.value) or ("", ""))[1] != name:  # another chat was opened meanwhile
                return None
            clean = round_picture(wide, high, raw, bool(_STATUS.search(str(spot.get("name") or ""))))
            if clean:
                return screen_png(wide, high, clean)
        return None

    def meet_open_chats(self) -> None:
        """Whoever has a chat open gets their picture without waiting until something is said to them."""
        def look() -> None:
            try:
                for one in open_windows():
                    if person_in(one["title"]):
                        self.show_person(one, one["title"])
            except Exception as exc:
                log.debug("The open chats could not be looked at: %s", type(exc).__name__)

        if os.name == "nt":
            threading.Thread(target=look, daemon=True).start()

    def show_program(self, front: dict[str, Any], name: str) -> None:
        """Give the library the icon of a program, once for each program while PineLink runs."""
        exe = str(front.get("exe") or "")
        key = (exe.lower(), re.split(r" [-\u2013\u2014] ", name)[-1])
        if key in self._programs_shown or not front.get("pid") or not shows_itself(exe, name):
            return
        self._programs_shown.add(key)

        def send() -> None:
            try:
                png = program_icon(self.win32._program(int(front["pid"]), whole=True))
                if png and self.spark.post("/notebook/programs", {"window": name, "icon": base64.b64encode(png).decode()}, timeout=8.0)[0] != 200:
                    self._programs_shown.discard(key)  # try again with the next words
            except Exception as exc:
                log.debug("No icon for %s: %s", exe, exc)

        threading.Thread(target=send, daemon=True).start()

    def _on_local_ble_phrase(self, phrase: dict[str, Any]) -> None:
        """Handle a speech phrase streamed directly over local Windows PC BLE."""
        wav = phrase.get("wav_bytes")
        if not wav:
            return
        seg_id = str(phrase.get("segment_id") or "")
        out = self.asr.transcribe_bytes(wav)
        if not out.get("ok"):
            return
        text = format_dialogue(str(out.get("text") or ""))
        if not text:
            return
        fg = self.win32.foreground_info()
        t0 = time.perf_counter()
        probe = self.win32.probe_paste_target()
        probe_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        paste_ms = 0.0
        delivery = "local_ble_clipboard"
        if probe.get("ok") and probe.get("editable") and probe.get("target"):
            tp = time.perf_counter()
            res = self.win32._helper_request({"op": "paste", "target": probe["target"], "text": text + " "}, timeout=8.0)
            paste_ms = round((time.perf_counter() - tp) * 1000.0, 1)
            if res.get("ok"):
                delivery = "local_ble_inserted"
            else:
                self.win32.set_clipboard(text)
        else:
            self.win32.set_clipboard(text)
        self.last_transcript = {
            "at": time.time(),
            "session_id": seg_id,
            "text": text,
            "delivery": delivery,
            "probe_ms": probe_ms,
            "paste_ms": paste_ms,
        }
        self.events.publish("transcript.final", self.last_transcript)
        self.events.publish("profiler.update", {"session_id": seg_id, "delivery": delivery})

    @property
    def effective_client_instance(self) -> str:
        with self._state_lock:
            return self.pinebox_client_instance or self.client_instance

    @property
    def pinebox_connected(self) -> bool:
        with self._state_lock:
            return (time.time() - self.pinebox_heartbeat_at) < 25.0

    def note_pinebox_heartbeat(self, data: dict[str, Any]) -> dict[str, Any]:
        cid = data.get("client_instance")
        yield_lease = None
        with self._state_lock:
            self.pinebox_heartbeat_at = time.time()
            self.pinebox_active = bool(data.get("active", True))
            self.pinebox_busy = bool(data.get("busy", False))
            if isinstance(cid, str) and re.fullmatch(r"[A-Za-z0-9_-]{16,128}", cid):
                self.pinebox_client_instance = cid
            if self.lease_id:
                yield_lease = self.lease_id
                self.lease_id = None
                self.lease_state = "delegated_to_pinebox"
                self.lease_busy = False
        if yield_lease:
            # Cleanly yield standalone lease so PineBox can own Live Link UI
            self.spark.post(f"/button-link/{yield_lease}/stop", {"keep_wanted": True}, timeout=3.0)
            self.events.publish("status", {"mode": "delegated_to_pinebox"})
        return {
            "ok": True,
            "service": SERVICE_NAME,
            "asr_ready": self.asr.ready,
            "model": self.asr.model,
            "ms_per_audio_sec": self.asr.ms_per_audio_sec,
            "native_history_overlay": self.native_overlay_active,
        }

    @property
    def native_overlay_active(self) -> bool:
        with self._state_lock:
            return self._overlay_clients > 0

    def register_overlay_client(self, delta: int) -> None:
        with self._state_lock:
            self._overlay_clients = max(0, self._overlay_clients + delta)

    def auto_join_pc_wifi(self, preferred_ssid: str | None = None, force_rejoin: bool = False) -> dict[str, Any]:
        """1-click seamless Clip Wi-Fi link using this PC's active/saved 5 GHz Windows Wi-Fi profile.

        Never logs, persists, or returns the Wi-Fi passphrase — forwards it in memory only
        directly to Clip flash via Spark's /wifi/join endpoint.
        """
        if not self.spark.configured:
            return {"ok": False, "error": "spark_not_configured"}
        pc_info = self.win32.pc_wifi_info()
        profiles = list(pc_info.get("profiles") or [])
        conn_ssid = pc_info.get("connected_ssid")
        conn_band = str(pc_info.get("band") or "")
        conn_auth = str(pc_info.get("authentication") or "")
        req_ssid = (preferred_ssid or "").strip() or None

        # 1. Check current Clip Wi-Fi status first
        st_w, cur = self.spark.get("/wifi/status", timeout=8.0)
        if st_w == 200 and isinstance(cur, dict) and cur.get("ok"):
            cur_ssid = str(cur.get("ssid") or "").strip()
            # Never leave Wi-Fi stuck ON blocking recording! If Wi-Fi is currently up,
            # turn it OFF immediately back to IDLE (credentials remain saved in Clip flash).
            if cur.get("sta_up") and not force_rejoin and not req_ssid:
                self.spark.post("/wifi/off", {}, timeout=15.0)
                out = {
                    "ok": True,
                    "turned_off_for_recording": True,
                    "ssid": cur_ssid,
                    "sta_ip": cur.get("sta_ip"),
                    "sta_up": False,
                    "auto_sync": False,
                    "router_configured": bool(cur.get("router_configured")),
                }
                self.events.publish("wifi.status", out)
                return out
            if cur.get("router_configured") and cur_ssid and not force_rejoin and (
                (req_ssid and cur_ssid == req_ssid)
                or (not req_ssid and (not conn_ssid or cur_ssid == conn_ssid or cur_ssid in profiles))
            ):
                # Already linked & safely idle (Wi-Fi OFF) for on-demand burst sync!
                out = {
                    "ok": True,
                    "already_configured": True,
                    "ssid": cur_ssid,
                    "sta_ip": cur.get("sta_ip"),
                    "sta_up": False,
                    "auto_sync": False,
                    "router_configured": True,
                }
                self.events.publish("wifi.status", out)
                return out

        if not pc_info.get("supported") or not profiles:
            return {"ok": False, "error": "No saved Windows Wi-Fi profiles found on this PC."}

        # 2. Pick best SSID matching a saved Windows Wi-Fi profile (5 GHz WPA2/Open preferred!)
        target_ssid: str | None = None
        if req_ssid and req_ssid in profiles:
            target_ssid = req_ssid
        elif conn_ssid and conn_ssid in profiles and "5" in conn_band and "wpa3" not in conn_auth.lower() and "enterprise" not in conn_auth.lower():
            target_ssid = conn_ssid
        else:
            sst, scan = self.spark.post("/wifi/scan", {}, timeout=30.0)
            if sst == 200 and isinstance(scan, dict) and isinstance(scan.get("networks"), list):
                # Networks are already sorted: 5 GHz first, then strongest RSSI
                for net in scan["networks"]:
                    if not isinstance(net, dict) or not net.get("joinable"):
                        continue
                    s = str(net.get("ssid") or "").strip()
                    if s and s in profiles:
                        target_ssid = s
                        break
            if not target_ssid and conn_ssid and conn_ssid in profiles:
                target_ssid = conn_ssid
            if not target_ssid:
                target_ssid = profiles[0]

        # 3. Read key in memory only, send to Clip flash via Spark, scrub immediately
        key = self.win32._read_windows_wifi_key(target_ssid, profiles)
        if key is None:
            return {"ok": False, "error": f"Could not read saved Windows Wi-Fi key for '{target_ssid}'."}
        try:
            jst, jres = self.spark.post(
                "/wifi/join",
                {"ssid": target_ssid, "password": key, "auto": False},
                timeout=65.0,
            )
        finally:
            key = ""

        if jst == 200 and isinstance(jres, dict) and jres.get("ok"):
            out = {
                "ok": True,
                "ssid": jres.get("ssid") or target_ssid,
                "sta_ip": jres.get("sta_ip"),
                "sta_port": jres.get("sta_port", 8089),
                "sta_up": bool(jres.get("sta_up", False)),
                "auto_sync": False,
                "udp_verified": bool(jres.get("udp_verified", False)),
                "udp_ping_ms": jres.get("udp_ping_ms"),
                "router_configured": True,
            }
            self.events.publish("wifi.status", out)
            return out
        err_msg = (jres.get("error") or jres.get("detail")) if isinstance(jres, dict) else "Could not join network"
        return {"ok": False, "ssid": target_ssid, "error": str(err_msg)[:240]}

    def _pendant_now(self, source: str = "pendant") -> dict[str, Any] | None:
        """What the device spoken to is doing, in the pendant's words."""
        status, got = self.spark.get("/notebook/casual", timeout=3.0)
        now = (got.get("doing") or {}).get("nabu" if source == "nabu" else "pendant") if status == 200 and isinstance(got, dict) else None
        if source == "nabu" and now:
            now = {**now, "step": {"inserted": "done", "command": "done", "casual": "done", "empty": "failed"}.get(now.get("step"), now.get("step") or "off")}
        return now

    def _expect_music(self, after: float | None, source: str = "pendant") -> None:
        status, _ = self.spark.post("/notebook/music", {"after": after, "device": "nabu"} if source == "nabu" else {"after": after}, timeout=3.0)
        if status != 200:
            log.info("The pendant's service was not told of the music (%s)", status)

    def reinitialize_pendant(self) -> dict[str, Any]:
        """The pendant is stuck: the music stops, the sound of this computer comes back, and Spark starts the pendant over."""
        self.anxiety.hush()
        for source in ("pinebox", "clip", "nabu"):
            self.capture_mute.release(source)
        if not self.asr.ready and not self.asr.loading and self.config.get("local_asr_enabled", True):
            threading.Thread(target=self.asr.load_sync, name="pinelink-asr-again", daemon=True).start()
        status, got = self.spark.post("/button-link/reset", {}, timeout=18.0)
        connection = got.get("connection") if status == 200 else None
        said = {"renewed": "Pendant reinitialized. It is connecting again.",
                "recording": "Reinitialized. The pendant is recording, so its connection was kept.",
                "unavailable": "Reinitialized, but the pendant's service did not answer.",
                }.get(str(connection), "The music was stopped, but Spark could not reinitialize the pendant." if status != 200 else "Pendant reinitialized.")
        log.info("Pendant reinitialized: Spark %s, connection %s, %s recordings given up", status, connection, got.get("ended"))
        return {"ok": status == 200, "connection": connection, "ended": got.get("ended"), "message": said}

    def _room_for_anxiety(self, on: bool | None) -> None:
        """While the speakers are off for the recording, only this sound may be heard: the other programs go quiet first,
        then the speakers come on. None: the speakers go off again, and the programs stay as they are."""
        if on:
            if (self.capture_mute.enabled or self.audible.muted()) and not self.stand_in.talks_back:
                self.other_sounds.hold("anxiety", 150)
                self.other_sounds.set_enabled(True)
                self.other_sounds.settled(0.4)
            self._anxious = True
            self.capture_mute.nudge()
            self.capture_mute.settled(0.3)  # our own mute goes first: what is still off then was switched off by hand
            self.audible.lift()
            return
        else:
            time.sleep(0.3 if on is None else 0.12)  # its last moment
            self.audible.restore()
            self._anxious = False
        self.capture_mute.nudge()
        if on is False and self.other_sounds.enabled:
            self.capture_mute.settled(0.4)
            self.other_sounds.release("anxiety")
            self.other_sounds.set_enabled(False)

    def anxiety_request(self, method: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """For PineNote and the widget: the sounds there are, the chosen one, and new ones out of videos."""
        a = self.anxiety
        if method == "POST":
            before = dict(a.settings)
            try:
                if isinstance(body.get("fetch"), str):
                    a.fetch(body["fetch"])
                if isinstance(body.get("cut"), dict):
                    a.cut(body["cut"])
                    if body["cut"].get("use") == "others":
                        self._others_hear(body["cut"].get("id"))
                if isinstance(body.get("remove"), str):
                    gone = a.path(body["remove"])
                    a.remove(body["remove"])
                    if gone and str(gone) == self.stand_in.settings["file"]:
                        self.stand_in.change({"file": "", **({"style": "off"} if self.stand_in.settings["style"] == "file" else {})})
                        save_config_values({"stand_in": self.stand_in.settings})
                a.change(body)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                return 422, {"detail": str(exc)}
            if a.settings != before:
                save_config_values({"anxiety": dict(a.settings)})
            self.stand_in.change({})  # its page hears of it
            if body.get("hear") in ("over", "done"):
                try:
                    a.hear(body["hear"])
                except ValueError as exc:
                    return 422, {"detail": str(exc)}
        if method == "GET" and not a.step:  # what "auto" comes to with a recording of the usual length
            try:
                pendant = self._pendant_now() or {}
                self._usual_back = round(max(0.0, float(pendant["silence"]) - a.settings["wait"]) + float(pendant["takes"]), 1)
            except (OSError, KeyError, TypeError, ValueError):
                pass
        return 200, {"supported": self.win32.is_win and (Path(__file__).resolve().parent / "window" / "PineSpeak.exe").is_file(), "usual_back": getattr(self, "_usual_back", 5.5), **a.state()}

    def _others_hear(self, key: Any) -> None:
        """A sound that was cut out of a link plays in place of your voice."""
        path = self.anxiety.path(str(key))
        if path is None:
            raise ValueError("That sound is no longer there")
        self.stand_in.change({"style": "file", "file": str(path)})
        save_config_values({"stand_in": self.stand_in.settings})

    def _start_voice(self) -> None:
        program = Path(__file__).resolve().parent / "window" / "PineSpeak.exe"
        if self.win32.is_win and program.is_file():
            subprocess.Popen([str(program), "--voice"], cwd=str(program.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=0x00000208)  # detached, in a group of its own

    def _voice_loop(self) -> None:
        while not self._stop.wait(10.0):
            try:
                self.stand_in.keep_running()
            except OSError as exc:
                log.warning("PineSpeak's voice could not be started: %s", exc)

    def voice_state(self) -> dict[str, Any]:
        """For PineNote: the choices, whether the virtual microphone is ready, and who listens to what."""
        if not self.win32.is_win:
            return {"supported": False}
        s = self.stand_in
        capture, render = sound_devices("Capture"), sound_devices("Render")
        makers = [d["maker"] for d in capture if d["there"] and StandIn.VIRTUAL.search(d["maker"]) and any(r["maker"] == d["maker"] and r["there"] for r in render)]
        maker = next((m for m in makers if all(any(d["maker"] == m and d["on"] for d in side) for side in (capture, render))), makers[0] if makers else "")
        ours = [d for d in capture + render if maker and d["maker"] == maker and d["there"]]
        discord, others, hearing = "", [], set()
        mics = None
        try:
            mics = WindowsMicrophones()
            for d in capture:
                if d["on"]:
                    names = {program_of(pid) for pid in mics.listeners(d["id"])} - {"", "PineSpeak"}
                    if d["maker"] == maker:
                        hearing |= names
                        discord = "virtual" if "Discord" in names else discord
                    elif names:
                        others += [{"program": n, "microphone": d["name"]} for n in sorted(names)]
        except OSError as exc:
            log.warning("Who listens to the microphones could not be read: %s", exc)
        finally:
            if mics:
                mics.close()
        if any(o["program"] == "Discord" for o in others):
            discord = "real"
        return {"supported": (Path(__file__).resolve().parent / "window" / "PineSpeak.exe").is_file(), "settings": s.settings, "running": s.running,
                "clips": [{"id": x["id"], "name": x["name"]} for x in self.anxiety.sounds], "clip": next((x["id"] for x in self.anxiety.sounds if str(self.anxiety.path(x["id"])) == s.settings["file"]), ""), "status": s.status if s.running else {},
                "virtual": next((d["name"] for d in ours if d["id"].startswith("{0.0.1.")), ""), "ready": bool(ours) and all(d["on"] for d in ours),
                "discord": discord, "others": others, "hearing": sorted(hearing), "everywhere": self.every_program.active, "mute": self.mic_mute.enabled}

    def _show_playing(self, name: str) -> None:
        """The bubble names what others hear, every time in another font of the library."""
        self._sounding = {"title": name, "font": self._next_font if name else None}
        self.events.publish("voice.playing", {**self._sounding, "named": self.config.get("sound_name") is True})
        if name or not self._next_font:
            threading.Thread(target=self._pick_font, daemon=True).start()

    def _pick_font(self) -> None:
        """Kept ready, so that the name does not wait for it."""
        status, got = self.spark.get("/notebook/fonts")
        families = got.get("items") or [] if status == 200 else []
        for family in random.sample(families, min(12, len(families))):
            face = next((f for f in family.get("faces") or [] if not f.get("bold") and not f.get("italic")), None)
            if face:
                status, data, _ = self.spark.get_bytes("/notebook/fonts/" + urllib.parse.quote(str(face["id"])))
                if status == 200 and len(data) < 600_000 and can_write(data):
                    self._next_font = {"family": str(family["family"]), "data": base64.b64encode(data).decode("ascii")}
                    return

    def share_copied(self) -> dict[str, str]:
        """Copied files go into PineShare from here. For anything else the name is empty."""
        paths = copied_files()
        if paths:
            self.sender.paths(paths[:1000])
        return {"name": "" if not paths else Path(paths[0]).name or paths[0] if len(paths) == 1 else f"{len(paths)} items"}

    def voice_request(self, sub: str, method: str, query: str, body: dict[str, Any]) -> tuple[int, Any]:
        s = self.stand_in
        if sub == "/local/voice/wait":
            return 200, s.wait(urllib.parse.parse_qs(query).get("known", [""])[0])
        if sub == "/local/voice/song":
            song = s.song()
            return (200, song) if song else (404, {"detail": "There is no song to play. Choose another folder or file"})
        if sub == "/local/voice/status" and method == "POST":
            s.told(body)
            return 200, {"ok": True}
        if sub == "/local/voice/level" and method == "POST":  # many times a second while others hear the stand-in
            bars = body.get("bars")
            if not isinstance(bars, list) or len(bars) > 32 or not all(type(b) in (int, float) and 0 <= b <= 100 for b in bars):
                return 400, {"detail": "Up to 32 numbers from 0 to 100"}
            self.events.publish("voice.level", {"bars": [round(b) for b in bars]})
            return 200, {"ok": True}
        if sub == "/local/voice/switch-on" and method == "POST":
            now = self.voice_state()
            if not now.get("virtual"):
                return 404, {"detail": "There is no virtual microphone on this computer. Steam's Remote Play or VB-Cable brings one"}
            maker = next(d["maker"] for d in sound_devices("Capture") if d["name"] == now["virtual"])
            try:
                WindowsMicrophones().switch_on([d["id"] for side in ("Capture", "Render") for d in sound_devices(side) if d["maker"] == maker and d["there"] and not d["on"]])
            except OSError as exc:
                return 500, {"detail": f"Windows did not switch it on: {exc}"}
            # The people in the call go on hearing the microphone they heard until now.
            plain = lambda name: re.sub(r"\(\d+- ", "(", name)  # noqa: E731 (Windows numbers a device it has seen twice)
            used = next((o["microphone"] for o in now.get("others") or [] if o["program"] == "Discord"), "")
            same = next((m for m in (now.get("status") or {}).get("mics") or [] if used and plain(m) == plain(used)), "")
            if same and not s.settings["mic"]:
                s.change({"mic": same})
                save_config_values({"stand_in": s.settings})
            return 200, self.voice_state()
        if sub == "/local/voice":
            if method == "POST":
                if isinstance(body.get("clip"), str):
                    try:
                        self._others_hear(body["clip"])
                    except ValueError as exc:
                        return 422, {"detail": str(exc)}
                before = s.settings
                s.change(body)
                if s.settings != before:
                    save_config_values({"stand_in": s.settings})
            return 200, self.voice_state()
        return 404, {"detail": "Not found"}

    def update_state(self) -> dict[str, Any]:
        """Is there something newer than what runs here? Looked up in the background, so that the answer comes at once."""
        now = self.__dict__.setdefault("_update", {"parts": 0, "spark": False, "at": 0.0, "busy": False, "watch": None})

        def look() -> None:
            try:
                if now["watch"] is None and (self.script_dir / "install-pinelink.ps1").is_file():  # an installed copy, not the project
                    import pinelink_cli
                    now["watch"] = pinelink_cli.Waiting(self.script_dir, pinelink_cli.share_dir(), lambda: self.spark.get("/notebook/parts", timeout=6.0))
                now["parts"] = now["watch"].look() if now["watch"] else 0
                status, spark = self.spark.get("/notebook/update", timeout=6.0)
                now["spark"] = status == 200 and spark.get("waiting") is True
            except Exception as exc:
                log.debug("No look for an update: %s", exc)
            finally:
                now["at"], now["busy"] = time.monotonic(), False
        if not now["busy"] and (not now["at"] or time.monotonic() - now["at"] > 12):
            now["busy"] = True
            threading.Thread(target=look, name="update-look", daemon=True).start()
        return {"waiting": bool(now["parts"] or now["spark"]), "parts": now["parts"], "spark": now["spark"]}

    def rebuild_request(self, method: str) -> tuple[int, dict[str, Any]]:
        """Starts the rebuild of everything, or tells how far it is."""
        kept = pinelink_data_dir() / "rebuild.json"
        try:
            now = json.loads(kept.read_text("utf-8"))
        except (OSError, ValueError):
            now = {"lines": [], "done": True}
        if method != "POST":
            return 200, now
        if not now.get("done") and time.time() - float(now.get("at") or 0) < 90:
            return 200, now  # already at it
        status, speech = self.spark.get("/notebook/casual", timeout=6.0)
        doing = speech.get("doing") or {} if status == 200 else {}
        said = [k for k in ("pendant", "nabu") if (doing.get(k) or {}).get("step") in ("listening", "pause", "transcribing") and ((doing[k].get("age") or 0) < 75 or k == "pendant")]
        if said:
            return 409, {"detail": "You are still dictating. Press F5 again after that"}
        helper = self.script_dir / "pinelink_cli.py"
        if not helper.is_file():
            return 404, {"detail": "Not found"}
        now = {"id": uuid.uuid4().hex, "at": time.time(), "lines": [], "done": False, "ok": False}
        kept.write_text(json.dumps(now), "utf-8")
        run = [sys.executable, str(helper), "rebuild", now["id"]]
        flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # detached, a group of its own
        for more in ((0x01000000, 0) if os.name == "nt" else (0,)):  # out of the task's job, where that is allowed
            try:
                subprocess.Popen(run, cwd=str(pinelink_data_dir()), creationflags=flags | more, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return 200, now
            except OSError as exc:
                why = exc
        kept.unlink(missing_ok=True)
        return 500, {"detail": f"The rebuild could not start: {why}"}

    def capture_mute_request(self, body: dict[str, Any]) -> dict[str, Any]:
        if isinstance(body.get("enabled"), bool):
            save_config_values({"mute_while_recording": body["enabled"]})
            self.capture_mute.set_enabled(body["enabled"])
        if isinstance(body.get("microphone"), bool):
            save_config_values({"mute_microphone": body["microphone"]})
            self.mic_mute.set_enabled(body["microphone"])
        if isinstance(body.get("screenshot"), bool):
            save_config_values({"screenshot": body["screenshot"]})
            self.snapshots.on = body["screenshot"] and self.win32.is_win
        if body.get("screenshot_then") in Snapshots.THEN:
            save_config_values({"screenshot": True, "screenshot_then": body["screenshot_then"]})
            self.snapshots.then, self.snapshots.on = body["screenshot_then"], self.win32.is_win
        if body.get("screenshot_when") in Snapshots.WHEN:
            save_config_values({"screenshot": True, "screenshot_when": body["screenshot_when"]})
            self.snapshots.when, self.snapshots.on = body["screenshot_when"], self.win32.is_win
        if "area" in body:
            again = body["area"] == "again"  # what it was locked on to before it was released
            area = getattr(self.snapshots, "before", None) if again else clean_area(body["area"]) if body["area"] else None
            if body["area"] and area is None:
                raise ValueError("That window is no longer there")
            self.snapshots.before = self.snapshots.area or getattr(self.snapshots, "before", None)
            self.snapshots.area = area
            save_config_values({"screenshot_area": area})
        if isinstance(body.get("document"), bool):  # PineNote itself puts the words into the page the cursor is in
            save_config_values({"speak_into_document": body["document"]})
            self.config["speak_into_document"] = body["document"]
        if isinstance(body.get("sound_name"), bool):  # the bubble names the sound, or only shows how loud it is
            save_config_values({"sound_name": body["sound_name"]})
            self.config["sound_name"] = body["sound_name"]
            if (getattr(self, "_sounding", None) or {}).get("title"):
                self.events.publish("voice.playing", {**self._sounding, "named": body["sound_name"]})
        if isinstance(body.get("talkback"), bool):
            self.stand_in.change({"talkback": body["talkback"]})
            save_config_values({"stand_in": self.stand_in.settings})
        if body.get("recording") is True:
            self.capture_mute.hold("pinebox", 6.0)  # Pine Box repeats this every 2 s
            self._meet()
        elif body.get("recording") is False:
            self.capture_mute.release("pinebox")
        return {"ok": True, "enabled": self.capture_mute.enabled, "microphone": self.mic_mute.enabled,
                "screenshot": self.snapshots.on, "screenshot_then": self.snapshots.then, "screenshot_when": self.snapshots.when, "area": self.snapshots.locked() if self.win32.is_win else None,
                "area_before": area_name(getattr(self.snapshots, "before", None)),
                "talkback": self.stand_in.settings["talkback"], "document": self.config.get("speak_into_document") is True,
                "sound_name": self.config.get("sound_name") is True, "supported": self.win32.is_win}

    def _spoken(self, asked: dict[str, Any]) -> dict[str, Any]:
        """When a recording began and which page its words are on: by its name, or by how long ago it began."""
        st, got = self.spark.get("/notebook/spoken?" + urllib.parse.urlencode(asked), timeout=6.0)
        return got if st == 200 and isinstance(got, dict) else {}

    def _presses(self) -> dict[str, Any] | None:
        """The presses on the pendant's button in the newest recording: how many seconds ago each was."""
        st, got = self.spark.get("/notebook/casual", timeout=3.0)
        return ((got.get("doing") or {}).get("pendant") or {}).get("marks") if st == 200 and isinstance(got, dict) else None

    def _keep_screenshot(self, name: str, page: str, png: bytes) -> str | None:
        st, raw, _ = self.spark.fetch("POST", "/notebook/board?" + urllib.parse.urlencode({"name": name, "page": page}), png, timeout=60.0)
        if st != 200:
            raise OSError(f"Spark answered {st}")
        return next((f["id"] for f in json.loads(raw).get("files") or [] if f.get("name") == name), None)

    def _draw_on_screenshot(self, page: str, file: str) -> None:
        self.notebook_goto, self.notebook_draw = page, file
        self.events.publish("notebook.open", {"source": "screenshot"})

    def words_delivered(self, session: Any, mode: Any, window: Any) -> None:
        """Words were just put somewhere on this PC: their screenshot follows."""
        def follow() -> None:
            try:
                done = self.snapshots.delivered(str(session or ""), str(mode or ""), int(window or 0))
                if done != "none":
                    log.info("Screenshot %s", done)
            except Exception as exc:
                log.warning("The screenshot could not follow the words: %s", exc)
        threading.Thread(target=follow, name="pinelink-screenshot-after", daemon=True).start()

    def start_background_workers(self) -> None:
        if self.win32.is_win:
            self._mute_thread = threading.Thread(target=self.capture_mute.run, name="pinelink-capture-mute", daemon=True)
            self._mute_thread.start()
            threading.Thread(target=self.other_sounds.run, name="pinelink-program-mute", daemon=True).start()
            self.audible.restore()  # after a crash in the middle of the sound
            self._mic_thread = threading.Thread(target=self.mic_mute.run, name="pinelink-mic-mute", daemon=True)
            self._mic_thread.start()
            threading.Thread(target=self._voice_loop, name="pinelink-voice", daemon=True).start()
            self._every_thread = threading.Thread(target=self.every_program.run, args=(self._stop,), name="pinelink-microphone", daemon=True)
            self._every_thread.start()
        for name, target in (
            ("pinelink-asr-loader", self._asr_loader_and_worker),
            ("pinelink-standalone-link", self._standalone_live_link_loop),
            ("pinelink-walkup-rtc", self._walkup_rtc_loop),
            ("pinelink-gesture-watch", self._gesture_watch_loop),
            ("pinelink-external-dictation", self._external_dictation_loop),
        ):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        self._start_library_backup()
        if self.models:
            threading.Thread(target=self.models.watch, args=(self._stop,), name="pinelink-model-clipboard", daemon=True).start()
        if os.name == "nt":
            threading.Thread(target=self.stagefright.run, args=(self._stop,), name="pinelink-stagefright", daemon=True).start()
        threading.Thread(target=self.programs.run, args=(self._stop,), name="pinelink-programs", daemon=True).start()
        if not self.config.get("pinespeak_token"):
            t = threading.Thread(target=self._pair_loop, name="pinelink-pair", daemon=True)
            t.start()
            self._threads.append(t)

    def _pair_loop(self) -> None:
        """Fetch this computer's direct PineSpeak key with Pine Box's saved sign-in.

        Without it everything goes through Pine Box's own routes, which do not
        carry Nabu dictation. Runs only until the key is stored."""
        wait = 0.0
        while not self._stop.wait(wait):
            wait = min(60.0, max(5.0, wait * 2))
            try:
                if self.pair_once():
                    return
            except Exception as exc:
                log.info("PineLink could not get its key yet: %s", exc)

    def pair_once(self) -> bool:
        signin = load_pinebox_signin()
        if not signin:
            return False
        base, key = signin
        # The sign-in only ever goes to the computer Pine Box itself uses.
        url = f"http://{urllib.parse.urlsplit(base).hostname}:8179"
        status, reply = SparkClient(url, key, "/api/v1/pinespeak").post("/pinelink/pair", {}, timeout=12)
        token = reply.get("pinespeak_token") if status == 200 and isinstance(reply, dict) else None
        if not isinstance(token, str) or len(token) < 8:
            log.info("PineLink key not issued (HTTP %s)", status)
            return False
        save_config_values({"pinespeak_url": url, "pinespeak_token": token})
        self.config.update(pinespeak_url=url, pinespeak_token=token, spark_url=url, api_key=token, api_prefix="/api/v1/pinespeak")
        self.spark.use(url, token, "/api/v1/pinespeak")
        log.info("PineLink now talks to PineSpeak directly")
        return True

    def notebook_session_status(self) -> dict[str, Any]:
        """This computer's link, without claiming devices or revealing its sign-in."""
        return {
            "ok": True,
            "linked": bool(self.spark.is_direct_pinespeak),
            "ready": self._notebook_ready,
            "active_pc": bool(self._nabu_here and time.monotonic() - self._active_pc_checked_at < 10.0),
            "client_name": socket.gethostname(),
            "client_instance": self.effective_client_instance,
            "url": "/notebook",
        }

    def start_notebook_session(self, open_window: bool = False) -> tuple[int, dict[str, Any]]:
        """An explicit click on this PC links PineNote and selects its pendant destination.

        Passive installation updates and health checks never call this: they must
        leave the computer the person is currently using selected.
        """
        with self._notebook_session_lock:
            if not self.spark.is_direct_pinespeak and not self.pair_once():
                return 503, {"ok": False, "linked": False,
                             "detail": "Sign in to Pine Box on this computer, then choose Link this PC to PineNote again."}
            status, answer = self.spark.get("/notebook/kinds", timeout=8.0)
            if status in (401, 403) and self.pair_once():
                status, answer = self.spark.get("/notebook/kinds", timeout=8.0)
            if status != 200:
                self._notebook_ready = False
                return 503, {"ok": False, "linked": False,
                             "detail": "PineNote could not be reached. Check Pine Box's connection and try again."}
            status, answer = self.take_devices()
            if status != 200 or not answer.get("claimed"):
                return 503, {"ok": False, "linked": True,
                             "detail": "PineNote is connected, but the pendant could not be linked to this computer. Try again."}
            save_config_values({"standalone_live_link": True})
            self.config["standalone_live_link"] = self.standalone_enabled = True
            self._notebook_ready = self._nabu_here = True
            self._active_pc_checked_at = time.monotonic()
            self.last_claim_at = self.transferred_away_at = 0.0
            result = {**self.notebook_session_status(), "pendant": answer.get("pendant"), "nabu": answer.get("nabu")}
            self.events.publish("notebook.session", result)
            if open_window:
                self.events.publish("notebook.open", {"source": "this_pc"})
            return 200, result

    def show_note_files(self, page_id: Any) -> tuple[int, dict[str, Any]]:
        """Open Explorer on a page's note and recording in the shared library.

        A page that is not there yet, or was made by hand, is first saved to Downloads."""
        if not re.fullmatch(r"(?:recording|capture|note):[A-Za-z0-9_-]{1,80}", str(page_id or "")):
            return 422, {"detail": "Unknown page"}
        route = "/notebook/pages/" + urllib.parse.quote(page_id)
        st, info = self.spark.get(route + "/files", timeout=8.0)
        if st != 200:
            return 502, {"detail": "Spark did not say where this page is kept"}
        shared = self.config.get("backup_dir") or info.get("folder")
        relative = str(info.get("page_folder") or "").replace("\\", "/")
        if shared and re.fullmatch(r"Pages/(?:note|capture|recording)_[A-Za-z0-9_-]{1,80}", relative):
            page_folder = Path(shared).joinpath(*relative.split("/"))
            if page_folder.resolve().is_relative_to(Path(shared).resolve()) and (page_folder / "page.md").is_file():
                self._show_in_explorer(page_folder / "page.md")
                return 200, {"path": str(page_folder / "page.md"), "folder": str(page_folder), "shared": True}
        found = self._library_file(shared, info.get("file")) or self._board_file(shared, info.get("board"))
        if found:
            self._show_in_explorer(found)
            return 200, {"path": str(found), "shared": True}
        name = re.sub(r"[^\w -]", "", str(info.get("title") or "Page")).strip()[:50] or "Page"
        folder = Path.home() / "Downloads" / "PineSpeak" / f"{info.get('day')} {name} {page_id.split(':')[1][-6:]}"
        body = json.dumps({"ids": [page_id]}).encode("utf-8")
        st, raw, _ = self.spark.fetch("POST", "/notebook/packed", body)
        if st != 200:
            return 502, {"detail": "Spark could not hand over this page"}
        folder.mkdir(parents=True, exist_ok=True)
        note = folder / "Note.html"
        note.write_bytes(raw)
        if info.get("audio"):
            st, raw, _ = self.spark.get_bytes(route + "/audio", timeout=30.0)
            if st == 200 and raw:
                (folder / "Recording.ogg").write_bytes(raw)
        st, page = self.spark.get(route + "/contents", timeout=20.0)
        for item in (page.get("items") or []) if st == 200 else []:
            self._fetch_board_file(item, folder)
        self._show_in_explorer(note)
        return 200, {"path": str(note), "shared": False}

    @staticmethod
    def _board_file(folder: Any, paths: Any) -> Path | None:
        for path in paths if folder and isinstance(paths, list) else []:
            try:
                parts = str(path).split("/")
                if parts[0] == "Quick Board" and len(parts) > 2 and all(PineLinkService._safe_part(p) for p in parts):
                    found = Path(str(folder), *parts[:3])  # a file, or the whole folder it was dropped in
                    if found.exists():
                        return found
            except OSError:
                pass
        return None

    @staticmethod
    def _safe_part(name: str) -> bool:
        return bool(re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+', name)) and bool(name.strip(". "))

    @staticmethod
    def _long(path: Path) -> Path:
        """Dropped folders can be deeper than the 260 characters Windows allows in a plain path."""
        return Path("\\\\?\\" + os.path.abspath(path)) if os.name == "nt" and str(path)[1:2] == ":" else path

    def _fetch_board_file(self, item: Any, folder: Path) -> Path | None:
        """One PineShare file, under its own name."""
        fid, name = str(item.get("id")), str(item.get("name"))
        inside = [p for p in str(item.get("folder") or "").split("/") if p]
        if not re.fullmatch(r"[0-9a-f]{32}", fid) or not all(self._safe_part(p) for p in (*inside, name)):
            return None
        folder = self._long(folder.joinpath(*inside))
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        if target.is_file() and target.stat().st_size == item.get("size"):
            return target
        partial = folder / (fid + ".partial")
        try:
            if self.spark.download("/notebook/files/" + fid, partial) != 200 or partial.stat().st_size != item.get("size"):
                return None
            os.replace(partial, target)
            return target
        finally:
            partial.unlink(missing_ok=True)

    def copy_board_files(self, page_id: Any, only: Any = None, some: Any = None, whole: bool = False, text: Any = None) -> tuple[int, dict[str, Any]]:
        """Put a page's files on this PC's clipboard, ready to paste into a folder or program.

        A whole entry brings its words too, and a single picture also as a picture, so every program finds a form it takes.
        """
        if not re.fullmatch(r"(?:recording|capture|note):[A-Za-z0-9_-]{1,80}", str(page_id or "")):
            return 422, {"detail": "Unknown page"}
        st, page = self.spark.get("/notebook/pages/" + urllib.parse.quote(page_id) + "/contents", timeout=20.0)
        if st != 200:
            return 502, {"detail": "Spark did not hand over this page"}
        items = page.get("items") or []
        chosen = next((i for i in items if i.get("id") == only), None)
        if only:  # one file, or the folder it stands for
            items = [i for i in items if i is chosen or chosen and chosen.get("top") and i.get("top") == chosen["top"]]
        elif isinstance(some, list) and some:  # the pictures chosen on the page, in their order there
            items = sorted((i for i in items if i.get("id") in some), key=lambda i: some.index(i.get("id")))
        home, got = pinelink_data_dir() / "board", {}
        for old in home.glob("*") if home.is_dir() else []:  # copies made for earlier pastes
            if re.fullmatch(r"[0-9a-f]{32}", old.name) and time.time() - old.stat().st_mtime > 2 * 86400:
                shutil.rmtree(old, ignore_errors=True)
        def fetch(item):
            top = str(item.get("top") or "")
            key = hashlib.md5(f"{page_id}/{top}".encode()).hexdigest() if top else str(item.get("id"))
            if not re.fullmatch(r"[0-9a-f]{32}", key) or top and not self._safe_part(top):
                return None
            (home / key).mkdir(parents=True, exist_ok=True)
            os.utime(home / key)
            return self._fetch_board_file(item, home / key) and home / key / (top or str(item["name"]))
        # A folder that was changed since the last copy must not keep files that are gone from it.
        for top in {str(i.get("top") or "") for i in items} - {""}:
            shutil.rmtree(self._long(home / hashlib.md5(f"{page_id}/{top}".encode()).hexdigest()), ignore_errors=True)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            for item, file in zip(items, pool.map(fetch, items)):
                if file is None:
                    return 502, {"detail": f"{item.get('name')} could not be fetched from Spark"}
                got[str(file)] = None
        if not got:
            return 404, {"detail": "This page has no files"}
        if not self._files_to_clipboard(list(got), whole, text if isinstance(text, str) else ""):
            return 500, {"detail": "Windows did not accept the files. Try again."}
        return 200, {"copied": len(got)}

    @staticmethod
    def _files_to_clipboard(paths: list[str], whole: bool = False, text: str = "") -> bool:
        if os.name != "nt":
            return False
        script = "$ErrorActionPreference='Stop'; $files=ConvertFrom-Json $env:PINELINK_FILES; Set-Clipboard -LiteralPath $files"
        if whole:
            script = WHOLE_TO_CLIPBOARD
        try:
            return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Sta", "-Command", script], timeout=30, capture_output=True,
                                  env={**os.environ, "PINELINK_FILES": json.dumps(paths), "PINELINK_TEXT": text.replace("\0", "")[:8000]}, creationflags=0x08000000).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _library_file(folder: Any, file: Any) -> Path | None:
        """The entry's files in the shared library: the recording if there is one, else the note."""
        if not folder or not isinstance(file, dict) or file.get("kind") not in ("Recordings", "Captures"):
            return None
        key = re.sub(r"[^A-Za-z0-9_-]", "_", str(file.get("key") or ""))
        stamp = time.localtime(float(file.get("saved") or 0))
        base = Path(str(folder)) / file["kind"] / time.strftime("%Y-%m", stamp)
        name = time.strftime("%Y-%m-%d_%H%M%S_", stamp) + key
        try:
            for end in (".ogg", ".txt"):
                if (base / (name + end)).is_file():
                    return base / (name + end)
        except OSError:
            pass
        return None

    @staticmethod
    def _show_in_explorer(path: Path) -> None:
        if os.name == "nt":
            subprocess.Popen(f'explorer.exe /select,"{path}"')

    def _start_library_backup(self) -> None:
        if self.library_backup is not None:
            t = threading.Thread(target=self.library_backup.run, args=(self._stop,), name="pinelink-library-backup", daemon=True)
            t.start()
            self._threads.append(t)

    def _external_dictation_loop(self) -> None:
        """24/7 Nabu Voice PE dictation receiver & active-PC text-box injector.

        Runs independently of PineBox Desktop and the Clip BLE pendant: whenever
        the user double-presses the desk Nabu into dictation mode and speaks,
        Spark saves it to unified history and routes it to the active PC running
        PineLink for instantaneous formatted injection into the focused text box.
        """
        self._stop.wait(1.5)
        while not self._stop.is_set():
            if not self.spark.configured:
                self._stop.wait(2.0)
                continue
            try:
                idle = self.win32.idle_seconds()
                st, res = self.spark.post(
                    "/dictations/poll",
                    {
                        "client_instance": self.effective_client_instance,
                        "client_name": socket.gethostname(),
                        "idle_seconds": round(float(idle), 2) if idle is not None else None,
                        "after": self._ext_dictation_cursor,
                        "can_insert": self.win32.can_insert(),
                        "reminders": True,
                    },
                    timeout=3.5,
                )
                if st != 200 or not isinstance(res, dict) or res.get("ok") is not True:
                    self._stop.wait(1.0)
                    continue

                self._nabu_here = bool(res.get("active_pc"))
                self._active_pc_checked_at = time.monotonic()
                new_mode = str(res.get("nabu_mode") or "assistant")
                first_poll = self._nabu_activity_seq is None
                if new_mode != self.nabu_mode:
                    self.nabu_mode = new_mode
                    if not first_poll and res.get("active_pc"):
                        self.events.publish("nabu.activity", {"phase": "mode_" + new_mode})
                    self.events.publish(
                        "nabu.mode",
                        {"mode": new_mode, "dictation_active": new_mode == "dictation", "at": time.time()},
                    )

                activity = res.get("activity")
                if (isinstance(activity, dict) and activity.get("phase") == "listening"
                        and float(activity.get("age") or 0) < 310):
                    self.capture_mute.hold("nabu", 3.0)
                else:
                    self.capture_mute.release("nabu")
                if first_poll:
                    self._nabu_activity_seq = 0
                if isinstance(activity, dict) and int(activity.get("seq") or 0) > self._nabu_activity_seq:
                    self._nabu_activity_seq = int(activity["seq"])
                    # An old step is not news: PineLink or this PC was away.
                    if activity.get("phase") and float(activity.get("age") or 0) < 5:
                        self.events.publish("nabu.activity", {"phase": str(activity["phase"])})
                        if activity["phase"] == "listening":
                            self._meet()

                notebook = res.get("notebook")
                if isinstance(notebook, dict):
                    # The tray opens it; Pine Box closes the History the first two taps opened.
                    self.events.publish("notebook.open", {"source": str(notebook.get("source") or "")})
                for due in res.get("reminders") or []:  # the tray shows each until it is answered
                    self.events.publish("reminder.due", due)
                if res.get("close_history") is True:
                    self.events.publish("history.close", {})

                next_cur = int(res.get("next_cursor") or 0)
                if next_cur < self._ext_dictation_cursor:
                    # Spark counts from a lower number again. Ask for everything
                    # still waiting; anything already handled is recognised by ID.
                    self._ext_dictation_cursor = 0
                    continue
                self._ext_dictation_cursor = next_cur

                srv_time = res.get("server_time")
                for item in res.get("items") or []:
                    cid = str(item.get("capture_id") or item.get("session_id") or "")
                    if cid and cid in self._seen_ext_ids:
                        continue
                    if cid:
                        self._seen_ext_ids.add(cid)
                        if len(self._seen_ext_ids) > 256:
                            self._seen_ext_ids = set(list(self._seen_ext_ids)[-128:])
                    raw_text = str(item.get("text") or "")
                    text = format_dialogue(raw_text) or raw_text.strip()
                    if not text:
                        continue

                    self.events.publish("nabu.activity", {"phase": "inserting", "text": text[:20000]})
                    now_local = time.time()
                    offset = (float(srv_time) - now_local) if isinstance(srv_time, (int, float)) else 0.0
                    recv_srv = now_local + offset
                    fg = self.win32.foreground_info()
                    t_probe0 = time.perf_counter()
                    probe = self.win32.probe_paste_target()
                    probe_ms = round((time.perf_counter() - t_probe0) * 1000.0, 1)
                    paste_ms = 0.0
                    delivery = "nabu_clipboard"
                    if probe.get("ok") and probe.get("editable") and probe.get("target"):
                        t_paste0 = time.perf_counter()
                        pres = self.win32._helper_request(
                            {"op": "paste", "target": probe["target"], "text": text + " "},
                            timeout=8.0,
                        )
                        paste_ms = round((time.perf_counter() - t_paste0) * 1000.0, 1)
                        if pres.get("ok"):
                            delivery = "nabu_inserted"
                        else:
                            self.win32.set_clipboard(text)
                            delivery = "nabu_clipboard_fallback"
                    else:
                        self.win32.set_clipboard(text)

                    self.events.publish(
                        "nabu.activity",
                        {"phase": "inserted" if delivery == "nabu_inserted" else "clipboard"},
                    )
                    delivered_srv = time.time() + offset
                    sid = str(item.get("session_id") or cid)
                    self.words_delivered(sid, delivery, fg.get("hwnd"))
                    if sid:
                        self.spark.post(
                            "/profiler/delivery",
                            {
                                "session_id": sid,
                                "client_received_at": recv_srv,
                                "delivered_at": delivered_srv,
                                "probe_ms": probe_ms,
                                "paste_ms": paste_ms,
                                "delivery_mode": delivery,
                                "client_name": "PineLink-Nabu@" + socket.gethostname(),
                                "target_app": self._went_to(fg),
                            },
                            timeout=3.0,
                        )
                    self.last_transcript = {
                        "at": time.time(),
                        "session_id": sid,
                        "capture_id": cid,
                        "history_id": item.get("history_id"),
                        "source": item.get("source") or "nabu",
                        "text": text,
                        "delivery": delivery,
                        "probe_ms": probe_ms,
                        "paste_ms": paste_ms,
                    }
                    self.events.publish("transcript.final", self.last_transcript)
                    self.events.publish("profiler.update", {"session_id": sid, "delivery": delivery})

                self._stop.wait(0.035 if self.nabu_mode == "dictation" else 0.50)
            except Exception as exc:
                log.debug("External dictation poll error: %s", exc)
                self._stop.wait(1.0)

    def _gesture_watch_loop(self) -> None:
        """Ultra-fast (<40ms) independent hardware double-tap watcher for the native Win32 overlay.

        Runs outside PineBox Desktop's Electron main loop so even during a 5-7s Electron
        stall, pressing the Clip button twice opens PineLinkTray's native overlay instantly.
        """
        self._stop.wait(1.0)
        last_clip_state: str | None = None
        while not self._stop.is_set():
            if not self.spark.configured or not self.native_overlay_active:
                self._stop.wait(0.35)
                continue
            # The observer broadcasts its raw journal to every PC. Recent input or
            # a running Pine Box alone does not make this computer the recipient.
            pc_active = self._nabu_here and time.monotonic() - self._active_pc_checked_at < 10.0
            if not pc_active:
                self._gesture_cursor = None  # never replay taps from before the handoff
                self._stop.wait(0.5)
                continue
            try:
                after = self._gesture_cursor if self._gesture_cursor is not None else 0
                st, res = self.spark.get(f"/gestures?after={after}", timeout=2.5)
                if st != 200 or not isinstance(res, dict) or res.get("ok") is not True:
                    self._stop.wait(0.5)
                    continue
                boot_id = str(res.get("boot_id") or "")
                cursor = int(res.get("cursor") or 0)
                clip_state = str(res.get("state") or "")
                if clip_state == "RECORDING" and last_clip_state != "RECORDING":
                    self.events.publish("recording.started", {"state": "RECORDING", "at": time.time()})
                last_clip_state = clip_state

                # First poll (or observer reboot) establishes baseline without replaying old gestures
                if self._gesture_cursor is None or (boot_id and self._gesture_boot_id and boot_id != self._gesture_boot_id):
                    self._gesture_boot_id = boot_id or self._gesture_boot_id
                    self._gesture_cursor = cursor
                    self._stop.wait(0.05)
                    continue

                self._gesture_boot_id = boot_id or self._gesture_boot_id
                self._gesture_cursor = max(self._gesture_cursor, cursor)
                for ev in res.get("items") or []:
                    if ev.get("event") != "history.requested":
                        continue
                    payload = ev.get("payload") or {}
                    gid = str(payload.get("gesture_id") or "")
                    req_at = float(payload.get("requested_at") or time.time())
                    now_m = time.monotonic()
                    if (gid and gid in self._seen_gestures) or (now_m - self._last_gesture_at) < 0.70:
                        continue
                    self._last_gesture_at = now_m
                    if gid:
                        self._seen_gestures.add(gid)
                        if len(self._seen_gestures) > 256:
                            self._seen_gestures.clear()
                    self.events.publish("history.requested", {
                        **payload,
                        "native_overlay": True,
                        "detected_at": time.time(),
                    })
                    # Throttle background /sync on double-tap to at most once per 15s and
                    # never while Clip is recording/syncing so BLE isn't congested with AT+LIST!
                    if (now_m - self._last_gesture_sync_at) >= 15.0 and clip_state == "IDLE":
                        self._last_gesture_sync_at = now_m
                        threading.Thread(
                            target=lambda: self.spark.post("/sync", {}, timeout=4.0),
                            daemon=True,
                        ).start()
                self._stop.wait(0.05)
            except Exception as exc:
                log.debug("gesture watch error: %s", exc)
                self._stop.wait(0.5)

    def stop(self) -> None:
        self.capture_mute.close()
        self.mic_mute.close()
        self.other_sounds.close()
        self.audible.restore()
        if self._mute_thread:
            self._mute_thread.join(timeout=2.0)
        self._stop.set()
        if self._every_thread:  # gives programs their own microphone back
            self._every_thread.join(timeout=3.0)
        lease = None
        rtc_lease = None
        with self._state_lock:
            lease = self.lease_id
            self.lease_id = None
            rtc_lease = self.rtc_lease_id
            self.rtc_lease_id = None
            self.rtc_state = "idle"
        self._rtc_stop_ev.set()
        if self.local_ble is not None:
            try:
                self.local_ble.disconnect()
            except Exception:
                pass
        if rtc_lease and self.spark.configured:
            try:
                self.spark.post(f"/live-link/{rtc_lease}/stop", {}, timeout=3.0)
            except Exception:
                pass
        if lease and self.spark.configured:
            try:
                self.spark.post(f"/button-link/{lease}/stop", {"keep_wanted": True}, timeout=2.0)
            except Exception:
                pass
        if self.spark.configured and self.asr.ready:
            try:
                self.spark.post("/local-asr/register", {
                    "client_instance": self.effective_client_instance,
                    "available": False,
                }, timeout=2.0)
            except Exception:
                pass
        self.asr.close()
        self.win32.close()

    # -- Local ASR Spark Worker Loop ---------------------------------------

    def _asr_loader_and_worker(self) -> None:
        if not self.asr.load_sync():
            log.info("PineLink running without local ONNX model (Spark fallback mode): %s", self.asr.error)
            return
        self.events.publish("local_asr.ready", self.asr.snapshot())

        last_reg = 0.0
        while not self._stop.is_set():
            if not self.spark.configured:
                self._stop.wait(2.0)
                continue
            now = time.time()
            cid = self.effective_client_instance
            if now - last_reg >= 8.0:
                status, _ = self.spark.post("/local-asr/register", {
                    "client_instance": cid,
                    "available": True,
                    "model": self.asr.model,
                    "ms_per_audio_sec": self.asr.ms_per_audio_sec,
                }, timeout=4.0)
                if status == 200:
                    last_reg = now

            with self._state_lock:
                busy = self.pinebox_busy or self.lease_busy or (self.rtc_lease_id is not None)
                active = self.pinebox_active or (self.lease_id is not None) or (self.rtc_lease_id is not None) or ((self.win32.idle_seconds() or 99) < 30)

            delay = 0.03 if busy else (0.055 if active else 0.75)
            try:
                status, res = self.spark.post("/local-asr/poll", {"client_instance": cid}, timeout=4.0)
                if status == 200 and res.get("job_id") and res.get("audio_b64"):
                    raw = base64.b64decode(res["audio_b64"])
                    out = self.asr.transcribe_bytes(raw)
                    if out.get("ok"):
                        self.spark.post("/local-asr/submit", {
                            "client_instance": cid,
                            "job_id": res["job_id"],
                            "recording_id": res["recording_id"],
                            "text": str(out.get("text") or ""),
                            "model": str(out.get("model") or self.asr.model or "handy/local"),
                            "elapsed_ms": float(out.get("elapsed_ms") or 0.0),
                            "ms_per_audio_sec": float(out.get("ms_per_audio_sec") or self.asr.ms_per_audio_sec),
                        }, timeout=5.0)
                        self.events.publish("local_asr.transcribed", {
                            "job_id": res["job_id"],
                            "recording_id": res["recording_id"],
                            "chars": len(str(out.get("text") or "")),
                            "elapsed_ms": out.get("elapsed_ms"),
                            "model": out.get("model"),
                        })
                        delay = 0.05
            except Exception as exc:
                log.debug("local-asr poll error: %s", exc)
                delay = 1.5
            self._stop.wait(delay)

    # -- Standalone Pendant Live Link Loop (when PineBox Desktop is closed) --

    def enable_standalone_live_link(self) -> dict[str, Any]:
        if not self.spark.configured:
            return {"ok": False, "error": "spark_not_configured"}
        if self.pinebox_connected:
            return {"ok": True, "state": "delegated_to_pinebox", "note": "PineBox Desktop currently manages Live Link."}
        with self._state_lock:
            self.standalone_enabled = True
            if self.lease_id:
                return {"ok": True, "lease_id": self.lease_id, "state": self.lease_state}
        cid = self.effective_client_instance
        self.spark.post("/button-link/claim", {"client_instance": cid}, timeout=4.0)
        status, res = self.spark.post("/button-link/start", {
            "client_instance": cid,
            "silence_seconds": float(self.config.get("silence_seconds") or 1.5),
        }, timeout=5.0)
        if status == 200 and res.get("id"):
            with self._state_lock:
                self.lease_id = res["id"]
                self.lease_cursor = 0
                self.lease_state = str(res.get("state") or "armed")
                self.last_heartbeat_at = time.time()
            self.events.publish("status", {"state": self.lease_state, "standalone": True})
            return {"ok": True, "lease_id": res["id"], "state": self.lease_state}
        return {"ok": False, "status": status, "detail": res.get("detail") or "Could not arm Live Link."}

    def disable_standalone_live_link(self, keep_wanted: bool = False) -> dict[str, Any]:
        with self._state_lock:
            if not keep_wanted:
                self.standalone_enabled = False
            lease = self.lease_id
            self.lease_id = None
            self.lease_state = "disabled"
            self.lease_busy = False
        if lease and self.spark.configured:
            self.spark.post(f"/button-link/{lease}/stop", {"keep_wanted": keep_wanted}, timeout=4.0)
        self.events.publish("status", {"state": "disabled", "standalone": False})
        return {"ok": True, "state": "disabled"}

    def take_devices(self) -> tuple[int, dict[str, Any]]:
        """Make this computer the one the pendant and Nabu type into, and say whether they are there."""
        status, answer = self.spark.post("/button-link/here", {"client_instance": self.effective_client_instance}, timeout=5.0)
        if status == 200 and not answer.get("already_active"):
            # Pine Box Desktop sees by itself that it was chosen; without it, the loop below links up at once.
            self.last_claim_at = self.transferred_away_at = 0.0
        if status == 200 and answer.get("claimed"):
            self._nabu_here = True
            self._active_pc_checked_at = time.monotonic()
        return status, answer

    def _standalone_live_link_loop(self) -> None:
        # Give PineBox a short grace period on startup before claiming standalone
        self._stop.wait(4.0)
        while not self._stop.is_set():
            if not self.spark.configured:
                self._stop.wait(3.0)
                continue

            if self.pinebox_connected:
                self._stop.wait(1.0)
                continue

            if not self.standalone_enabled:
                self._stop.wait(1.0)
                continue

            with self._state_lock:
                lease = self.lease_id
                cursor = self.lease_cursor

            if not lease:
                idle = self.win32.idle_seconds()
                now = time.time()
                if idle is not None and idle >= 3.0:
                    self.user_was_idle = True
                if (idle is None or idle <= 2.0) and (now - self.last_claim_at >= 3.0) and (now - self.transferred_away_at >= 4.0):
                    self.last_claim_at = now
                    status, claim = self.spark.post("/button-link/claim", {"client_instance": self.effective_client_instance}, timeout=4.0)
                    if status == 200 and claim.get("claimed") and (claim.get("take_over") or self.standalone_enabled):
                        self.user_was_idle = False
                        self.enable_standalone_live_link()
                self._stop.wait(0.8)
                continue

            # Renew heartbeat every 5s
            now = time.time()
            if now - self.last_heartbeat_at >= 5.0:
                hb_status, hb = self.spark.post(f"/button-link/{lease}/heartbeat", {}, timeout=4.0)
                if hb_status != 200 or hb.get("closed"):
                    with self._state_lock:
                        self.lease_id = None
                        self.lease_busy = False
                        self.lease_state = "disabled"
                    if hb.get("reason") == "transferred":
                        self.transferred_away_at = time.time()
                    self._stop.wait(1.0)
                    continue
                self.last_heartbeat_at = now

            # Poll button-link events
            ev_status, page = self.spark.get(f"/button-link/{lease}/events?after={cursor}", timeout=4.0)
            if ev_status != 200 or page.get("closed"):
                with self._state_lock:
                    self.lease_id = None
                    self.lease_busy = False
                    self.lease_state = "disabled"
                if page.get("reason") == "transferred":
                    self.transferred_away_at = time.time()
                self._stop.wait(1.0)
                continue

            next_cursor = max(cursor, int(page.get("next_cursor") or 0))
            new_state = str(page.get("state") or self.lease_state)
            with self._state_lock:
                self.lease_cursor = next_cursor
                self.lease_state = new_state
                self.lease_busy = new_state in ("recording", "processing")
                if new_state == "recording":
                    self.capture_mute.hold("clip", 6.0)
                else:
                    self.capture_mute.release("clip")

            for ev in page.get("items") or []:
                ev_name = ev.get("event")
                payload = ev.get("payload") or {}
                if ev_name in ("recording.started", "recording.stopped", "processing", "history.requested"):
                    if ev_name in ("recording.started", "recording.stopped", "processing"):
                        with self._state_lock:
                            self.lease_busy = True
                    if ev_name == "history.requested":
                        # Trigger fast Page-1 sync on double-tap even in standalone mode!
                        self.spark.post("/sync", {}, timeout=3.0)
                    self.events.publish(ev_name, payload)
                elif ev_name == "transcript.final":
                    with self._state_lock:
                        self.lease_busy = False
                    text = format_dialogue(str(payload.get("text") or ""))
                    if text:
                        now_local = time.time()
                        srv_time = page.get("server_time")
                        offset = (float(srv_time) - now_local) if isinstance(srv_time, (int, float)) else 0.0
                        recv_srv = now_local + offset
                        fg = self.win32.foreground_info()
                        t_probe0 = time.perf_counter()
                        probe_ms = 0.0
                        paste_ms = 0.0
                        delivery = "clipboard"
                        if not payload.get("clipboard_only"):
                            probe = self.win32.probe_paste_target()
                            probe_ms = round((time.perf_counter() - t_probe0) * 1000.0, 1)
                            if probe.get("ok") and probe.get("editable") and probe.get("target"):
                                t_paste0 = time.perf_counter()
                                res = self.win32._helper_request({"op": "paste", "target": probe["target"], "text": text + " "}, timeout=8.0)
                                paste_ms = round((time.perf_counter() - t_paste0) * 1000.0, 1)
                                if res.get("ok"):
                                    delivery = "inserted"
                                else:
                                    self.win32.set_clipboard(text)
                                    delivery = "clipboard_fallback"
                            else:
                                self.win32.set_clipboard(text)
                        else:
                            self.win32.set_clipboard(text)
                        delivered_srv = time.time() + offset
                        sid = str(payload.get("session_id") or "")
                        if sid:
                            self.words_delivered(sid, delivery, fg.get("hwnd"))
                            self.spark.post("/profiler/delivery", {
                                "session_id": sid,
                                "client_received_at": recv_srv,
                                "delivered_at": delivered_srv,
                                "probe_ms": probe_ms,
                                "paste_ms": paste_ms,
                                "delivery_mode": delivery,
                                "client_name": "PineLink@" + socket.gethostname(),
                                "target_app": self._went_to(fg),
                            }, timeout=3.0)
                        self.last_transcript = {
                            "at": time.time(),
                            "session_id": sid,
                            "recording_id": payload.get("recording_id"),
                            "text": text,
                            "delivery": delivery,
                            "probe_ms": probe_ms,
                            "paste_ms": paste_ms,
                        }
                        self.events.publish("transcript.final", self.last_transcript)
                        self.events.publish("profiler.update", {"session_id": sid, "delivery": delivery})

            self._stop.wait(0.06 if self.lease_busy else 0.15)

    # -- Real-Time RTC Stream (0ms Post-Speech BLE Wait) -------------------

    def set_auto_walkup_rtc(self, enabled: bool) -> dict[str, Any]:
        val = bool(enabled)
        with self._state_lock:
            self.auto_walkup_rtc = val
            self._rtc_manual_pause_until = 0.0
            self._rtc_retry_after = 0.0
        # Persist preference to %APPDATA%\PineLink\config.json
        try:
            cfg_file = pinelink_data_dir() / "config.json"
            saved = json.loads(cfg_file.read_text(encoding="utf-8")) if cfg_file.is_file() else {}
            if not isinstance(saved, dict):
                saved = {}
            saved["auto_walkup_rtc"] = val
            cfg_file.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
        if not val and self._rtc_auto_started and self.rtc_lease_id:
            self.stop_rtc_stream(manual=False)
        self.events.publish("rtc.state", self.rtc_status())
        return self.rtc_status()

    def _walkup_rtc_loop(self) -> None:
        """Automatically engage 0ms-BLE Real-Time Stream when walking up to this PC."""
        was_away = True
        self._stop.wait(3.0)
        while not self._stop.is_set():
            try:
                idle = self.win32.idle_seconds()
                if idle is None:
                    self._stop.wait(1.0)
                    continue
                if idle >= self.rtc_idle_pause_seconds:
                    was_away = True
                    # Walked away from this computer -> release RTC to save Clip battery
                    # and let ButtonLink handle outdoor/walking recordings cleanly.
                    with self._state_lock:
                        auto_active = bool(self.rtc_lease_id and self._rtc_auto_started)
                    if auto_active:
                        log.info("Walk-away idle (%.1fs); releasing auto Real-Time Stream", idle)
                        self.stop_rtc_stream(manual=False)
                    self._stop.wait(1.0)
                    continue

                if idle <= 1.5 and self.auto_walkup_rtc and self.spark.configured:
                    now = time.time()
                    with self._state_lock:
                        already_streaming = bool(self.rtc_lease_id) or (self.local_ble is not None and self.local_ble.streaming)
                        paused_manually = (not was_away) and (now < self._rtc_manual_pause_until)
                        in_backoff = now < self._rtc_retry_after
                    if not already_streaming and not paused_manually and not in_backoff:
                        # Check if Clip is online & IDLE on Spark before claiming RTC
                        st, dev = self.spark.get(self.spark.status_route(), timeout=2.5)
                        items = (dev.get("items") or []) if (st == 200 and isinstance(dev, dict)) else []
                        clip = items[0] if items else {}
                        clip_connected = bool(clip.get("connected"))
                        clip_state = str((clip.get("status") or {}).get("state") or "").upper()
                        if clip_connected and clip_state == "IDLE":
                            log.info("Walk-up detected on this PC (idle=%.1fs); engaging 0ms-BLE Real-Time Stream", idle)
                            res = self.start_rtc_stream(auto_started=True)
                            if res.get("ok"):
                                was_away = False
                            else:
                                with self._state_lock:
                                    self._rtc_retry_after = time.time() + 8.0
                        else:
                            with self._state_lock:
                                self._rtc_retry_after = time.time() + 4.0
                    elif already_streaming:
                        was_away = False
            except Exception as exc:
                log.debug("Walk-up RTC loop check skipped: %s", exc)
            self._stop.wait(0.6)

    def rtc_status(self) -> dict[str, Any]:
        with self._state_lock:
            local_ble_on = bool(self.local_ble and self.local_ble.streaming)
            return {
                "ok": True,
                "active": bool(self.rtc_lease_id) or local_ble_on,
                "transport": "local_pc_ble" if local_ble_on else ("spark_ble_rtc" if self.rtc_lease_id else "idle"),
                "lease_id": self.rtc_lease_id,
                "state": "streaming_local_ble" if local_ble_on else self.rtc_state,
                "silence_seconds": self.rtc_silence,
                "auto_walkup_rtc": self.auto_walkup_rtc,
                "error": self.rtc_error,
            }

    def start_rtc_stream(self, silence_seconds: float | None = None, auto_started: bool = False) -> dict[str, Any]:
        if not self.spark.configured:
            return {"ok": False, "error": "spark_unconfigured"}
        sil = self.rtc_silence
        if silence_seconds is not None:
            sil = max(0.25, min(4.0, float(silence_seconds)))
            self.rtc_silence = sil
        with self._state_lock:
            if self.rtc_lease_id:
                return self.rtc_status()
            yield_lease = self.lease_id
            self.lease_id = None
            self.lease_state = "rtc_streaming"
            self.rtc_state = "starting"
            self.rtc_error = None
            self._rtc_auto_started = auto_started
            if not auto_started:
                self._rtc_manual_pause_until = 0.0
        self.events.publish("rtc.state", {"active": False, "state": "starting", "auto_walkup_rtc": self.auto_walkup_rtc})
        if yield_lease:
            self.spark.post(f"/button-link/{yield_lease}/stop", {"keep_wanted": True}, timeout=3.0)

        st, res = self.spark.post("/live-link/start", {
            "mode": "dictation",
            "silence_seconds": sil,
            "preempt_button": True,
        }, timeout=28.0)
        if st != 200 or not res.get("id"):
            err = str(res.get("detail") or res.get("error") or f"HTTP {st}")
            with self._state_lock:
                self.rtc_state = "error"
                self.rtc_error = err
            self.events.publish("rtc.state", {"active": False, "state": "error", "error": err, "auto_walkup_rtc": self.auto_walkup_rtc})
            return {"ok": False, "error": err, "status": st}

        lease_id = str(res["id"])
        self._rtc_stop_ev.clear()
        with self._state_lock:
            self.rtc_lease_id = lease_id
            self.rtc_cursor = 0
            self.rtc_state = "listening"
            self.rtc_error = None
        t = threading.Thread(target=self._rtc_stream_loop, args=(lease_id,), name="pinelink-rtc-stream", daemon=True)
        self._rtc_thread = t
        t.start()
        self.events.publish("rtc.state", self.rtc_status())
        return self.rtc_status()

    def stop_rtc_stream(self, manual: bool = True) -> dict[str, Any]:
        with self._state_lock:
            lease_id = self.rtc_lease_id
            self.rtc_lease_id = None
            self.rtc_state = "idle"
            self.rtc_error = None
            self._rtc_auto_started = False
            if manual:
                self._rtc_manual_pause_until = time.time() + 180.0
        self._rtc_stop_ev.set()
        if lease_id and self.spark.configured:
            self.spark.post(f"/live-link/{lease_id}/stop", {}, timeout=10.0)
        self.events.publish("rtc.state", self.rtc_status())
        return self.rtc_status()

    def _rtc_stream_loop(self, lease_id: str) -> None:
        last_hb = time.time()
        cursor = 0
        try:
            while not self._stop.is_set() and not self._rtc_stop_ev.is_set():
                with self._state_lock:
                    if self.rtc_lease_id != lease_id:
                        return
                now = time.time()
                if now - last_hb >= 5.0:
                    st_hb, hb = self.spark.post(f"/live-link/{lease_id}/heartbeat", {}, timeout=5.0)
                    if st_hb != 200 or hb.get("closed"):
                        break
                    last_hb = now
                st, page = self.spark.get(f"/live-link/{lease_id}/events?after={cursor}", timeout=6.0)
                if st != 200:
                    break
                cursor = int(page.get("next_cursor") or cursor)
                new_state = str(page.get("state") or "listening")
                with self._state_lock:
                    if self.rtc_lease_id == lease_id:
                        self.rtc_cursor = cursor
                        self.rtc_state = new_state

                for ev in page.get("items") or []:
                    ev_name = ev.get("event")
                    payload = ev.get("payload") or {}
                    if ev_name in ("segment.started", "segment.processing"):
                        with self._state_lock:
                            if self.rtc_lease_id == lease_id:
                                self.rtc_state = "listening" if ev_name == "segment.started" else "transcribing"
                        self.events.publish("rtc.state", {"active": True, "state": self.rtc_state, "lease_id": lease_id})
                    elif ev_name == "segment.final":
                        text = format_dialogue(str(payload.get("text") or ""))
                        seg_id = str(payload.get("segment_id") or "")
                        if text:
                            now_local = time.time()
                            srv_time = page.get("server_time")
                            offset = (float(srv_time) - now_local) if isinstance(srv_time, (int, float)) else 0.0
                            recv_srv = now_local + offset
                            fg = self.win32.foreground_info()
                            t_probe0 = time.perf_counter()
                            probe = self.win32.probe_paste_target()
                            probe_ms = round((time.perf_counter() - t_probe0) * 1000.0, 1)
                            paste_ms = 0.0
                            delivery = "clipboard"
                            if probe.get("ok") and probe.get("editable") and probe.get("target"):
                                t_paste0 = time.perf_counter()
                                res = self.win32._helper_request(
                                    {"op": "paste", "target": probe["target"], "text": text + " "},
                                    timeout=8.0,
                                )
                                paste_ms = round((time.perf_counter() - t_paste0) * 1000.0, 1)
                                if res.get("ok"):
                                    delivery = "inserted"
                                else:
                                    self.win32.set_clipboard(text)
                                    delivery = "clipboard_fallback"
                            else:
                                self.win32.set_clipboard(text)
                            delivered_srv = time.time() + offset
                            if seg_id:
                                self.words_delivered(seg_id, delivery, fg.get("hwnd"))
                                self.spark.post("/profiler/delivery", {
                                    "session_id": seg_id,
                                    "client_received_at": recv_srv,
                                    "delivered_at": delivered_srv,
                                    "probe_ms": probe_ms,
                                    "paste_ms": paste_ms,
                                    "delivery_mode": "rtc_" + delivery,
                                    "client_name": "PineLink-RTC@" + socket.gethostname(),
                                    "target_app": self._went_to(fg),
                                }, timeout=3.0)
                            self.last_transcript = {
                                "at": time.time(),
                                "session_id": seg_id,
                                "text": text,
                                "delivery": "rtc_" + delivery,
                                "probe_ms": probe_ms,
                                "paste_ms": paste_ms,
                            }
                            self.events.publish("transcript.final", self.last_transcript)
                            self.events.publish("profiler.update", {"session_id": seg_id, "delivery": "rtc_" + delivery})

                if page.get("closed"):
                    # If user manually stopped RTC via Clip button, pause auto-walkup
                    # briefly so they can double-tap Clipboard History or record to SD.
                    if page.get("reason") in ("device_ended", "stopped"):
                        with self._state_lock:
                            self._rtc_manual_pause_until = max(self._rtc_manual_pause_until, time.time() + 20.0)
                    break
                self._rtc_stop_ev.wait(0.045)
        except Exception as exc:
            log.warning("PineLink RTC stream loop ended: %s", exc)
            with self._state_lock:
                self.rtc_error = str(exc)[:200]
        finally:
            with self._state_lock:
                if self.rtc_lease_id == lease_id:
                    self.rtc_lease_id = None
                    self.rtc_state = "idle"
            self.events.publish("rtc.state", {"active": False, "state": "idle"})

    # -- Public Status -----------------------------------------------------

    def status_payload(self) -> dict[str, Any]:
        pb_connected = self.pinebox_connected
        with self._state_lock:
            mode = "rtc_streaming" if self.rtc_lease_id else ("pinebox_shared" if pb_connected else ("standalone_armed" if self.lease_id else "standalone_idle"))
            lease_state = "delegated_to_pinebox" if pb_connected else self.lease_state
            lease_active = bool(self.lease_id)
            rtc_active = bool(self.rtc_lease_id)
            rtc_state = self.rtc_state
        return {
            "ok": True,
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "pid": os.getpid(),
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "listen": f"http://{self.config['host']}:{self.config['port']}",
            "client_instance": self.effective_client_instance,
            "spark_configured": self.spark.configured,
            "spark_url": self.spark.base_url,
            "pinebox_connected": pb_connected,
            "native_history_overlay": self.native_overlay_active,
            "mode": mode,
            "standalone_live_link": self.standalone_enabled,
            "live_link_active": lease_active,
            "live_link_state": lease_state,
            "rtc_active": rtc_active,
            "rtc_state": rtc_state,
            "rtc_silence_seconds": self.rtc_silence,
            "auto_walkup_rtc": self.auto_walkup_rtc,
            "nabu_mode": self.nabu_mode,
            "nabu_dictation_active": self.nabu_mode == "dictation",
            "local_ble": self.local_ble.status() if self.local_ble else {"available": False},
            "idle_seconds": self.win32.idle_seconds(),
            "local_asr": self.asr.snapshot(),
            "library_backup": self.library_backup.status() if self.library_backup else {"state": "off"},
            "last_transcript": self.last_transcript,
        }


# ---------------------------------------------------------------------------
# Local HTTP + SSE Server (127.0.0.1:8189)
# ---------------------------------------------------------------------------

def make_handler(service: PineLinkService):
    class PineLinkHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            log.debug("%s - %s", self.address_string(), fmt % args)

        def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass

        def _read_body(self, limit: int = 32 * 1024 * 1024) -> bytes:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return b""
            if length > limit:
                raise ValueError("Payload too large")
            return self.rfile.read(length)

        def _read_json(self) -> dict[str, Any]:
            raw = self._read_body()
            if not raw:
                return {}
            val = json.loads(raw.decode("utf-8"))
            if not isinstance(val, dict):
                raise ValueError("JSON object expected")
            return val

        def _notebook(self, method: str, path: str, query: str = "") -> None:
            """The notebook window, signed in with this PC's key.

            It shows everything ever said, so unlike the routes below it answers only
            its own page: other web pages and other host names are turned away."""
            port = self.server.server_address[1]
            own = {f"127.0.0.1:{port}", f"localhost:{port}"}
            origin = self.headers.get("Origin")
            if (self.headers.get("Host") not in own or (origin and origin not in {"http://" + h for h in own})
                    or (self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")
                        # The empty page itself may be gone to from its other address.
                        and not (method == "GET" and path == "/notebook" and self.headers.get("Sec-Fetch-Dest") == "document"))):
                self._send_raw(403, b'{"detail":"Only the notebook window may use this"}')
                return
            if path == "/notebook/api/local/session":
                if method == "GET":
                    status, answer = 200, service.notebook_session_status()
                elif method == "POST":
                    status, answer = service.start_notebook_session(self._read_json().get("open") is True)
                else:
                    status, answer = 405, {"detail": "Method not allowed"}
                self._send_raw(status, json.dumps(answer).encode("utf-8"))
                return
            if not service.spark.is_direct_pinespeak:
                self._send_raw(503, b'{"detail":"PineLink is not connected directly to PineSpeak yet"}')
                return
            if path == "/report":
                status, raw, kind = service.spark.fetch("GET", "/notebook/report", raw_path=True)
            elif path == "/notebook":
                status, raw, kind = service.spark.fetch("GET", "/notebook", raw_path=True)
                raw = raw.replace(b'name="notebook-api" content=""', b'name="notebook-api" content="/notebook/api"')
            else:
                sub = path[len("/notebook/api"):]
                if sub in ("/local/models", "/local/models/import", "/local/models/copy"):
                    bridge = getattr(service, "models", None)
                    if bridge is None:
                        self._send_raw(503, b'{"detail":"Update PineLink on this computer to use Blender models"}')
                        return
                    try:
                        if sub == "/local/models" and method == "GET":
                            answer = bridge.status()
                        elif method == "POST" and sub != "/local/models":
                            asked = self._read_json()
                            answer = (bridge.import_buffer(asked.get("page"), asked.get("buffer"), asked.get("prefer_token")) if sub.endswith("/import")
                                      else bridge.copy(asked.get("file"), asked.get("target", "blender"), asked.get("destination"), asked.get("buffer")))
                        else:
                            self._send_raw(405, b'{"detail":"Method not allowed"}')
                            return
                        status = 200
                    except (ValueError, OSError) as exc:
                        status, answer = 422, {"detail": str(exc)}
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub == "/local/folder" and method == "POST":
                    status, answer = service.show_note_files(self._read_json().get("id"))
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub == "/local/goto":  # an entry to show, left by the tray for the window
                    if method == "POST":
                        service.notebook_goto, service.notebook_draw = self._read_json().get("id"), None
                    going = {"id": getattr(service, "notebook_goto", None), "draw": getattr(service, "notebook_draw", None)}
                    if method == "GET":
                        service.notebook_goto = service.notebook_draw = None
                    self._send_raw(200, json.dumps(going).encode("utf-8"))
                    return
                if sub == "/local/settings":  # the window's own settings, for when it gets a browser profile of its own
                    kept = pinelink_data_dir() / "notebook-settings.json"
                    if method == "POST":
                        asked = {str(k): str(v) for k, v in self._read_json().items() if str(k).startswith("notebook.")}
                        draft = kept.with_suffix(".new")
                        draft.write_text(json.dumps(asked), encoding="utf-8")
                        os.replace(draft, kept)
                    try:
                        raw = kept.read_bytes()
                    except OSError:
                        raw = b"{}"
                    self._send_raw(200, raw)
                    return
                if sub == "/local/report":  # what the programs on this computer take; doing something about it is always a choice made there
                    if service.report is None:
                        self._send_raw(404, b'{"detail":"This is for Windows"}')
                        return
                    try:
                        status, answer = 200, service.report.do(self._read_json()) if method == "POST" else service.report.look()
                    except (ValueError, OSError) as exc:
                        status, answer = 409, {"detail": str(exc)}
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub == "/local/report/open" and method == "POST":
                    try:
                        service.report.show()
                        self._send_raw(200, b'{"ok":true}')
                    except (ValueError, OSError, AttributeError) as exc:
                        self._send_raw(409, json.dumps({"detail": str(exc)}).encode("utf-8"))
                    return
                if sub == "/local/export":  # PineNote for a Mac, from the widget's menu
                    try:
                        status, answer = 200, service.exports.start(str(self._read_json().get("kind"))) if method == "POST" else dict(service.exports.now)
                    except ValueError as exc:
                        status, answer = 422, {"detail": str(exc)}
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub == "/local/share-copied" and method == "POST":  # Ctrl+V over the widget
                    try:
                        status, answer = 200, service.share_copied()
                    except OSError as exc:
                        status, answer = 503, {"detail": f"Try again: {exc}"}
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub == "/local/copy" and method == "POST":
                    asked = self._read_json()
                    status, answer = service.copy_board_files(asked.get("id"), asked.get("file"), asked.get("files"), asked.get("whole") is True, asked.get("text"))
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if ((method == "POST" and sub in ("/notebook/board", "/notebook/pages/import"))
                        or (method == "GET" and (re.fullmatch(r"/notebook/(?:files|videos/file)/[0-9a-f]{32}", sub)
                            or re.fullmatch(r"/notebook/(?:(?:pages/[^/]+|books/[0-9a-f]{32})/bundle|folders/[^/]+/files/.+)", sub)))):
                    self._pass_through(method, sub + ("?" + query if query else ""))
                    return
                if sub == "/local/open" and method == "POST":  # clicking the title of Clipboard History
                    page = self._read_json().get("id")
                    if isinstance(page, str) and re.fullmatch(r"[a-z]+:[A-Za-z0-9_-]{1,90}", page):
                        service.notebook_goto, service.notebook_draw = page, None
                    service.events.publish("notebook.open", {"source": "history"})
                    self._send_raw(200, b'{"ok":true}')
                    return
                if sub == "/local/mute":  # what goes quiet on this PC while the pendant or Nabu records; the same switches as in the bubble
                    asked = self._read_json() if method == "POST" else {}
                    try:
                        answer = service.capture_mute_request({k: asked[k] for k in ("enabled", "microphone", "screenshot", "screenshot_then", "screenshot_when", "talkback", "document", "sound_name", "area") if k in asked})
                    except ValueError as exc:
                        self._send_raw(409, json.dumps({"detail": str(exc)}).encode("utf-8"))
                        return
                    self._send_raw(200, json.dumps(answer).encode("utf-8"))
                    return
                if sub == "/local/windows" and method == "GET":  # what a repeated capture can be locked on to
                    self._send_raw(200, json.dumps({"items": [{**{k: o[k] for k in ("hwnd", "left", "top", "width", "height", "sides")}, "name": program_name(o["path"])} for o in open_windows()]}).encode("utf-8"))
                    return
                if sub == "/local/snip":  # one picture of a window or region, for the page: taken at once, made into a file when it is fetched
                    if method == "GET":
                        got, service.snipped = getattr(service, "snipped", None), None
                        if got is None:
                            self._send_raw(404, b'{"detail":"There is no picture"}')
                        else:
                            self._send_raw(200, screen_png(*got[2:]), "image/png")
                        return
                    area = clean_area(self._read_json().get("area"))
                    if area is None:
                        self._send_raw(409, b'{"detail":"That window or region is gone"}')
                        return
                    try:
                        one = find_window(area) if area["kind"] == "window" else area
                        if one is None:
                            raise OSError("that window is closed or minimized")
                        service.snipped = grab_window(one) if area["kind"] == "window" else grab_region(area["left"], area["top"], area["width"], area["height"])
                    except OSError as exc:
                        self._send_raw(409, json.dumps({"detail": f"No picture was taken: {exc}"}).encode("utf-8"))
                        return
                    self._send_raw(200, b'{"taken":true}')
                    return
                if sub == "/local/film" and method == "GET":  # a StageFright recording, for a page
                    try:
                        name, film = service.films.of(urllib.parse.parse_qs(query).get("id", [""])[0][:200])
                    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
                        said = str(exc) if isinstance(exc, ValueError) else "This recording could not be made into an MP4"
                        self._send_raw(409, json.dumps({"detail": said}).encode("utf-8"))
                        return
                    self._send_raw(200, film, "video/mp4")
                    return
                if sub == "/local/widgets" and method == "GET":  # other small windows on the desktop, for making PineSpeak's as large
                    self._send_raw(200, json.dumps({"items": small_windows()}).encode("utf-8"))
                    return
                if sub == "/local/update" and method == "GET":  # the red ring round the widget
                    self._send_raw(200, json.dumps(service.update_state()).encode("utf-8"))
                    return
                if sub == "/local/here" and method == "POST":  # the mouse is on the widget
                    status, answer = service.take_devices()
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub == "/local/rebuild":  # F5: this program is replaced as well, so a helper does it
                    status, answer = service.rebuild_request(method)
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub in ("/local/anxiety/sound", "/local/anxiety/path") and method == "GET":
                    asked = urllib.parse.parse_qs(query)
                    path = service.anxiety.path(asked.get("id", [service.anxiety.settings["sound"]])[0], "whole" in asked)
                    if not path:
                        self._send_raw(404, b'{"detail":"There is no such sound"}')
                    elif sub.endswith("path"):
                        self._send_raw(200, json.dumps({"path": str(path)}).encode("utf-8"))
                    else:
                        self._send_raw(200, path.read_bytes(), "audio/mpeg")
                    return
                if sub == "/local/anxiety":
                    status, answer = service.anxiety_request(method, self._read_json() if method == "POST" else {})
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub.startswith("/local/voice"):
                    status, answer = service.voice_request(sub, method, query, self._read_json() if method == "POST" else {})
                    self._send_raw(status, json.dumps(answer).encode("utf-8"))
                    return
                if sub in ("/notebook/camera/live", "/notebook/radio/live") and method == "GET":
                    self._live(sub + ("?" + query if query else ""))
                    return
                if sub == "/local/log" and method == "GET":
                    self._send_raw(200, json.dumps(recent_log.after(urllib.parse.parse_qs(query).get("after", [""])[0])).encode("utf-8"))
                    return
                if not re.match(r"/(?:notebook|commands)(?:/|$)", sub):
                    self._send_raw(404, b'{"detail":"Not found"}')
                    return
                if sub == "/notebook/people" and method == "GET":
                    service.meet_open_chats()
                media = sub in ("/notebook/products", "/notebook/camera/cut", "/notebook/camera/clip")  # pictures, clips and recordings
                try:
                    body = self._read_body((64 if media else 4) * 1024 * 1024) if method == "POST" else None
                except ValueError:
                    self._send_raw(413, b'{"detail":"That is too large to send"}')
                    return
                if method == "POST" and sub.startswith("/notebook/pages"):  # who changed it: Spark knows only that it was a computer with PineLink
                    query = (query + "&" if query else "") + urllib.parse.urlencode({"pc": socket.gethostname()[:80]})
                more = {"timeout": 200.0} if media or sub in ("/notebook/videos/about", "/notebook/videos/picture") else {"timeout": 3600.0} if re.fullmatch(r"/notebook/files/[0-9a-f]{32}/words", sub) else {}
                status, raw, kind = service.spark.fetch(method, sub + ("?" + query if query else ""), body, **more)
            self._send_raw(status, raw, kind)

        def _names_right(self) -> None:
            """Texts with the products' names and the taught words written right, for programs on this PC such as vidBox."""
            port = self.server.server_address[1]
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"} or self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
                self._send_raw(403, b'{"detail":"Not allowed"}')
                return
            if not service.spark.is_direct_pinespeak:
                self._send_raw(503, b'{"detail":"PineLink is not connected directly to PineSpeak yet"}')
                return
            status, answer = service.spark.post("/notebook/names", {"texts": self._read_json().get("texts")}, timeout=20.0)
            self._send_json(answer if status == 200 else {"detail": "The texts were not corrected"}, status or 503)

        def _send_to_pine(self, path: str, query: str) -> None:
            """Only programs on this PC and the extension may send; web pages always name themselves and are turned away."""
            port, origin = self.server.server_address[1], self.headers.get("Origin")
            local = origin is None and self.headers.get("Sec-Fetch-Site") is None
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"} or not (local or origin == EXTENSION_ORIGIN):
                self._send_raw(403, b'{"detail":"Not allowed"}')
                return
            if not service.spark.is_direct_pinespeak:
                self._send_raw(503, b'{"detail":"PineLink is not connected directly to PineSpeak yet"}')
                return
            try:
                if path == "/send/file":
                    asked = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
                    length = int(self.headers.get("Content-Length") or "0")
                    self.close_connection = True

                    def parts():
                        left = length
                        while left > 0:
                            part = self.rfile.read(min(left, 1 << 20))
                            if not part:
                                raise OSError("the browser stopped sending")
                            left -= len(part)
                            yield part
                    answer = {"id": service.sender.file(parts(), length, asked.get("name") or "From the web", asked)["id"]}
                else:
                    asked = self._read_json()
                    if path == "/send/details":
                        answer = {"id": service.sender.details(asked)["id"]}
                    elif asked.get("paths"):
                        if not local:  # a browser never needs to name files on this PC
                            self._send_raw(403, b'{"detail":"Not allowed"}')
                            return
                        service.sender.paths([str(p) for p in asked["paths"]][:1000])
                        answer = {"ok": True}
                    else:
                        service.sender.words(asked)
                        answer = {"ok": True}
            except (ValueError, RuntimeError) as exc:
                self._send_raw(422, json.dumps({"detail": str(exc)}).encode("utf-8"))
                return
            self._send_raw(200, json.dumps(answer).encode("utf-8"))

        def _live(self, route: str) -> None:
            """A camera's moving picture or the radio, each part handed on the moment it is there."""
            self.close_connection = True
            try:
                resp = service.spark.stream("GET", route, None, {"X-Pine-Live": "1"}, timeout=20.0)
            except (http.client.HTTPException, OSError):
                self._send_raw(503, b'{"detail":"Spark is not answering"}')
                return
            try:
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.getheader("Content-Type") or "application/octet-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                while part := resp.read1(1 << 16):
                    self.wfile.write(part)
            except (http.client.HTTPException, OSError):
                pass  # the window closed it
            finally:
                resp.connection.close()

        def _pass_through(self, method: str, route: str) -> None:
            """Files of any size, handed on as they come, so a film can also be played from any point."""
            self.close_connection = True
            length = int(self.headers.get("Content-Length") or "0") if method == "POST" else 0

            def parts():
                left = length
                while left > 0:
                    part = self.rfile.read(min(left, 1 << 20))
                    if not part:
                        raise OSError("the window stopped sending")
                    left -= len(part)
                    yield part
            headers = {"Content-Length": str(length), "Content-Type": "application/octet-stream"} if method == "POST" else {
                k: self.headers[k] for k in ("Range", "If-Range") if self.headers.get(k)}
            try:
                resp = service.spark.stream(method, route, parts() if method == "POST" else None, headers, timeout=120.0)
            except (http.client.HTTPException, OSError):
                self._send_raw(503, b'{"detail":"Spark did not take the file. Try again."}' if method == "POST" else b'{"detail":"Spark is not answering"}')
                return
            try:
                self.send_response(resp.status)
                for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition", "Content-Security-Policy", "ETag"):
                    if resp.getheader(name):
                        self.send_header(name, resp.getheader(name))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Cache-Control", "no-store" if method == "POST" else "private, max-age=3600")
                self.end_headers()
                shutil.copyfileobj(resp, self.wfile, 1 << 18)
            except (http.client.HTTPException, OSError):
                pass  # the window closed, or jumped to another point in the film
            finally:
                resp.connection.close()
            if method == "POST" and resp.status == 200 and service.library_backup:
                service.library_backup.wake.set()

        def _send_raw(self, status: int, raw: bytes, kind: str = "application/json") -> None:
            if status != 200:  # a turned-away body may still be unread
                self.close_connection = True
            try:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
                self.wfile.write(raw)
            except OSError:
                pass

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/health"):
                self._send_json({
                    "ok": True,
                    "service": SERVICE_NAME,
                    "version": SERVICE_VERSION,
                    "ready": service.asr.ready,
                    "loading": service.asr.loading,
                    "model": service.asr.model,
                    "provider": service.asr.provider,
                    "execution_providers": service.asr.execution_providers,
                    "ms_per_audio_sec": service.asr.ms_per_audio_sec,
                    "pinebox_connected": service.pinebox_connected,
                    "native_history_overlay": service.native_overlay_active,
                    "spark_configured": service.spark.configured,
                    "notebook_linked": service.spark.is_direct_pinespeak,
                    "notebook_ready": service._notebook_ready,
                    "notebook_active_pc": service._nabu_here and time.monotonic() - service._active_pc_checked_at < 10.0,
                    "live_link_state": "delegated_to_pinebox" if service.pinebox_connected else service.lease_state,
                    "rtc_active": bool(service.rtc_lease_id) or bool(service.local_ble and service.local_ble.streaming),
                    "rtc_state": "streaming_local_ble" if (service.local_ble and service.local_ble.streaming) else service.rtc_state,
                    "rtc_error": service.rtc_error,
                    "rtc_silence_seconds": service.rtc_silence,
                    "auto_walkup_rtc": service.auto_walkup_rtc,
                    "nabu_mode": service.nabu_mode,
                    "nabu_dictation_active": service.nabu_mode == "dictation",
                    "local_ble_available": bool(service.local_ble and service.local_ble.available),
                    "local_ble_connected": bool(service.local_ble and service.local_ble.connected),
                })
                return

            if path == "/rtc/status":
                self._send_json(service.rtc_status())
                return

            if path == "/nabu/status":
                st, data = service.spark.get("/nabu/status", timeout=5.0)
                if st == 200 and isinstance(data, dict):
                    service.nabu_mode = str(data.get("mode") or service.nabu_mode)
                self._send_json(data, st)
                return

            if path == "/wifi/status":
                q = "?query=1" if qs.get("query", ["0"])[0] in ("1", "true", "yes") else ""
                st, data = service.spark.get("/wifi/status" + q, timeout=10.0)
                self._send_json(data, st)
                return

            if path == "/wifi/pc-network":
                self._send_json({"ok": True, **service.win32.pc_wifi_info()})
                return

            if path == "/ble/status":
                self._send_json({"ok": True, **(service.local_ble.status() if service.local_ble else {"available": False})})
                return

            if path == "/status":
                payload = service.status_payload()
                if service.spark.configured:
                    st, dev = service.spark.get(service.spark.status_route(), timeout=3.0)
                    if st == 200:
                        if service.spark.is_direct_pinespeak and isinstance(dev, dict) and isinstance(dev.get("items"), list):
                            dev = {
                                **dev,
                                "service_connected": True,
                                "connected": any(isinstance(i, dict) and i.get("connected") is True for i in dev["items"]),
                            }
                        payload["clip"] = dev
                self._send_json(payload)
                return

            if path in ("/notebook", "/report") or path.startswith("/notebook/api/"):
                self._notebook("GET", path, parsed.query)
                return

            if path.startswith("/api/pinespeak/"):
                sub = path[len("/api/pinespeak"):]
                allowed = (
                    sub == "/status"
                    or sub == "/devices"
                    or sub == "/tags"
                    or sub == "/history"
                    or sub.startswith("/history/")
                    or sub.startswith("/button-link")
                    or sub.startswith("/live-link")
                    or sub.startswith("/profiler/")
                    or sub.startswith("/entries")
                    or sub.startswith("/jobs")
                    or sub.startswith("/sessions")
                    or sub.startswith("/wifi")
                    or sub.startswith("/nabu")
                    or sub.startswith("/vocabulary")
                    or sub == "/gestures"
                )
                if not allowed:
                    self._send_json({"ok": False, "error": "route_not_proxied"}, 404)
                    return
                target_sub = service.spark.status_route() if sub == "/status" else sub
                if parsed.query:
                    target_sub = target_sub + "?" + parsed.query
                st, data = service.spark.get(target_sub, timeout=8.0)
                if sub == "/status" and st == 200 and service.spark.is_direct_pinespeak and isinstance(data, dict) and isinstance(data.get("items"), list):
                    data = {
                        **data,
                        "service_connected": True,
                        "connected": any(isinstance(i, dict) and i.get("connected") is True for i in data["items"]),
                    }
                    clip = next((i for i in data["items"] if isinstance(i, dict) and i.get("id") == "Clip_B1FB"), None)
                    if clip and isinstance(clip.get("automation"), dict):
                        data["automation"] = clip["automation"]
                self._send_json(data, st)
                return

            if path == "/models":
                self._send_json({
                    "ok": True,
                    "active_model": service.asr.model,
                    "execution_providers": service.asr.execution_providers,
                    "models": service.asr.discover_all(),
                })
                return

            if path == "/events":
                is_overlay = (qs.get("client", [""])[0] == "tray-overlay")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                if is_overlay:
                    service.register_overlay_client(+1)
                sub = service.events.subscribe()
                try:
                    hello = f"event: status\ndata: {json.dumps(service.status_payload())}\n\n".encode("utf-8")
                    self.wfile.write(hello)
                    self.wfile.flush()
                    while not service._stop.is_set():
                        try:
                            item = sub.get(timeout=15.0)
                            msg = f"event: {item['event']}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n".encode("utf-8")
                            self.wfile.write(msg)
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    service.events.unsubscribe(sub)
                    if is_overlay:
                        service.register_overlay_client(-1)
                return

            if path == "/history":
                limit = qs.get("limit", ["30"])[0]
                offset = qs.get("offset", ["0"])[0]
                q = qs.get("q", [""])[0]
                route = f"/history?limit={urllib.parse.quote(limit)}&offset={urllib.parse.quote(offset)}&q={urllib.parse.quote(q)}"
                st, data = service.spark.get(route, timeout=8.0)
                self._send_json(data, st)
                return

            m = re.fullmatch(r"/history/((?:recording|capture):[A-Za-z0-9_-]{1,80})", path)
            if m:
                st, data = service.spark.get(f"/history/{urllib.parse.quote(m.group(1))}", timeout=8.0)
                self._send_json(data, st)
                return

            m_aud = re.fullmatch(r"/recordings/([A-Za-z0-9_-]{1,80})/audio", path)
            if m_aud:
                rid = m_aud.group(1)
                st, raw_bytes, ctype = service.spark.get_bytes(f"/recordings/{urllib.parse.quote(rid)}/audio", timeout=20.0)
                if st != 200 or not raw_bytes:
                    self._send_json({"ok": False, "error": "audio_unavailable"}, st if st >= 400 else 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw_bytes)
                return

            if path == "/tags":
                st, data = service.spark.get("/tags", timeout=5.0)
                self._send_json(data, st)
                return

            if path == "/profiler":
                candidates = [
                    service.script_dir / "profiler.html",
                    service.script_dir.parent / "pinelink" / "profiler.html",
                    _localappdata_dir() / "PineLink" / "profiler.html",
                ]
                html_path = next((p for p in candidates if p.is_file()), None)
                if html_path is None:
                    self._send_json({"ok": False, "error": "profiler_ui_missing"}, 404)
                    return
                raw = html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/vendor/three.min.js":
                candidates = [
                    service.script_dir / "vendor" / "three.min.js",
                    service.script_dir / "three.min.js",
                    _localappdata_dir() / "PineLink" / "three.min.js",
                    _localappdata_dir() / "PineBoxDesktop" / "runner" / "desktop" / "vendor" / "three.min.js",
                    _localappdata_dir() / "PineBoxDesktop" / "build" / "desktop" / "vendor" / "three.min.js",
                ]
                js_path = next((p for p in candidates if p.is_file()), None)
                if js_path is None:
                    self._send_json({"ok": False, "error": "three_js_missing"}, 404)
                    return
                raw = js_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/profiler/traces":
                limit = qs.get("limit", ["40"])[0]
                st, data = service.spark.get("/profiler/traces?limit=" + urllib.parse.quote(limit), timeout=8.0)
                if st == 200 and isinstance(data, dict):
                    data["pinelink"] = service.status_payload()
                self._send_json(data, st)
                return

            self._send_json({"ok": False, "error": "not_found"}, 404)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path.rstrip("/") or "/"

            try:
                if path.startswith("/api/pinespeak/"):
                    sub = path[len("/api/pinespeak"):]
                    allowed = (
                        sub == "/sync"
                        or sub == "/tags"
                        or sub.startswith("/history/")
                        or sub.startswith("/button-link/")
                        or sub.startswith("/live-link/")
                        or sub.startswith("/profiler/")
                        or sub.startswith("/local-asr/")
                        or sub.startswith("/jobs/")
                        or sub.startswith("/sessions/")
                        or sub.startswith("/devices/")
                        or sub.startswith("/wifi/")
                        or sub.startswith("/nabu/")
                        or sub.startswith("/dictations/")
                        or sub.startswith("/vocabulary/")
                    )
                    if not allowed:
                        self._send_json({"ok": False, "error": "route_not_proxied"}, 404)
                        return
                    body = self._read_json()
                    target_sub = sub + ("?" + parsed.query if parsed.query else "")
                    timeout = 40.0 if sub.startswith("/live-link/") else 10.0
                    if sub == "/profiler/delivery":
                        if body.get("client_name"):
                            service.words_delivered(body.get("session_id"), body.get("delivery_mode"), service.win32.foreground_info().get("hwnd"))
                        service.name_window(body)
                    st, data = service.spark.post(target_sub, body, timeout=timeout)
                    self._send_json(data, st)
                    return

                if path in ("/send", "/send/file", "/send/details"):
                    self._send_to_pine(path, parsed.query)
                    return

                if path == "/names":
                    self._names_right()
                    return

                if path.startswith("/notebook/api/"):
                    self._notebook("POST", path, parsed.query)
                    return

                if path == "/capture-mute":
                    if self.headers.get("Origin"):  # browsers always send it with a POST
                        self._send_json({"ok": False, "error": "not_for_web_pages"}, 403)
                        return
                    self._send_json(service.capture_mute_request(self._read_json()))
                    return

                if path == "/pendant/reinitialize":
                    if self.headers.get("Origin"):
                        self._send_json({"ok": False, "error": "not_for_web_pages"}, 403)
                        return
                    self._send_json(service.reinitialize_pendant())
                    return

                if path == "/pinebox/heartbeat":
                    body = self._read_json()
                    self._send_json(service.note_pinebox_heartbeat(body))
                    return

                if path == "/transcribe":
                    ctype = (self.headers.get("Content-Type") or "").lower()
                    if "application/json" in ctype or not ctype:
                        body = self._read_json()
                        if body.get("audio_b64"):
                            audio = base64.b64decode(body["audio_b64"])
                        elif body.get("file_path"):
                            p = Path(str(body["file_path"]))
                            if not p.is_file():
                                self._send_json({"ok": False, "error": "file_not_found"}, 404)
                                return
                            audio = p.read_bytes()
                        else:
                            self._send_json({"ok": False, "error": "provide_audio_b64_or_file_path"}, 400)
                            return
                    else:
                        audio = self._read_body()
                    res = service.asr.transcribe_bytes(audio)
                    self._send_json(res, 200 if res.get("ok") else 503)
                    return

                if path == "/sync":
                    st, data = service.spark.post("/sync", {}, timeout=8.0)
                    self._send_json(data, st)
                    return

                if path == "/live-link/enable":
                    res = service.enable_standalone_live_link()
                    self._send_json(res, 200 if res.get("ok") else 503)
                    return

                if path == "/live-link/disable":
                    body = self._read_json()
                    res = service.disable_standalone_live_link(keep_wanted=bool(body.get("keep_wanted")))
                    self._send_json(res)
                    return

                if path == "/rtc/start":
                    body = self._read_json()
                    sil = body.get("silence_seconds")
                    res = service.start_rtc_stream(silence_seconds=float(sil) if sil is not None else None)
                    self._send_json(res, 200 if res.get("ok") else int(res.get("status") or 409))
                    return

                if path == "/rtc/stop":
                    res = service.stop_rtc_stream(manual=True)
                    self._send_json(res)
                    return

                if path == "/rtc/auto":
                    body = self._read_json()
                    res = service.set_auto_walkup_rtc(bool(body.get("enabled", True)))
                    self._send_json(res)
                    return

                if path == "/wifi/auto-join":
                    body = self._read_json()
                    res = service.auto_join_pc_wifi(
                        preferred_ssid=body.get("ssid"),
                        force_rejoin=bool(body.get("force")),
                    )
                    self._send_json(res, 200 if res.get("ok") else 409)
                    return

                if path == "/wifi/scan":
                    st, data = service.spark.post("/wifi/scan", {}, timeout=30.0)
                    self._send_json(data, st)
                    return

                if path == "/wifi/join":
                    body = self._read_json()
                    st, data = service.spark.post("/wifi/join", body, timeout=65.0)
                    if st == 200 and isinstance(data, dict) and data.get("ok"):
                        service.events.publish("wifi.status", {
                            "ok": True, "sta_up": bool(data.get("sta_up", True)),
                            "router_configured": True, "ssid": data.get("ssid"), "sta_ip": data.get("sta_ip"),
                        })
                    self._send_json(data, st)
                    return

                if path == "/wifi/wake":
                    st, data = service.spark.post("/wifi/wake", {}, timeout=30.0)
                    if st == 200 and isinstance(data, dict) and data.get("ok"):
                        service.events.publish("wifi.status", {"ok": True, "sta_up": bool(data.get("sta_up")), "sta_ip": data.get("sta_ip")})
                    self._send_json(data, st)
                    return

                if path == "/wifi/off":
                    st, data = service.spark.post("/wifi/off", {}, timeout=15.0)
                    service.events.publish("wifi.status", {"ok": True, "sta_up": False})
                    self._send_json(data, st)
                    return

                if path == "/ble/scan":
                    if not service.local_ble:
                        self._send_json({"ok": False, "error": "local_ble_unavailable"}, 503)
                        return
                    self._send_json(service.local_ble.scan())
                    return

                if path == "/ble/connect":
                    if not service.local_ble:
                        self._send_json({"ok": False, "error": "local_ble_unavailable"}, 503)
                        return
                    body = self._read_json()
                    self._send_json(service.local_ble.start_direct_rtc(
                        address=body.get("address"),
                        silence_seconds=float(body.get("silence_seconds") or service.rtc_silence),
                    ))
                    return

                if path == "/ble/disconnect":
                    if not service.local_ble:
                        self._send_json({"ok": False, "error": "local_ble_unavailable"}, 503)
                        return
                    self._send_json(service.local_ble.disconnect())
                    return

                if path == "/live-link/claim":
                    st, data = service.spark.post("/button-link/claim", {"client_instance": service.effective_client_instance}, timeout=5.0)
                    self._send_json(data, st)
                    return

                if path == "/insert":
                    body = self._read_json()
                    text = str(body.get("text") or "")
                    if not text.strip():
                        self._send_json({"ok": False, "error": "empty_text"}, 400)
                        return
                    res = service.win32.insert_text(text)
                    self._send_json(res, 200 if res.get("ok") else 409)
                    return

                if path == "/clipboard":
                    body = self._read_json()
                    text = str(body.get("text") or "")
                    if not text:
                        self._send_json({"ok": False, "error": "empty_text"}, 400)
                        return
                    ok = service.win32.set_clipboard(text)
                    self._send_json({"ok": ok, "chars": len(text)}, 200 if ok else 500)
                    return

                if path == "/tags":
                    body = self._read_json()
                    st, data = service.spark.post("/tags", body, timeout=5.0)
                    self._send_json(data, st)
                    return

                if path == "/profiler/delivery":
                    body = self._read_json()
                    service.name_window(body)
                    st, data = service.spark.post("/profiler/delivery", body, timeout=5.0)
                    service.events.publish("profiler.update", {"session_id": body.get("session_id")})
                    self._send_json(data, st)
                    return

                m = re.fullmatch(r"/history/((?:recording|capture):[A-Za-z0-9_-]{1,80})/(copy|insert|tags|delete|open-folder|play)", path)
                if m:
                    hid, action = m.group(1), m.group(2)
                    if action == "tags":
                        body = self._read_json()
                        st, data = service.spark.post(f"/history/{urllib.parse.quote(hid)}/tags", body, timeout=5.0)
                        self._send_json(data, st)
                        return
                    if action == "delete":
                        st, data = service.spark.post(f"/history/{urllib.parse.quote(hid)}/delete", {}, timeout=5.0)
                        self._send_json(data, st)
                        return
                    if action in ("open-folder", "play"):
                        st_h, item = service.spark.get(f"/history/{urllib.parse.quote(hid)}", timeout=8.0)
                        rid = str((item or {}).get("recording_id") or "")
                        if st_h != 200 or not rid:
                            self._send_json({"ok": False, "error": "recording_audio_unavailable"}, 404)
                            return
                        st_a, raw_bytes, _ = service.spark.get_bytes(f"/recordings/{urllib.parse.quote(rid)}/audio", timeout=20.0)
                        if st_a != 200 or not raw_bytes:
                            self._send_json({"ok": False, "error": "audio_download_failed"}, 502)
                            return
                        dl_dir = Path.home() / "Downloads" / "PineSpeak"
                        dl_dir.mkdir(parents=True, exist_ok=True)
                        safe_rid = re.sub(r"[^A-Za-z0-9._-]", "_", rid)
                        out_file = dl_dir / f"pinespeak-{safe_rid}.ogg"
                        out_file.write_bytes(raw_bytes)
                        if os.name == "nt":
                            if action == "open-folder":
                                subprocess.Popen(["explorer.exe", f"/select,{out_file}"])
                            else:
                                os.startfile(str(out_file))
                        self._send_json({"ok": True, "path": str(out_file), "action": action})
                        return
                    st, item = service.spark.get(f"/history/{urllib.parse.quote(hid)}", timeout=8.0)
                    if st != 200 or not isinstance(item.get("text"), str) or not item["text"].strip():
                        self._send_json({"ok": False, "error": "transcript_unavailable"}, 404 if st == 404 else 409)
                        return
                    formatted_text = format_dialogue(item["text"]) or item["text"].strip()
                    if action == "copy":
                        ok = service.win32.set_clipboard(formatted_text)
                        if ok:
                            service._report_history_use(hid, "history_copied")
                        self._send_json({"ok": ok, "id": hid, "chars": len(formatted_text)}, 200 if ok else 500)
                        return
                    if action == "insert":
                        res = service.win32.insert_text(formatted_text)
                        if res.get("ok"):
                            service._report_history_use(hid, "history_inserted")
                        self._send_json({"ok": bool(res.get("ok")), "id": hid, **res}, 200 if res.get("ok") else 409)
                        return

                self._send_json({"ok": False, "error": "not_found"}, 404)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:
                log.exception("PineLink HTTP POST error on %s", path)
                self._send_json({"ok": False, "error": str(exc)[:200]}, 500)

    return PineLinkHandler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def raise_process_priority() -> bool:
    """Keep the button-to-desktop relay responsive while the PC is saturated.

    Task Scheduler starts tasks Below Normal by default, so a busy desktop starved
    this relay. It uses almost no CPU; the ASR subprocess stays Below Normal.
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.SetPriorityClass.restype = wintypes.BOOL
        return bool(kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00008000))
    except Exception:
        return False


class RecentLog(logging.Handler):
    """The last log lines, for the rolling log in the notebook's status bar."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: collections.deque[tuple[int, float, bool, str]] = collections.deque(maxlen=1000)
        self.count, self.boot = 0, uuid.uuid4().hex[:8]

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.count += 1
            self.lines.append((self.count, record.created, record.levelno >= logging.WARNING, record.getMessage()[:600]))
        except Exception:
            self.handleError(record)

    def after(self, cursor: str) -> dict[str, Any]:
        boot, _, seen = cursor.partition(".")
        start = int(seen) if boot == self.boot and seen.isdigit() else 0
        count = self.count
        return {"items": [{"at": at, "from": "pinelink", "text": text, "bad": bad} for n, at, bad, text in list(self.lines) if start < n <= count],
                "cursor": f"{self.boot}.{count}"}


recent_log = RecentLog()


def main() -> int:
    raise_process_priority()
    log_dir = pinelink_data_dir()
    log_file = log_dir / "pinelink.log"
    handlers: list[logging.Handler] = [logging.FileHandler(log_file, encoding="utf-8"), recent_log]
    if "--foreground" in sys.argv or sys.stdout is not None:
        try:
            handlers.append(logging.StreamHandler(sys.stdout))
        except Exception:
            pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )

    cfg = load_config()
    host, port = str(cfg["host"]), int(cfg["port"])
    script_dir = Path(__file__).resolve().parent
    service = PineLinkService(script_dir, cfg)
    server = ReusableThreadingHTTPServer((host, port), make_handler(service))

    # Write PID + endpoint discovery file so any Windows app can locate PineLink
    runtime_file = log_dir / "runtime.json"
    try:
        runtime_file.write_text(
            json.dumps({
                "service": SERVICE_NAME,
                "version": SERVICE_VERSION,
                "pid": os.getpid(),
                "url": f"http://{host}:{port}",
                "started_at": time.time(),
            }, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception:
        pass

    log.info("Starting %s v%s on http://%s:%d (spark=%s)", SERVICE_NAME, SERVICE_VERSION, host, port, cfg.get("spark_url") or "<unconfigured>")
    service.start_background_workers()
    # Ensure the Pine Tree system tray companion is running in Session 1 if installed.
    if os.name == "nt" and os.environ.get("PINELINK_NO_TRAY") != "1":
        tray_exe = script_dir / "PineLinkTray.exe"
        if tray_exe.is_file():
            try:
                flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                subprocess.Popen([str(tray_exe)], cwd=str(script_dir), creationflags=flags)
            except Exception as exc:
                log.debug("Could not launch PineLinkTray.exe: %s", exc)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    except Exception:
        log.exception("PineLink HTTP server crashed")
    finally:
        log.info("Stopping %s", SERVICE_NAME)
        service.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
