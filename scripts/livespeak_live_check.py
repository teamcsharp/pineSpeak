"""Read-only liveSpeak deployment checks; no capture, lease, or library mutation."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SERVICE_ORIGIN = "http://127.0.0.1:8179"
SERVICE = SERVICE_ORIGIN + "/api/v1/pinespeak"
BRIDGE = "http://127.0.0.1:8096/api/pinespeak"
SDK = "http://127.0.0.1:5000"
STATES = {"IDLE", "RECORDING", "PAUSED", "STREAMING", "WIFI_SYNC", "UNINITIALIZED", "ERROR"}
REQUIRED_CAPABILITIES = {"physical-button-dictation", "automatic-return-sync", "recordings", "transcription"}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def sdk_summary(snapshot):
    require(isinstance(snapshot, dict) and snapshot.get("ok") is True, "SDK observer is unavailable")
    require(isinstance(snapshot.get("boot_id"), str) and bool(snapshot["boot_id"]), "SDK boot identity is missing")
    for field in ("cursor", "connection_epoch", "errors"):
        require(integer(snapshot.get(field)), "SDK observer counter is invalid")
    require(isinstance(snapshot.get("connected"), bool), "SDK connection state is invalid")
    require(snapshot.get("state") is None or snapshot["state"] in STATES, "SDK device state is invalid")
    require(isinstance(snapshot.get("events"), list), "SDK observer events are invalid")
    return {
        "connected": snapshot["connected"],
        "state": snapshot.get("state"),
        "cursor": snapshot["cursor"],
        "connection_epoch": snapshot["connection_epoch"],
        "events_in_page": len(snapshot["events"]),
        "errors": snapshot["errors"],
        "last_error_present": snapshot.get("last_error") is not None,
    }


def button_summary(status):
    require(isinstance(status, dict), "Button-link status is invalid")
    require(status.get("supported") is True, "Physical-button support is unavailable")
    require(status.get("active") is False, "A computer is already watching; this check will not disarm it")
    require("id" not in status and "lease_id" not in status, "Shared status must not expose a lease identity")
    require(status.get("mode") == "physical_button", "Button-link mode is invalid")
    return {
        "supported": status["supported"],
        "active": status["active"],
        "connected": status.get("connected") is True,
        "state": status.get("state") if status.get("state") in {"idle", "armed", "recording", "processing", "closed"} else "unknown",
        "mode": status["mode"],
        "lease_identity_exposed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-library-count", type=int)
    args = parser.parse_args()
    require(args.expected_library_count is None or args.expected_library_count >= 0, "Expected library count must be nonnegative")
    token = (ROOT / "runtime/clients/pinebox-pip.token").read_text().strip()
    require(bool(token), "Pine Box service credential is missing")
    config = json.loads(subprocess.check_output(
        ["docker", "inspect", "spark-agent"], text=True, stderr=subprocess.DEVNULL))[0]
    env = dict(item.split("=", 1) for item in config["Config"]["Env"] if "=" in item)
    key = env.get("SPARK_AGENT_API_KEY", "")
    require(bool(key), "Pine Box API credential is missing")
    report = {
        "checked_at": time.time(),
        "status": "passed",
        "http_method": "GET",
        "capture_started": False,
        "recording_commands_sent": False,
        "watch_started_or_stopped": False,
        "recordings_mutated": False,
        "audio_fetched": False,
        "transcript_contents_exposed": False,
        "physical_end_to_end_tested": False,
        "windows_rebuild_required": True,
    }
    with httpx.Client(timeout=20, trust_env=False, follow_redirects=False) as client:
        def read(base, route, credential=None, params=None):
            headers = {"Authorization": "Bearer " + credential} if credential else {}
            response = client.get(base + route, headers=headers, params=params)
            require(response.status_code == 200, "A read-only deployment endpoint did not return HTTP 200")
            return response.json()

        def library_counts(base, credential):
            counts = {}
            for scope in ("exclude", "only"):
                value = read(base, "/entries", credential, {"limit": 1, "trash": scope})
                require(isinstance(value, dict) and integer(value.get("total")), "Library count is invalid")
                counts["saved" if scope == "exclude" else "trash"] = value["total"]
            return counts

        before = library_counts(SERVICE, token)
        first = read(SDK, "/api/button-events", params={"after": 0})
        first_summary = sdk_summary(first)
        service_button = button_summary(read(SERVICE, "/button-link", token))
        bridge_button = button_summary(read(BRIDGE, "/button-link", key))
        unauth = {
            "pinespeak": client.get(SERVICE + "/button-link").status_code,
            "pinebox": client.get(BRIDGE + "/button-link").status_code,
        }
        require(all(value == 401 for value in unauth.values()), "Unauthenticated button-link status must return HTTP 401")
        descriptor = read(SERVICE_ORIGIN, "/.well-known/pinespeak.json")
        capabilities = descriptor.get("capabilities", [])
        require(isinstance(capabilities, list) and REQUIRED_CAPABILITIES.issubset(set(capabilities)), "Required PineSpeak capabilities are not advertised")
        health = read(SERVICE, "/health", token)
        require(health.get("worker_running") is True, "PineSpeak background worker is not running")
        require(health.get("scheduler") == "pinespeak", "PineSpeak automatic scheduling is not enabled")
        require(health.get("device_operations") is True, "PineSpeak device operations are disabled")
        bridge_status = read(BRIDGE, "/status", key)
        require(bridge_status.get("service_connected") is True, "Pine Box cannot reach PineSpeak")
        second = read(SDK, "/api/button-events", params={"after": first["cursor"]})
        second_summary = sdk_summary(second)
        boot_stable = first["boot_id"] == second["boot_id"]
        require(boot_stable, "SDK observer restarted between read-only snapshots")
        require(second["cursor"] >= first["cursor"], "SDK event cursor regressed")
        require(not second.get("gap"), "SDK event cursor has an observation gap")
        require(first["errors"] == 0 and second["errors"] == 0, "SDK observer reports errors")
        after = library_counts(SERVICE, token)
        bridge_counts = library_counts(BRIDGE, key)
        require(before == after == bridge_counts, "Library counts changed or differ between PineSpeak and Pine Box")
        if args.expected_library_count is not None:
            require(after["saved"] == args.expected_library_count, "Library count differs from the deployment baseline")
        report["sdk"] = {
            "snapshot_gets": 2,
            "first": first_summary,
            "second": second_summary,
            "boot_stable": boot_stable,
            "connection_epoch_stable": first["connection_epoch"] == second["connection_epoch"],
            "cursor_delta": second["cursor"] - first["cursor"],
            "error_delta": second["errors"] - first["errors"],
        }
        report["pinespeak"] = service_button
        report["pinebox"] = bridge_button | {"service_connected": True}
        report["unauthenticated_status"] = unauth
        report["advertised_capabilities"] = sorted(REQUIRED_CAPABILITIES)
        report["background_worker"] = {
            "running": True, "scheduler": "pinespeak", "device_operations": True,
        }
        report["library"] = {
            "before": before, "after": after, "pinebox": bridge_counts, "counts_equal": True,
            "matches_expected_baseline": args.expected_library_count is None or after["saved"] == args.expected_library_count,
        }
    services = {}
    for name in ("pinespeak.service", "respeaker.service", "whisper.service"):
        result = subprocess.run(["systemctl", "is-active", name], text=True, capture_output=True)
        services[name] = result.stdout.strip() if result.stdout.strip() in {"active", "inactive", "failed", "activating", "deactivating"} else "unknown"
        require(result.returncode == 0 and services[name] == "active", "A required system service is not active")
    report["services"] = services
    report["pinebox_container_running"] = config.get("State", {}).get("Running") is True
    require(report["pinebox_container_running"], "Pine Box container is not running")
    (ROOT / "docs/livespeak-live-results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print(json.dumps({"status": "failed", "check": str(error), "capture_started": False, "recordings_mutated": False}))
        sys.exit(1)
    except Exception as error:
        # Do not print upstream responses, environment values, credentials, or content.
        print(json.dumps({"status": "failed", "error_type": type(error).__name__, "capture_started": False, "recordings_mutated": False}))
        sys.exit(1)
