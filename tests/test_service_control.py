"""Lifecycle checks use temporary files and mock systemd/HTTP; no real service changes."""
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from pinespeak.service_control import ServiceControl, ControlError, UNIT_TEXT, UNITS, EXIT_BUSY, EXIT_CONFIG


class Harness:
    def __init__(self, root):
        self.root = root
        self.states = {unit: "active" for unit in UNITS}
        self.calls = []
        self.jobs = 0
        self.clip_state = "IDLE"
        self.connected = True
        self.rtc = False
        self.button = False
        self.http_down = False
        self.fail_verb = None
        self.whisper_ok = True
        self.whisper_idle = False
        self.time = 0
        (root / "runtime/clients").mkdir(parents=True)
        (root / "data").mkdir()
        (root / "services").mkdir()
        (root / ".venv/bin").mkdir(parents=True)
        (root / ".venv/bin/pinespeak").write_text("fixture")
        (root / "services/pinespeak.service").write_text(UNIT_TEXT)
        self.unit = root / "installed.service"
        self.unit.write_text(UNIT_TEXT)
        self.secret = "fixture-operator-secret-never-print"
        (root / "runtime/clients/operator.token").write_text(self.secret)
        (root / "runtime/clients.json").write_text(json.dumps({"operator": {"token": self.secret, "scopes": ["read", "write"]}}))
        (root / "runtime/config.json").write_text('{"scheduler":true,"legacy_scheduler":false,"device_operations":true}')
        with sqlite3.connect(root / "data/pinespeak.sqlite3") as db:
            db.execute("CREATE TABLE jobs(state TEXT)")
        client = httpx.Client(transport=httpx.MockTransport(self.http))
        self.control = ServiceControl(root, runner=self.run, client=client, unit_path=self.unit,
                                      clock=lambda: self.time, sleep=self.sleep)

    def sleep(self, seconds):
        self.time += seconds

    def run(self, command, **kwargs):
        assert kwargs["timeout"] <= 40
        self.calls.append(command)
        offset = 2 if command[:2] == ["sudo", "-n"] else 0
        args = command[offset:]
        if args[0] == "/usr/bin/systemctl":
            verb = args[1]
            if verb == "show":
                state = self.states[args[2]]
                return SimpleNamespace(returncode=0, stdout=f"LoadState=loaded\nActiveState={state}\nSubState={'running' if state=='active' else 'dead'}\nResult=success\n")
            if verb == self.fail_verb:
                return SimpleNamespace(returncode=1, stdout="", stderr="private failure detail")
            if verb in ("start", "restart"):
                self.states[args[2]] = "active"
            elif verb == "stop":
                self.states[args[2]] = "inactive"
            return SimpleNamespace(returncode=0, stdout="")
        if args[0] == "/usr/bin/install":
            shutil.copyfile(args[-2], args[-1])
            return SimpleNamespace(returncode=0, stdout="")
        raise AssertionError(command)

    def http(self, request):
        path, port = request.url.path, request.url.port
        if port == 8179 and (self.http_down or self.states["pinespeak.service"] != "active"):
            raise httpx.ConnectError("fixture secret must not be exposed", request=request)
        if port == 5000:
            if path == "/api/rtc":
                value = {"ok": True, "active": self.rtc}
            else:
                value = {"ok": True, "connected": self.connected, "state": self.clip_state}
        elif port == 8178:
            value = {"status": "ok" if self.whisper_ok else "error", "busy": not self.whisper_idle}
        elif path == "/healthz":
            value = {"status": "ok"}
        else:
            assert request.headers.get("Authorization") == "Bearer " + self.secret
            if path.endswith("/health"):
                value = {"worker_running": True, "scheduler": "pinespeak", "counts": {"jobs": {"transcribing": self.jobs}}, "clip": {"busy": bool(self.jobs)}}
            elif path.endswith("/button-link"):
                value = {"active": self.button}
            elif path.endswith("/live-link"):
                value = {"active": self.rtc, "id": "private-lease-not-printed"}
            elif path == "/mcp":
                assert json.loads(request.content)["method"] == "initialize"
                value = {"result": {"protocolVersion": "2025-06-18"}}
            else:
                raise AssertionError(path)
        return httpx.Response(200, json=value)

    def mutations(self):
        return [call for call in self.calls if call[:2] == ["sudo", "-n"]]


@pytest.fixture
def harness(tmp_path):
    return Harness(tmp_path)


def test_status_away_is_service_ready_and_sanitized(harness):
    harness.connected = False
    report, code = harness.control.execute("status")
    assert code == 0 and report["readiness"]["service_ready"]
    assert report["readiness"]["clip_may_be_away"] and not report["readiness"]["capture_ready"]
    assert harness.secret not in json.dumps(report)
    assert "private-lease" not in json.dumps(report)
    assert harness.mutations() == []


def test_status_down_without_credential_is_useful(harness):
    harness.states["pinespeak.service"] = "inactive"
    (harness.root / "runtime/clients/operator.token").unlink()
    (harness.root / "runtime/clients.json").unlink()
    report, code = harness.control.execute("status")
    assert code == 3 and report["pinespeak"]["operator_credential_available"] is False
    assert report["clip"]["connected"] and report["pinespeak"]["active_jobs"] == 0
    assert harness.mutations() == []


