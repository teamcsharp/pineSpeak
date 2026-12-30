"""Keep the pendant's firmware changelog complete.

Spark records every firmware build by itself. This brings the ones that are not in docs/firmware yet into the project
and begins the note that explains each. tests/test_firmware.py fails until the explanation is written.

    python scripts/firmware_notes.py           bring them in
    python scripts/firmware_notes.py --check   only say what is missing (the pre-push hook does this)
"""
import json
import sys
import urllib.request
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs/firmware"
API = "http://127.0.0.1:8189/notebook/api/notebook/firmware"  # through PineLink, which knows the way to Spark
SHOWN = ("title", "installed", "described", "notes", "screens", "requests", "typed", "how", "matched", "patch", "running")
NOTE = """---
title: Not described yet
installed: {installed}
requests: {requests}
---
"""


def get(path=""):
    with urllib.request.urlopen(API + path, timeout=6) as answer:
        return json.load(answer)


def missing(items, docs):
    """The versions without their explanation in the project."""
    def explained(version):
        note = docs / f"{version}.md"
        return (docs / f"{version}.json").is_file() and note.is_file() and "## What changed" in note.read_text(encoding="utf-8")
    return [i["version"] for i in items if not explained(i["version"])]


def bring(version, docs, get=get):
    """Write what the build says about itself, and the beginning of its note."""
    entry = get("/" + version)
    if not (docs / f"{version}.json").is_file():
        docs.mkdir(parents=True, exist_ok=True)
        facts = {k: v for k, v in entry.items() if k not in SHOWN}
        (docs / f"{version}.json").write_text(json.dumps(facts, indent=1) + "\n", encoding="utf-8", newline="\n")
        if entry["screens"]:
            (docs / f"{version}.screens.json").write_text(json.dumps(entry["screens"]), encoding="utf-8", newline="\n")
        if entry.get("files"):
            (docs / f"{version}.patch").write_text(get(f"/{version}/code")["code"], encoding="utf-8", newline="\n")
    note = docs / f"{version}.md"
    if not note.is_file():
        note.write_text(NOTE.format(installed=entry["installed"] or "", requests=" ".join(r["id"] for r in entry["requests"])), encoding="utf-8", newline="\n")
    return note


def main():
    try:
        wanted = missing(get()["items"], DOCS)
    except (OSError, ValueError, KeyError) as e:
        print(f"[pinespeak] The firmware changelog was not checked: {e}", file=sys.stderr)
        return 0
    for version in wanted:
        if "--check" in sys.argv:
            print(f"[pinespeak] Pendant firmware {version} has no explanation yet: python scripts/firmware_notes.py", file=sys.stderr)
        else:
            print(f"Write what changed, how it works and what to expect in {bring(version, DOCS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
