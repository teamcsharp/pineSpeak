"""Bounded operator commands for the existing Spark services.

All Python runs as the service operator. Only fixed systemctl verbs and the
validated PineSpeak unit installation cross sudo; no recordings are removed.
"""
import argparse
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
UNITS = ("pinespeak.service", "respeaker.service", "whisper.service")
SERVICE = "http://127.0.0.1:8179"
CLIP = "http://127.0.0.1:5000"
WHISPER = "http://127.0.0.1:8178"
ACTIVE_JOBS = {"synchronizing", "preprocessing", "transcribing"}
CLIP_STATES = {"IDLE", "RECORDING", "PAUSED", "STREAMING", "WIFI_SYNC", "UNINITIALIZED", "ERROR"}
EXIT_DEGRADED, EXIT_BUSY, EXIT_CONFIG = 3, 4, 2
UNIT_TEXT = """[Unit]
Description=PineSpeak central voice repository and integration service
After=network-online.target respeaker.service whisper.service
Wants=network-online.target respeaker.service whisper.service
Conflicts=respeaker-sync.service

[Service]
Type=simple
User=ehm_eckx
WorkingDirectory=/home/ehm_eckx/pineSpeak
Environment=PINESPEAK_CONFIG=/home/ehm_eckx/pineSpeak/runtime/config.json
ExecStartPre=/usr/bin/test -s /home/ehm_eckx/pineSpeak/runtime/clients.json
ExecStart=/home/ehm_eckx/pineSpeak/.venv/bin/pinespeak serve --host 0.0.0.0 --port 8179
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
UMask=0077
NoNewPrivileges=true
# Port 80, for PineNote at http://pine.local
AmbientCapabilities=CAP_NET_BIND_SERVICE
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/home/ehm_eckx/pineSpeak/data -/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests/recordings

[Install]
WantedBy=multi-user.target
"""

ROOT_UNIT = Path(__file__).resolve().parents[1] / "services/pinespeak.service"


class ControlError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