@pytest.mark.parametrize("busy", ["recording", "rtc", "button", "jobs", "unknown"])
def test_downtime_refuses_busy_work(harness, busy):
    if busy == "recording": harness.clip_state = "RECORDING"
    elif busy == "rtc": harness.rtc = True
    elif busy == "button": harness.button = True
    elif busy == "jobs": harness.jobs = 1
    else: harness.clip_state = None
    with pytest.raises(ControlError) as failure:
        harness.control.execute("down")
    assert failure.value.code == EXIT_BUSY and harness.mutations() == []


def test_forced_down_only_stops_pinespeak_and_is_idempotent(harness):
    harness.clip_state = "RECORDING"
    report, code = harness.control.execute("down", force=True)
    assert code == 0 and report["stopped"] and report["warnings"]
    assert harness.states["respeaker.service"] == harness.states["whisper.service"] == "active"
    assert harness.mutations() == [["sudo", "-n", "/usr/bin/systemctl", "stop", "pinespeak.service"]]
    harness.calls.clear()
    assert harness.control.execute("down", force=True)[1] == 0
    assert harness.mutations() == []


def test_up_starts_dependencies_before_pinespeak(harness):
    harness.states = {"pinespeak.service": "inactive", "respeaker.service": "failed", "whisper.service": "inactive"}
    report, code = harness.control.execute("up", timeout=1)
    assert code == 0 and report["readiness"]["service_ready"]
    assert [c[3:] for c in harness.mutations()] == [
        ["reset-failed", "respeaker.service"], ["start", "respeaker.service"],
        ["start", "whisper.service"], ["start", "pinespeak.service"]]


def test_restart_preserves_database_and_repairs_modes(harness):
    database = harness.root / "data/pinespeak.sqlite3"
    original = database.read_bytes()
    config = harness.root / "runtime/config.json"
    config.chmod(0o664)
    report, code = harness.control.execute("restart", timeout=1)
    assert code == 0 and report["readiness"]["service_ready"]
    assert database.read_bytes() == original and config.stat().st_mode & 0o777 == 0o600
    assert [c[3:] for c in harness.mutations()] == [
        ["daemon-reload"], ["enable", "pinespeak.service"], ["stop", "pinespeak.service"], ["start", "pinespeak.service"]]


@pytest.mark.parametrize("invalid", ["missing_clients", "invalid_clients", "foreign_unit", "config_symlink"])
def test_restart_preserves_invalid_configuration_without_downtime(harness, invalid):
    if invalid == "missing_clients": (harness.root / "runtime/clients.json").unlink()
    elif invalid == "invalid_clients": (harness.root / "runtime/clients.json").write_text("{}")
    elif invalid == "foreign_unit": harness.unit.write_text(UNIT_TEXT + "# custom\n")
    else:
        config = harness.root / "runtime/config.json"
        config.unlink()
        config.symlink_to(harness.unit)
    with pytest.raises(ControlError) as failure:
        harness.control.execute("restart", timeout=1)
    assert failure.value.code == EXIT_CONFIG
    assert harness.mutations() == [] and harness.states["pinespeak.service"] == "active"


def test_restart_restores_missing_operator_file_from_existing_registry(harness):
    token = harness.root / "runtime/clients/operator.token"
    token.unlink()
    harness.control.execute("restart", timeout=1)
    assert token.read_text().strip() == harness.secret
    assert token.stat().st_mode & 0o777 == 0o600


def test_restart_preserves_shared_unhealthy_model_without_idle_proof(harness):
    harness.whisper_ok = False
    report, code = harness.control.execute("restart", timeout=1)
    assert code == 3 and harness.time == 1
    assert not any(call[3:]==["restart", "whisper.service"] for call in harness.mutations())
    assert any("preserved whisper.service" in value for value in report["actions"])


def test_restart_can_recover_explicitly_idle_unhealthy_model(harness):
    harness.whisper_ok = False
    harness.whisper_idle = True
    harness.control.execute("restart", timeout=1)
    assert any(call[3:]==["restart", "whisper.service"] for call in harness.mutations())


def test_system_failure_is_sanitized_and_no_followup_start(harness):
    harness.fail_verb = "stop"
    with pytest.raises(ControlError) as failure:
        harness.control.execute("down")
    assert "private" not in str(failure.value)
    assert harness.states["pinespeak.service"] == "active"


def test_fixed_units_reject_shared_stop_and_arbitrary_names(harness):
    for verb, unit in [("stop", "whisper.service"), ("enable", "whisper.service"), ("restart", "sshd.service"), ("daemon-reload", "anything")]:
        with pytest.raises(ControlError):
            harness.control.systemctl(verb, unit)
    assert harness.mutations() == []


