"""Install guarded /bin PineSpeak commands; dry-run by default, no service changes.

Run as the configured operator. Privileged steps use native install/cp/ln only;
the root-owned launcher drops privileges before executing repository Python.
"""
import argparse
import hashlib
import json
import os
import pwd
import shlex
import stat
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = tuple("pinespeak_" + action for action in ("up", "down", "status", "restart"))


class InstallError(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def launcher(root, operator, helper):
    root, helper = Path(root), Path(helper)
    home = root.parent
    q = shlex.quote
    return (
        "#!/bin/sh\n# PineSpeak managed command launcher v1\nset -eu\n"
        'case "$(/usr/bin/basename "$0")" in\n'
        "  pinespeak_up) action=up ;;\n  pinespeak_down) action=down ;;\n"
        "  pinespeak_status) action=status ;;\n  pinespeak_restart) action=restart ;;\n"
        '  pinespeak-control) action=; if [ "$#" -gt 0 ]; then action=$1; shift; fi ;;\n'
        "  *) echo 'Unknown PineSpeak command' >&2; exit 2 ;;\nesac\n"
        'case "$action" in up|down|status|restart) ;; *) echo "Unknown PineSpeak action" >&2; exit 2 ;; esac\n'
        'if [ "$(/usr/bin/id -u)" = 0 ]; then\n'
        "  exec /usr/sbin/runuser -u " + q(operator) + " -- " + q(str(helper)) + ' "$action" "$@"\nfi\n'
        'if [ "$(/usr/bin/id -un)" != ' + q(operator) + " ]; then\n"
        "  echo 'Run this command as the configured PineSpeak operator, or through sudo.' >&2\n  exit 2\nfi\n"
        "cd " + q(str(root)) + "\n"
        "exec /usr/bin/env -i HOME=" + q(str(home)) + " USER=" + q(operator) + " LOGNAME=" + q(operator)
        + " PATH=/usr/sbin:/usr/bin:/sbin:/bin PINESPEAK_CONFIG=" + q(str(root / "runtime/config.json"))
        + " " + q(str(root / ".venv/bin/python")) + ' -I -m pinespeak.service_control "$action" "$@"\n'
    ).encode()


def fingerprint(path):
    path = Path(path)
    if path.is_symlink():
        return {"kind": "symlink", "target": os.readlink(path)}
    if path.is_file():
        info = path.stat()
        return {"kind": "file", "sha256": digest(path.read_bytes()), "uid": info.st_uid, "mode": stat.S_IMODE(info.st_mode)}
    if path.exists():
        return {"kind": "other"}
    return {"kind": "missing"}


def protected_directory(path):
    path = Path(path)
    if not path.is_dir() or path.is_symlink():
        raise InstallError("Expected a real protected system directory: " + str(path))
    info = path.stat()
    if info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o022:
        raise InstallError("System command directory is not root-owned and protected: " + str(path))


def plan(root=ROOT, *, bin_dir=Path("/bin"), libexec=Path("/usr/local/libexec"), operator="ehm_eckx"):
    root, bin_dir, libexec = Path(root).resolve(), Path(bin_dir).resolve(), Path(libexec)
    protected_directory(bin_dir)
    protected_directory(libexec if libexec.exists() else libexec.parent)
    helper = libexec / "pinespeak-control"
    content = launcher(root, operator, helper)
    manifest_path = root / "runtime/commands-install.json"
    try:
        previous = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    except (OSError, ValueError):
        raise InstallError("Existing command manifest is invalid; preserved unchanged") from None
    before = {str(helper): fingerprint(helper)}
    existing = before[str(helper)]
    if existing["kind"] == "file":
        supported_hashes = {digest(content)}
        if previous.get("helper") == str(helper):
            supported_hashes.add(previous.get("helper_sha256"))
        if existing["uid"] != 0 or existing["mode"] & 0o022 or existing["sha256"] not in supported_hashes:
            raise InstallError("Existing foreign or modified command helper preserved: " + str(helper))
    elif existing["kind"] != "missing":
        raise InstallError("Existing foreign helper path preserved: " + str(helper))
    changes = []
    if existing.get("sha256") != digest(content) or existing.get("mode") != 0o755:
        changes.append(str(helper))
    for name in NAMES:
        link = bin_dir / name
        before[str(link)] = fingerprint(link)
        item = before[str(link)]
        if item["kind"] == "missing":
            changes.append(str(link))
        elif item != {"kind": "symlink", "target": str(helper)}:
            raise InstallError("Existing foreign command preserved: " + str(link))
    return {"root": root, "bin_dir": bin_dir, "libexec": libexec, "helper": helper, "content": content,
            "before": before, "changes": changes, "manifest_path": manifest_path}


def apply_plan(prepared, *, runner=subprocess.run):
    def run(*args):
        try:
            result = runner(["sudo", "-n", *args], text=True, capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            raise InstallError("Command installation failed or timed out") from None
        if result.returncode:
            raise InstallError("Privileged installation command failed: " + args[0])

    for filename, original in prepared["before"].items():
        if fingerprint(filename) != original:
            raise InstallError("Command paths changed during preparation; nothing was overwritten")
    if not prepared["changes"]:
        return None
    protected_directory(prepared["bin_dir"])
    protected_directory(prepared["libexec"] if prepared["libexec"].exists() else prepared["libexec"].parent)
    if not prepared["libexec"].exists():
        run("/usr/bin/install", "-d", "-o", "root", "-g", "root", "-m", "0755", str(prepared["libexec"]))
    backup_root = prepared["libexec"] / "pinespeak-command-backups"
    if backup_root.exists() or backup_root.is_symlink():
        protected_directory(backup_root)
    backup = backup_root / str(time.time_ns())
    if backup.exists() or backup.is_symlink():
        raise InstallError("Backup destination already exists; preserved unchanged")
    run("/usr/bin/install", "-d", "-o", "root", "-g", "root", "-m", "0700", str(backup))
    for filename in prepared["changes"]:
        original = prepared["before"][filename]
        if original["kind"] != "missing":
            run("/usr/bin/cp", "--no-dereference", "--preserve=all", filename, str(backup / Path(filename).name))
    with tempfile.NamedTemporaryFile(prefix="pinespeak-launcher-", delete=False) as output:
        output.write(prepared["content"])
        staging = Path(output.name)
    try:
        for filename, original in prepared["before"].items():
            if fingerprint(filename) != original:
                raise InstallError("Command paths changed before installation; preserved unchanged")
        if str(prepared["helper"]) in prepared["changes"]:
            run("/usr/bin/install", "-o", "root", "-g", "root", "-m", "0755", str(staging), str(prepared["helper"]))
        for name in NAMES:
            target = prepared["bin_dir"] / name
            if str(target) in prepared["changes"]:
                run("/usr/bin/ln", "-s", str(prepared["helper"]), str(target))
    finally:
        staging.unlink(missing_ok=True)
    if fingerprint(prepared["helper"]) != {"kind": "file", "sha256": digest(prepared["content"]), "uid": 0, "mode": 0o755}:
        raise InstallError("Installed launcher verification failed; backup retained at " + str(backup))
    for name in NAMES:
        if fingerprint(prepared["bin_dir"] / name) != {"kind": "symlink", "target": str(prepared["helper"])}:
            raise InstallError("Installed command link verification failed")
    manifest = {"helper": str(prepared["helper"]), "helper_sha256": digest(prepared["content"]),
                "links": [str(prepared["bin_dir"] / name) for name in NAMES], "backup": str(backup)}
    path = prepared["manifest_path"]
    path.parent.mkdir(exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".commands-", delete=False) as output:
        json.dump(manifest, output, indent=2)
        output.write("\n")
        manifest_staging = Path(output.name)
    manifest_staging.chmod(0o600)
    os.replace(manifest_staging, path)
    return backup


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Install command links and root-owned launcher; no service operations.")
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        parser.error("Run as ehm_eckx; this installer uses bounded sudo native commands itself.")
    operator = pwd.getpwuid(os.getuid())
    if operator.pw_name != "ehm_eckx" or ROOT.parent != Path(operator.pw_dir):
        parser.error("Run from the established Spark PineSpeak checkout as ehm_eckx.")
    try:
        prepared = plan()
        backup = apply_plan(prepared) if args.apply else None
        print(json.dumps({"applied": args.apply, "changes": prepared["changes"],
                          "backup": str(backup) if backup else None, "services_changed": False}, indent=2))
        return 0
    except InstallError as error:
        print(json.dumps({"error": str(error), "services_changed": False}), file=__import__("sys").stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