class ServiceControl:
    def __init__(self, root=ROOT, *, runner=subprocess.run, client=None,
                 unit_path=Path("/etc/systemd/system/pinespeak.service"),
                 clock=time.monotonic, sleep=time.sleep):
        self.root = Path(root).resolve()
        self.runtime = self.root / "runtime"
        self.unit_path = Path(unit_path)
        self.runner, self.clock, self.sleep = runner, clock, sleep
        self.client = client or httpx.Client(timeout=3, trust_env=False, follow_redirects=False)
        self.actions = []

    def run(self, args, *, privileged=False, timeout=40):
        command = (["sudo", "-n"] if privileged else []) + list(args)
        try:
            result = self.runner(command, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            raise ControlError("A bounded system command failed or timed out") from None
        if result.returncode:
            raise ControlError("System command failed: " + " ".join(args[:3]))
        return result.stdout.strip()

    def systemctl(self, verb, unit=None):
        if verb not in {"start", "stop", "restart", "reset-failed", "daemon-reload", "enable"}:
            raise ControlError("Unsupported service operation", EXIT_CONFIG)
        if (verb == "daemon-reload" and unit is not None) or (verb != "daemon-reload" and unit not in UNITS):
            raise ControlError("Unsupported service unit", EXIT_CONFIG)
        if verb in ("stop", "enable") and unit != "pinespeak.service":
            raise ControlError("Shared dependency stop/enable changes are not supported", EXIT_CONFIG)
        args = ["/usr/bin/systemctl", verb] + ([unit] if unit else [])
        self.run(args, privileged=True)
        self.actions.append(verb + (" " + unit if unit else ""))

    def unit_state(self, unit):
        try:
            result = self.runner(
                ["/usr/bin/systemctl", "show", unit, "--property=LoadState,ActiveState,SubState,Result"],
                capture_output=True, text=True, timeout=4)
            fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
            allowed = {"loaded", "not-found", "error", "masked", "active", "inactive", "failed",
                       "activating", "deactivating", "running", "dead", "start", "auto-restart",
                       "success", "exit-code", "timeout", "signal", "core-dump", "resources"}
            return {key: fields.get(key) if fields.get(key) in allowed else "unknown"
                    for key in ("LoadState", "ActiveState", "SubState", "Result")}
        except (OSError, subprocess.TimeoutExpired):
            return {key: "unknown" for key in ("LoadState", "ActiveState", "SubState", "Result")}

    def token(self):
        try:
            path = self.runtime / "clients/operator.token"
            if path.is_file() and not path.is_symlink():
                token = path.read_text().strip()
            else:
                token = json.loads((self.runtime / "clients.json").read_text()).get("operator", {}).get("token", "")
            return token if isinstance(token, str) and 16 <= len(token) <= 4096 else None
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def request(self, url, *, token=None, rpc=False):
        headers = {"Authorization": "Bearer " + token} if token else {}
        try:
            if rpc:
                headers["Accept"] = "application/json, text/event-stream"
                response = self.client.post(url, headers=headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "pinespeak-status", "version": "1"}}})
            else:
                response = self.client.get(url, headers=headers)
            value = response.json()
            return response.status_code, value if isinstance(value, dict) else {}
        except (httpx.HTTPError, ValueError, OSError):
            return 0, {}

    def local_jobs(self):
        path = self.root / "data/pinespeak.sqlite3"
        if not path.exists():
            return None
        try:
            with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1) as db:
                return sum(row[1] for row in db.execute("SELECT state,count(*) FROM jobs GROUP BY state")
                           if row[0] in ACTIVE_JOBS)
        except (sqlite3.Error, OSError):
            return None

    def status(self):
        units = {unit: self.unit_state(unit) for unit in UNITS}
        token = self.token()
        public_code, public = self.request(SERVICE + "/healthz")
        health_code, health = self.request(SERVICE + "/api/v1/pinespeak/health", token=token) if token else (0, {})
        rtc_code, rtc = self.request(CLIP + "/api/rtc")
        clip_code, clip = self.request(CLIP + "/api/button-events")
        whisper_code, whisper = self.request(WHISPER + "/health")
        live_code, live = self.request(SERVICE + "/api/v1/pinespeak/live-link", token=token) if token else (0, {})
        button_code, button = self.request(SERVICE + "/api/v1/pinespeak/button-link", token=token) if token else (0, {})
        mcp_code, mcp = self.request(SERVICE + "/mcp", token=token, rpc=True) if token else (0, {})
        health_ok = health_code == 200 and public_code == 200 and public.get("status") == "ok"
        jobs = health.get("counts", {}).get("jobs", {}) if isinstance(health.get("counts"), dict) else {}
        active_jobs = sum(count for state, count in jobs.items()
                          if state in ACTIVE_JOBS and isinstance(count, int) and not isinstance(count, bool))
        if not health_ok:
            active_jobs = self.local_jobs()
        presence = health.get("clip", {}) if isinstance(health.get("clip"), dict) else {}
        clip_ok = clip_code == 200 and clip.get("ok") is True
        rtc_ok = rtc_code == 200 and rtc.get("ok") is True and isinstance(rtc.get("active"), bool)
        clip_state = clip.get("state") if clip.get("state") in CLIP_STATES else "unknown"
        whisper_ok = whisper_code == 200 and whisper.get("status") in ("ok", "ready")
        mcp_ok = mcp_code == 200 and isinstance(mcp.get("result"), dict) and "protocolVersion" in mcp["result"]
        worker = health_ok and health.get("worker_running") is True
        service_ready = (all(v["ActiveState"] == "active" for v in units.values())
                         and health_ok and worker and whisper_ok and mcp_ok and clip_ok and rtc_ok)
        report = {
            "systemd": units,
            "pinespeak": {"http_healthy": public_code == 200 and public.get("status") == "ok",
                          "authenticated": health_code == 200, "operator_credential_available": bool(token),
                          "worker_running": worker, "active_jobs": active_jobs,
                          "scheduler": health.get("scheduler") if health.get("scheduler") in ("pinespeak", "respeaker-sync", "manual") else "unknown"},
            "clip": {"owner_healthy": clip_ok and rtc_ok, "observer_available": clip_ok,
                     "connected": clip.get("connected") is True if clip_ok else None,
                     "state": clip_state, "rtc_active": rtc.get("active") if rtc_ok else None,
                     "busy": presence.get("busy") if isinstance(presence.get("busy"), bool) else None,
                     "physical_recording": clip_state in ("RECORDING", "PAUSED")},
            "live_link": {"active": live.get("active") if live_code == 200 and isinstance(live.get("active"), bool) else None},
            "live_speak": {"active": button.get("active") if button_code == 200 and isinstance(button.get("active"), bool) else None},
            "whisper": {"healthy": whisper_ok, "explicitly_idle": whisper.get("busy") is False},
            "mcp": {"ready": mcp_ok, "authenticated": bool(token) and mcp_code == 200},
            "readiness": {"service_ready": bool(service_ready),
                          "capture_ready": bool(service_ready and clip.get("connected") is True and clip_state == "IDLE"),
                          "clip_may_be_away": clip_ok and clip.get("connected") is False},
        }
        return report

    def guard(self, report, force=False):
        reasons = []
        if report["clip"]["physical_recording"]:
            reasons.append("Clip recording is active")
        if report["clip"]["rtc_active"] or report["live_link"]["active"]:
            reasons.append("Live audio capture is active")
        if report["live_speak"]["active"]:
            reasons.append("liveSpeak is armed on a computer")
        if report["clip"]["busy"]:
            reasons.append("Clip work is in progress")
        if report["pinespeak"]["active_jobs"]:
            reasons.append("Recording jobs are running")
        active = report["systemd"]["pinespeak.service"]["ActiveState"] in ("active", "activating")
        if active and (not report["pinespeak"]["authenticated"] or report["live_link"]["active"] is None
                       or report["live_speak"]["active"] is None or report["pinespeak"]["active_jobs"] is None):
            reasons.append("Active service work could not be verified")
        owner_active = report["systemd"]["respeaker.service"]["ActiveState"] in ("active", "activating")
        if owner_active and (not report["clip"]["observer_available"] or report["clip"]["rtc_active"] is None
                             or (report["clip"]["connected"] is True and report["clip"]["state"] == "unknown")):
            reasons.append("Clip activity could not be verified")
        if reasons and not force:
            raise ControlError("; ".join(reasons) + ". Retry when idle, or use --force to stop only PineSpeak.", EXIT_BUSY)
        return reasons

    def private(self, path, mode, *, directory=False):
        path = Path(path)
        if path.is_symlink():
            raise ControlError("A managed runtime path is a symlink; preserved unchanged", EXIT_CONFIG)
        if path.exists():
            info = path.stat()
            if info.st_uid != os.getuid() or (directory and not stat.S_ISDIR(info.st_mode)) or (not directory and not stat.S_ISREG(info.st_mode)):
                raise ControlError("A managed runtime path has unexpected ownership or type", EXIT_CONFIG)
        elif directory:
            path.mkdir(mode=mode)
        else:
            return
        path.chmod(mode)

    def repair(self):
        # Validate everything that could block before changing the running unit.
        installed = self.unit_path.read_text() if self.unit_path.exists() else None
        if self.unit_path.is_symlink() or (installed is not None and installed != UNIT_TEXT):
            raise ControlError("Custom PineSpeak unit preserved; restore/review it manually", EXIT_CONFIG)
        source = self.root / "services/pinespeak.service"
        if source.read_text() != UNIT_TEXT:
            raise ControlError("Repository service unit differs from the known supported unit", EXIT_CONFIG)
        if not (self.root / ".venv/bin/pinespeak").is_file():
            raise ControlError("Existing PineSpeak virtual environment is missing; no environment was reset", EXIT_CONFIG)
        for path in (self.runtime, self.root / "data"):
            self.private(path, 0o700, directory=True)
        config_path = self.runtime / "config.json"
        if config_path.is_symlink():
            raise ControlError("Config symlink preserved; manual repair required", EXIT_CONFIG)
        if config_path.exists():
            try:
                config = json.loads(config_path.read_text())
                if not isinstance(config, dict):
                    raise ValueError()
                from .config import Config
                known = set(Config.__dataclass_fields__)
                if set(config) - known:
                    raise ValueError()
                for field in ("scheduler", "legacy_scheduler", "device_operations"):
                    if field in config and not isinstance(config[field], bool):
                        raise ValueError()
                for field in ("data_dir", "clients_file"):
                    expected = self.root / ("data" if field == "data_dir" else "runtime/clients.json")
                    if field in config and Path(config[field]).expanduser().resolve() != expected:
                        raise ValueError()
                for field, default, minimum in (("interval", 60, 10), ("presence_interval", 10, 5), ("max_attempts", 4, 1)):
                    value = config.get(field, default)
                    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                        raise ValueError()
                if config.get("presence_stale_after", 30) < 2 * config.get("presence_interval", 10):
                    raise ValueError()
            except (ValueError, TypeError):
                raise ControlError("Existing config is invalid or customized; preserved for manual repair", EXIT_CONFIG) from None
        else:
            config_path.write_text(json.dumps({"scheduler": True, "legacy_scheduler": False, "device_operations": True}, indent=2) + "\n")
        self.private(config_path, 0o600)
        clients = self.runtime / "clients.json"
        self.private(clients, 0o600)
        try:
            registry = json.loads(clients.read_text())
            operator = registry.get("operator") if isinstance(registry, dict) else None
            valid = (isinstance(operator, dict) and isinstance(operator.get("token"), str)
                     and 16 <= len(operator["token"]) <= 4096
                     and isinstance(operator.get("scopes"), list) and "read" in operator["scopes"])
        except (OSError, ValueError):
            valid = False
        if not valid:
            raise ControlError("Client registry is missing or invalid; restore runtime/clients.json from backup or register an operator client. No scopes were fabricated.", EXIT_CONFIG)
        token = self.token()
        if not token or token != operator["token"]:
            raise ControlError("Operator token and registry do not match; existing credentials were preserved", EXIT_CONFIG)
        token_dir = self.runtime / "clients"
        self.private(token_dir, 0o700, directory=True)
        token_path = token_dir / "operator.token"
        if not token_path.exists():
            fd = os.open(token_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as output:
                output.write(token + "\n")
        self.private(token_path, 0o600)
        for name in ("pinespeak.sqlite3", "pinespeak.sqlite3-wal", "pinespeak.sqlite3-shm"):
            self.private(self.root / "data" / name, 0o600)
        if installed is None:
            with tempfile.NamedTemporaryFile(mode="w", prefix="pinespeak-unit-", delete=False) as output:
                output.write(UNIT_TEXT)
                staging = Path(output.name)
            try:
                self.run(["/usr/bin/install", "-o", "root", "-g", "root", "-m", "0644", str(staging), str(self.unit_path)], privileged=True)
                self.actions.append("installed missing canonical PineSpeak unit")
            finally:
                staging.unlink(missing_ok=True)
        self.systemctl("daemon-reload")
        self.systemctl("enable", "pinespeak.service")
        self.actions.append("validated configuration and private runtime permissions")

    def dependencies(self, report, *, repair=False):
        for unit, key in (("respeaker.service", "clip"), ("whisper.service", "whisper")):
            state = report["systemd"][unit]["ActiveState"]
            if state != "active":
                if state == "failed":
                    self.systemctl("reset-failed", unit)
                self.systemctl("start", unit)
            elif repair:
                healthy = report[key]["owner_healthy"] if key == "clip" else report[key]["healthy"]
                if not healthy:
                    safe = (not report["pinespeak"]["active_jobs"] and report["clip"]["rtc_active"] is False
                            and not report["clip"]["physical_recording"] and report["clip"]["busy"] is False)
                    safe = safe and (report["clip"]["state"] == "IDLE" if key == "clip" else report["whisper"]["explicitly_idle"])
                    if safe:
                        self.systemctl("restart", unit)
                    else:
                        self.actions.append("preserved " + unit + ": activity could not be proven idle")

    def wait_ready(self, timeout):
        deadline = self.clock() + timeout
        while True:
            report = self.status()
            if report["readiness"]["service_ready"]:
                return report
            if self.clock() >= deadline:
                return report
            self.sleep(min(1, max(0, deadline - self.clock())))

    def execute(self, action, *, force=False, timeout=45):
        report = self.status()
        if action == "status":
            return report, 0 if report["readiness"]["service_ready"] else EXIT_DEGRADED
        if action not in ("up", "down", "restart"):
            raise ControlError("Unknown lifecycle action", EXIT_CONFIG)
        if action == "down" and report["systemd"]["pinespeak.service"]["ActiveState"] in ("inactive", "failed"):
            report.update(action=action, actions=self.actions, warnings=[], stopped=True)
            return report, 0
        warnings = self.guard(report, force) if action in ("down", "restart") else []
        if action == "down":
            if report["systemd"]["pinespeak.service"]["ActiveState"] not in ("inactive", "failed"):
                self.systemctl("stop", "pinespeak.service")
            final = self.status()
            stopped = final["systemd"]["pinespeak.service"]["ActiveState"] in ("inactive", "failed")
            final.update(action=action, actions=self.actions, warnings=warnings, stopped=stopped)
            return final, 0 if stopped else 1
        if action == "restart":
            self.repair()
            # Recheck immediately before the downtime boundary.
            current = self.status()
            warnings = self.guard(current, force)
            if current["systemd"]["pinespeak.service"]["ActiveState"] not in ("inactive", "failed"):
                self.systemctl("stop", "pinespeak.service")
            self.dependencies(current, repair=True)
        else:
            self.dependencies(report)
        if report["systemd"]["pinespeak.service"]["ActiveState"] == "failed":
            self.systemctl("reset-failed", "pinespeak.service")
        self.systemctl("start", "pinespeak.service")
        final = self.wait_ready(timeout)
        final.update(action=action, actions=self.actions, warnings=warnings)
        return final, 0 if final["readiness"]["service_ready"] else EXIT_DEGRADED


def render(report):
    ready = report["readiness"]
    lines = ["PineSpeak: " + ("ready" if ready["service_ready"] else "not ready")]
    for unit, state in report["systemd"].items():
        lines.append("  " + unit + ": " + state["ActiveState"] + " / " + state["SubState"])
    clip = report["clip"]
    connection = "connected" if clip["connected"] is True else "away" if clip["connected"] is False else "unknown"
    lines.append("Clip: " + connection + " / " + clip["state"] + (" / busy" if clip["busy"] else ""))
    lines.append("Whisper: " + ("ready" if report["whisper"]["healthy"] else "unavailable"))
    lines.append("MCP: " + ("ready" if report["mcp"]["ready"] else "unavailable or unauthenticated"))
    lines.append("Worker: " + ("running" if report["pinespeak"]["worker_running"] else "not running")
                 + "; active jobs: " + str(report["pinespeak"]["active_jobs"]))
    lines.extend("  " + action for action in report.get("actions", []))
    lines.extend("Warning: " + warning for warning in report.get("warnings", []))
    if ready["clip_may_be_away"]:
        lines.append("The Clip may return later; library and background processing remain available.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pinespeak service", description=__doc__)
    parser.add_argument("action", choices=("up", "down", "status", "restart"))
    parser.add_argument("--json", action="store_true", help="Print a sanitized machine-readable status.")
    parser.add_argument("--timeout", type=int, default=45, choices=range(1, 121), metavar="1..120", help="Readiness wait in seconds (default: 45).")
    parser.add_argument("--force", action="store_true", help="Permit PineSpeak downtime during work; shared busy/unknown dependencies and Clip SD recordings are not stopped or deleted.")
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        message = "Run as the PineSpeak operator, or use the installed /bin command which drops root privileges."
        print(json.dumps({"error": message, "code": EXIT_CONFIG}) if args.json else message, file=sys.stderr)
        return EXIT_CONFIG
    try:
        report, code = ServiceControl().execute(args.action, force=args.force, timeout=args.timeout)
        print(json.dumps(report, indent=2) if args.json else render(report))
        return code
    except ControlError as error:
        print(json.dumps({"error": str(error), "code": error.code}) if args.json else str(error), file=sys.stderr)
        return error.code
    except (OSError, ValueError, TypeError):
        message = "PineSpeak control encountered an unreadable or invalid local configuration; existing data was preserved."
        print(json.dumps({"error": message, "code": EXIT_CONFIG}) if args.json else message, file=sys.stderr)
        return EXIT_CONFIG


if __name__ == "__main__":
    raise SystemExit(main())