def installer_module():
    path = Path(__file__).resolve().parents[1] / "scripts/install_commands.py"
    spec = importlib.util.spec_from_file_location("pinespeak_install_commands_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_usrmerge_foreign_commands_and_idempotence(tmp_path, monkeypatch):
    module = installer_module()
    real_bin = tmp_path / "usr/bin"
    real_bin.mkdir(parents=True)
    alias = tmp_path / "bin"
    alias.symlink_to(real_bin)
    libexec = tmp_path / "usr/local/libexec"
    libexec.mkdir(parents=True)
    root = tmp_path / "checkout"
    (root / "runtime").mkdir(parents=True)
    monkeypatch.setattr(module, "protected_directory", lambda path: None)
    real_fingerprint = module.fingerprint
    def fingerprint(path):
        result = real_fingerprint(path)
        if result["kind"] == "file": result["uid"] = 0
        return result
    monkeypatch.setattr(module, "fingerprint", fingerprint)
    prepared = module.plan(root, bin_dir=alias, libexec=libexec)
    assert prepared["bin_dir"] == real_bin and len(prepared["changes"]) == 5
    assert "runuser" in prepared["content"].decode()
    assert prepared["content"].decode().index("runuser") < prepared["content"].decode().index(" -I -m ")
    subprocess.run(["/bin/sh", "-n"], input=prepared["content"], check=True)
    helper = libexec / "pinespeak-control"
    helper.write_bytes(prepared["content"]); helper.chmod(0o755)
    for name in module.NAMES: (real_bin / name).symlink_to(helper)
    assert module.plan(root, bin_dir=alias, libexec=libexec)["changes"] == []
    command = real_bin / "pinespeak_up"
    command.unlink(); command.write_text("foreign")
    with pytest.raises(module.InstallError, match="foreign command"):
        module.plan(root, bin_dir=alias, libexec=libexec)
    assert command.read_text() == "foreign"


def test_installer_rejects_concurrent_changes_before_any_install(tmp_path, monkeypatch):
    module = installer_module()
    binary = tmp_path / "bin"; binary.mkdir()
    libexec = tmp_path / "libexec"; libexec.mkdir()
    monkeypatch.setattr(module, "protected_directory", lambda path: None)
    prepared = module.plan(tmp_path, bin_dir=binary, libexec=libexec)
    (binary / "pinespeak_status").write_text("concurrent change")
    calls = []
    with pytest.raises(module.InstallError, match="changed"):
        module.apply_plan(prepared, runner=lambda *a, **kw: calls.append(a))
    assert calls == []


def test_installer_apply_backup_and_repeat_are_idempotent(tmp_path, monkeypatch):
    module = installer_module()
    binary = tmp_path / "bin"; binary.mkdir()
    libexec = tmp_path / "libexec"; libexec.mkdir()
    root = tmp_path / "checkout"; (root / "runtime").mkdir(parents=True)
    monkeypatch.setattr(module, "protected_directory", lambda path: None)
    original_fingerprint = module.fingerprint
    def fingerprint(path):
        result = original_fingerprint(path)
        if result["kind"] == "file": result["uid"] = 0
        return result
    monkeypatch.setattr(module, "fingerprint", fingerprint)
    calls = []
    def runner(command, **kwargs):
        assert command[:2] == ["sudo", "-n"] and kwargs["timeout"] == 20
        calls.append(command)
        args = command[2:]
        if args[0] == "/usr/bin/install" and "-d" in args:
            Path(args[-1]).mkdir(parents=True, exist_ok=True)
        elif args[0] == "/usr/bin/install":
            shutil.copyfile(args[-2], args[-1])
            Path(args[-1]).chmod(int(args[args.index("-m")+1], 8))
        elif args[0] == "/usr/bin/ln":
            Path(args[-1]).symlink_to(args[-2])
        elif args[0] == "/usr/bin/cp":
            shutil.copy2(args[-2], args[-1])
        else:
            raise AssertionError(command)
        return SimpleNamespace(returncode=0, stdout="")
    prepared = module.plan(root, bin_dir=binary, libexec=libexec)
    first_backup = module.apply_plan(prepared, runner=runner)
    assert first_backup.is_dir()
    again = module.plan(root, bin_dir=binary, libexec=libexec)
    assert again["changes"] == []
    calls.clear()
    assert module.apply_plan(again, runner=runner) is None and calls == []
    old_launcher = prepared["content"]
    build = module.launcher
    monkeypatch.setattr(module, "launcher", lambda *args: build(*args) + b"# managed update\n")
    upgrade = module.plan(root, bin_dir=binary, libexec=libexec)
    assert upgrade["changes"] == [str(libexec / "pinespeak-control")]
    backup = module.apply_plan(upgrade, runner=runner)
    assert (backup / "pinespeak-control").read_bytes() == old_launcher
    assert module.plan(root, bin_dir=binary, libexec=libexec)["changes"] == []


def test_already_down_is_success_without_disrupting_busy_clip(harness):
    harness.states["pinespeak.service"] = "inactive"
    harness.clip_state = "RECORDING"
    report, code = harness.control.execute("down")
    assert code == 0 and report["stopped"] and harness.mutations() == []
    assert harness.states["respeaker.service"] == "active"
