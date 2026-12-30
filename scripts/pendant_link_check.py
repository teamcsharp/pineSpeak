#!/usr/bin/env python3
"""Runs on Spark every half minute and frees the pendant from a Bluetooth link that is not there.

After a restart BlueZ can go on saying "Connected" although the radio has no link to the pendant. The
pendant then calls in vain, and nothing that asks BlueZ politely ends that state; restarting BlueZ does,
and the pairing stays. This only happens when two looks in a row agree and no other device is connected.
"""
import json
import subprocess
import sys
import time
import urllib.request

PENDANT = "F9:6B:1C:0B:81:12"
SERVICE = "http://127.0.0.1:5000/api/button-events?after=0"


def run(*command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=8).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None


def look():
    """What BlueZ says, what the radio has, and what the pendant's own service has."""
    bluez, radio = run("bluetoothctl", "devices", "Connected"), run("hcitool", "con")
    try:
        with urllib.request.urlopen(SERVICE, timeout=4) as answer:
            served = json.load(answer).get("connected") is True
    except (OSError, ValueError):
        served = None
    return {"bluez": None if bluez is None else [line.split()[1].upper() for line in bluez.splitlines() if line.startswith("Device ")],
            "radio": None if not radio or "Connections" not in radio else radio.upper(), "served": served}


def stuck(seen):
    """Only when every answer is there: no answer is no reason to restart anything."""
    return (seen["bluez"] == [PENDANT] and seen["radio"] is not None and PENDANT not in seen["radio"] and seen["served"] is False)


def check(look=look, wait=time.sleep, restart=lambda name: run("sudo", "-n", "systemctl", "restart", "--no-block", name)):
    if not stuck(look()):
        return False
    wait(8)
    if not stuck(look()):
        return False
    restart("bluetooth")
    wait(4)
    restart("respeaker")
    return True


if __name__ == "__main__":
    if check():
        print("The pendant's Bluetooth link was stuck: BlueZ and the pendant service were restarted", file=sys.stderr)
