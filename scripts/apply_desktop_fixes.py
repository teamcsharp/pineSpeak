"""Check by default; --apply replaces only the fixed reviewed companion file set."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import uuid

REPO = Path(__file__).resolve().parent.parent
STAGE = REPO / "runtime/desktop-fixes"
DESKTOPS = (
    Path("C:/Users/Ehm Ecks/AppData/Local/PineBoxDesktop/runner/desktop"),
    Path(r"\\10.89.1.246\ehm_eckx\pinevoice-stack\spark-agent\desktop"),
    Path(r"\\10.89.1.246\ehm_eckx\PineStack\desktop"),
)
DESKTOP_FILES = {
    "main.js", "preload.js", "renderer/webview-preload.js", "renderer/pine-pip.js",
    "pine-clipboard.cjs", "pinespeak-live-link.cjs", "pinespeak-pip.js", "pinespeak-local-asr.py", "pinespeak-live-input.cs",
    *{"pinelink/" + name for name in (
        "pinelink_service.py", "pinelink_cli.py", "pinelink.cmd", "local_ble.py", "library_backup.py", "blender_assets.py", "profiler.html",
        "PineLinkTray.cs", "install-pinelink.ps1", "get-pinelink.ps1", "pinespeak-window.cjs", "pinespeak-window-preload.cjs", "pinespeak-clipboard.cjs",
        "pinespeak-widget-preload.cjs", "pinespeak-widget.html", "pinespeak-voice.html", "pinespeak-menu.html")},
}
VIDBOX = Path("C:/_tools/vidBox")
VIDBOX_FILES = {"source/electron/" + name + ".ts" for name in ("showInCaptures", "pinecam", "regionFrame", "stagefright", "gboxAvatar")} | {"docs/prompt_history.md", "docs/changelog.md"}

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def read_optional(file: Path):
    try:
        return file.read_bytes()
    except FileNotFoundError:
        return None

def target_allowed(target: Path) -> bool:
    for root, names in [(VIDBOX, VIDBOX_FILES), *[(root, DESKTOP_FILES) for root in DESKTOPS]]:
        try:
            relative = target.relative_to(root)
        except ValueError:
            continue
        if relative.as_posix() in names and target.resolve() == (root.resolve() / relative):
            return True
    return False

def workspace_file(value: str) -> Path:
    file = Path(value)
    if not file.resolve().is_relative_to(STAGE.resolve()):
        raise ValueError(f"Staged file is outside the fixed staging directory: {file}")
    return file

def prepare(manifest: dict):
    if manifest.get("schema") != 1 or not isinstance(manifest.get("files"), list):
        raise ValueError("Unsupported manifest")
    prepared, seen = [], set()
    for entry in manifest["files"]:
        target = Path(entry["target"])
        key = os.path.normcase(str(target.resolve()))
        if key in seen or not target_allowed(target):
            raise ValueError(f"Duplicate or non-allowlisted target: {target}")
        seen.add(key)
        staged = workspace_file(entry["staged"]).read_bytes()
        if sha(staged) != entry["sha256"]:
            raise ValueError(f"Staged content changed: {target}")
        current = read_optional(target)
        current_hash = sha(current) if current is not None else None
        if current_hash != entry["original_sha256"]:
            raise ValueError(f"Baseline changed; nothing will be applied: {target}")
        backup = workspace_file(entry["backup"]).read_bytes() if entry.get("backup") else None
        if backup != current:
            raise ValueError(f"Original backup does not match: {target}")
        prepared.append((target, current, staged))
    if not prepared:
        raise ValueError("Empty manifest")
    return prepared

def atomic_write(file: Path, data: bytes):
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_name(file.name + ".pinespeak-" + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, file)
    finally:
        temp.unlink(missing_ok=True)

def apply(prepared):
    done = []
    try:
        for target, original, staged in prepared:
            if not target_allowed(target) or read_optional(target) != original:
                raise ValueError(f"Target changed after preflight: {target}")
            if staged == original:
                continue
            atomic_write(target, staged)
            done.append((target, original, staged))
            if target.read_bytes() != staged:
                raise OSError(f"Write verification failed: {target}")
    except BaseException as error:
        problems = []
        for target, original, staged in reversed(done):
            try:
                if read_optional(target) != staged:
                    raise OSError("Concurrent change after write; preserved for manual review")
                if original is None:
                    target.unlink()
                else:
                    atomic_write(target, original)
            except BaseException as rollback_error:
                problems.append(f"{target}: {rollback_error}")
        if problems:
            raise RuntimeError(f"Apply failed: {error}. Rollback needs review: {'; '.join(problems)}") from error
        raise
    return len(done)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Apply after validating every baseline, staged file, and backup")
    args = parser.parse_args()
    manifest = json.loads((STAGE / "manifest.json").read_text(encoding="utf-8"))
    ready = prepare(manifest)
    print(f"Validated {len(ready)} fixed-path files and original backups.")
    if args.apply:
        changed = apply(ready)
        print(f"Applied and verified {changed} changed files; no applications were restarted.")
