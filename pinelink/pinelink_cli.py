"""PineLink CLI — Communicate with the local PineLink Windows service from any terminal or app."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("PINELINK_URL", "http://127.0.0.1:8189").rstrip("/")


def call(method: str, path: str, body: dict | None = None, timeout: float = 15.0) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"ok": False, "error": raw or str(exc)}
    except Exception as exc:
        return 0, {"ok": False, "error": f"PineLink service unreachable at {BASE_URL}: {exc}"}


def usage() -> None:
    print(
        "PineLink CLI (http://127.0.0.1:8189)\n"
        "Usage:\n"
        "  pinelink health                Quick health check\n"
        "  pinelink status                Full service, local ASR, Spark & Clip status\n"
        "  pinelink models                List discovered local ASR models & providers\n"
        "  pinelink transcribe <file>     Transcribe a local audio file via warm Parakeet V3\n"
        "  pinelink history [query]       List latest transcripts (optionally filtered)\n"
        "  pinelink sync                  Trigger fast Page-1 Clip sync + transcription\n"
        "  pinelink enable                Arm standalone pendant Live Link\n"
        "  pinelink disable               Disarm standalone pendant Live Link\n"
        "  pinelink copy <history_id>     Copy transcript to Windows clipboard\n"
        "  pinelink insert <history_id>   Insert transcript into active Windows text box\n"
        "  pinelink watch                 Stream live pendant & transcription events (SSE)\n"
    )


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        usage()
        return 0
    cmd = argv[0].lower()
    args = argv[1:]

    if cmd == "health":
        code, data = call("GET", "/health")
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 else 1

    if cmd == "status":
        code, data = call("GET", "/status")
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 else 1

    if cmd == "models":
        code, data = call("GET", "/models")
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 else 1

    if cmd == "transcribe":
        if not args:
            print("Usage: pinelink transcribe <audio_file>", file=sys.stderr)
            return 2
        file_path = str(Path(args[0]).resolve())
        code, data = call("POST", "/transcribe", {"file_path": file_path}, timeout=60.0)
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd == "history":
        q = " ".join(args).strip()
        code, data = call("GET", "/history?limit=15&offset=0&q=" + urllib.parse.quote(q))
        if code != 200:
            print(json.dumps(data, indent=2, ensure_ascii=False))
            return 1
        items = data.get("items") or []
        print(f"Showing {len(items)} of {data.get('total', len(items))} entries:")
        for item in items:
            text = (item.get("text") or "Transcript pending").replace("\n", " ")[:110]
            print(f"  {item.get('id')}  {text}")
        return 0

    if cmd == "sync":
        code, data = call("POST", "/sync", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if 200 <= code < 300 else 1

    if cmd == "enable":
        code, data = call("POST", "/live-link/enable", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd == "disable":
        code, data = call("POST", "/live-link/disable", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd in ("copy", "insert"):
        if not args:
            print(f"Usage: pinelink {cmd} <history_id>", file=sys.stderr)
            return 2
        hid = urllib.parse.quote(args[0])
        code, data = call("POST", f"/history/{hid}/{cmd}", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd == "watch":
        req = urllib.request.Request(BASE_URL + "/events", headers={"Accept": "text/event-stream"})
        try:
            with urllib.request.urlopen(req, timeout=None) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line:
                        print(line, flush=True)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print(f"Stream ended: {exc}", file=sys.stderr)
            return 1
        return 0

    usage()
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
