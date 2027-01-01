"""Freeze reviewed companion fixes and original backups; never writes outside runtime."""
from __future__ import annotations
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "runtime/desktop-fixes"
DESKTOPS = {
    "runner": Path("C:/Users/Ehm Ecks/AppData/Local/PineBoxDesktop/runner/desktop"),
    "spark-agent": Path(r"\\10.89.1.246\ehm_eckx\pinevoice-stack\spark-agent\desktop"),
    "pinestack": Path(r"\\10.89.1.246\ehm_eckx\PineStack\desktop"),
}

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def main() -> None:
    entries = []
    def save(target: Path, data: bytes, group: str, name: str, expected=None):
        original = target.read_bytes() if target.exists() else None
        before = digest(original) if original is not None else None
        if expected is not None and before != expected:
            raise ValueError(f"Reviewed source changed: {target}")
        staged = OUT / "files" / group / name
        backup = OUT / "originals" / group / name
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(data)
        if original is not None:
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(original)
        entries.append({"target":str(target),"staged":str(staged),"backup":str(backup) if original is not None else None,
                        "original_sha256":before,"sha256":digest(data)})

    capture = json.loads((REPO / "runtime/capture-visibility/manifest.json").read_text(encoding="utf-8"))
    for item in capture:
        target = Path(item["target"])
        if "vidBox" not in target.parts:
            continue
        data = Path(item["staged"]).read_bytes()
        if digest(data) != item["sha256"]:
            raise ValueError(f"Reviewed staged content changed: {item['staged']}")
        if item["original_sha256"] is None and target.exists():
            raise ValueError(f"New target already exists: {target}")
        save(target, data, "vidbox", str(target.relative_to(Path("C:/_tools/vidBox"))), item["original_sha256"])

    link = (REPO / "integrations/pinespeak-live-link.cjs").read_text(encoding="utf-8")
    names = ast.literal_eval("[" + re.search(r"const PINELINK_FILES=Object.freeze\(\[(.*?)\]\)", link, re.S).group(1) + "]")
    sources = {}
    for name in names:
        if name.startswith("pinelink/"):
            candidates = [REPO / "pinelink" / sub / Path(name).name for sub in ("", "window", "windows")]
        else:
            candidates = [REPO / "integrations" / name]
        found = [candidate for candidate in candidates if candidate.is_file()]
        if len(found) != 1:
            raise ValueError(f"Need exactly one bundle source for {name}: {found}")
        sources[name] = found[0]
    sources["pinelink/get-pinelink.ps1"] = REPO / "pinelink/windows/get-pinelink.ps1"
    for name in ("pine-clipboard.cjs", "pinespeak-live-link.cjs", "pinespeak-pip.js"):
        sources[name] = REPO / "integrations" / name

    for group, desktop in DESKTOPS.items():
        snippets = OUT / "snippets" / group
        subprocess.run(["node", str(REPO / "scripts/stage_pinebox_clipboard.cjs"), str(desktop), str(snippets)], check=True)
        patches = json.loads((snippets / "clipboard-patches.json").read_text(encoding="utf-8"))
        for patch in patches:
            if patch.get("status"):
                raise ValueError(f"Review already-patched source before staging: {group}/{patch['file']}")
            file = patch["file"]
            data = (snippets / file).read_bytes()
            if file == "main.js":
                eol = b"\r\n" if b"\r\n" in data else b"\n"
                edits = [
                    ('  /* "screen-saver" is the highest ordinary level; plain alwaysOnTop loses\n   * to another always-on-top window, and this must lose to nothing. */\n  talkOverlayWin.setAlwaysOnTop(true, "screen-saver");',
                     '  /* Float over apps while allowing a newer screenshot/annotation window above us. */\n  talkOverlayWin.setAlwaysOnTop(true, "floating");'),
                    ('    /* Re-assert the level: another app going full screen can demote it. */\n    win.setAlwaysOnTop(true, "screen-saver");',
                     '    /* Status refreshes must not raise the overlay above a user\'s capture tool. */'),
                ]
                for before, after in edits:
                    old = before.encode().replace(b"\n", eol)
                    if data.count(old) != 1:
                        raise ValueError(f"Capture anchor differs ({data.count(old)} matches): {group}/{file}: {before}")
                    data = data.replace(old, after.encode().replace(b"\n", eol))
            save(desktop / file, data, group, file, patch["before_sha256"])
        for name, source in sources.items():
            save(desktop / name, source.read_bytes(), group, name)

    manifest = {"schema":1,"files":entries,"bundle_files":names,"bootstrap":"pinelink/get-pinelink.ps1"}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Staged {len(entries)} files with backups: {OUT / 'manifest.json'}")

if __name__ == "__main__":
    main()
