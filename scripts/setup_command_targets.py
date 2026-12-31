#!/usr/bin/env python3
"""Connect voice commands to Pine Box and gBox. Run once on Spark, as the user PineSpeak runs as.

Writes runtime/targets.json and runtime/pinebox.key, readable only by that user. The Pine Box key is
taken from its running container and is never printed. Delete runtime/targets.json to disconnect both.
"""
import argparse
import json
import os
import subprocess
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
GBOX_KEY = Path("/home/ehm_eckx/gBox/system/gbox-data/api_token")
# Other MCP servers on Spark, connected when they are there: {file that shows it: target}.
MORE = {
    "/home/ehm_eckx/pinevoice-stack/spark-agent/data/pinecam_feed_key": {"id": "pinecam", "name": "PineCam", "kind": "mcp", "url": "http://127.0.0.1:8100/mcp",
        "token_file": "/home/ehm_eckx/pinevoice-stack/spark-agent/data/pinecam_feed_key", "timeout": 60},
    "/home/ehm_eckx/mcp/dgx-tools/server.py": {"id": "spark", "name": "Spark", "kind": "mcp", "timeout": 120,
        "command": ["/home/ehm_eckx/mcp/dgx-tools/.venv/bin/python", "/home/ehm_eckx/mcp/dgx-tools/server.py"]},
}


def pinebox_key(container="spark-agent"):
    found = subprocess.run(["docker", "inspect", "-f", "{{json .Config.Env}}", container], capture_output=True, text=True, check=True)
    values = dict(item.partition("=")[::2] for item in json.loads(found.stdout))
    if not values.get("SPARK_AGENT_API_KEY"):
        raise SystemExit("The Pine Box container has no SPARK_AGENT_API_KEY")
    return values["SPARK_AGENT_API_KEY"]


def private(path, text):
    draft = path.with_name(path.name + ".new")
    draft.unlink(missing_ok=True)
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        out.write(text)
    draft.replace(path)


def write(runtime, key, gbox_key, more={}):
    """Set both targets, keeping any others already in the file."""
    file = runtime / "targets.json"
    kept = json.loads(file.read_text(encoding="utf-8"))["targets"] if file.exists() else []
    private(runtime / "pinebox.key", key + "\n")
    ours = [{"id": "pinebox", "name": "Pine Box", "kind": "pinebox", "url": "http://127.0.0.1:8096",
             "lifeboat_url": "http://127.0.0.1:8099", "token_file": str(runtime / "pinebox.key")},
            {"id": "gbox", "name": "gBox", "kind": "mcp", "url": "http://127.0.0.1:8766/mcp", "token_file": str(gbox_key),
             "tool": "ask_gbox", "arguments": {"text": "{all}"}, "timeout": 600}]
    ours += [t for shows, t in more.items() if Path(shows).is_file()]
    targets = ours + [t for t in kept if t["id"] not in {o["id"] for o in ours}]
    private(file, json.dumps({"targets": targets}, indent=2) + "\n")
    return [t["id"] for t in targets]


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    if not os.access(GBOX_KEY, os.R_OK):
        raise SystemExit(f"Cannot read the gBox key at {GBOX_KEY}")
    print("Connected: " + ", ".join(write(RUNTIME, pinebox_key(), GBOX_KEY, MORE)))
