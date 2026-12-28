"""The Clip must be reached through the adapter it is paired with, not bleak's default."""
import asyncio
import re
import sys
import textwrap
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

PATCH = Path(__file__).resolve().parents[1] / "integrations/respeaker_clip_sdk.patch"
CLIP = "F9:6B:1C:0B:81:12"
NODE = "dev_" + CLIP.replace(":", "_")


def choose(monkeypatch, properties, address=CLIP):
    added = "\n".join(line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines() if line.startswith("+"))
    source = re.search(r"    async def _pinespeak_adapter\(self\):\n.*?(?=\n    (?:async )?def )", added, re.S).group(0)

    async def manager():
        if properties is None:
            raise OSError("no bus")
        return SimpleNamespace(_properties={k: {"org.bluez.Device1": v} for k, v in properties.items()})

    name = "bleak.backends.bluezdbus.manager"
    for part in ("bleak", "bleak.backends", "bleak.backends.bluezdbus", name):
        monkeypatch.setitem(sys.modules, part, ModuleType(part))
    sys.modules[name].get_global_bluez_manager = manager
    scope = {}
    exec(textwrap.dedent(source), scope)
    return asyncio.run(scope["_pinespeak_adapter"](SimpleNamespace(address=address, _debug=False)))


@pytest.mark.parametrize("properties, expected", [
    ({f"/org/bluez/hci1/{NODE}": {"Paired": False, "Connected": True},
      f"/org/bluez/hci0/{NODE}": {"Paired": True, "Connected": False}}, "/org/bluez/hci0"),
    ({f"/org/bluez/hci1/{NODE}": {"Paired": True}}, "/org/bluez/hci1"),
    ({f"/org/bluez/hci0/{NODE}": {"Paired": True, "Connected": False},
      f"/org/bluez/hci1/{NODE}": {"Paired": True, "Connected": True}}, "/org/bluez/hci1"),
    ({"/org/bluez/hci1/dev_00_11_22_33_44_55": {"Paired": True}}, None),
    ({}, None),
    (None, None),
])
def test_the_paired_adapter_is_used(monkeypatch, properties, expected):
    assert choose(monkeypatch, properties) == expected


def test_no_address_falls_back_to_the_default(monkeypatch):
    assert choose(monkeypatch, {}, address=None) is None


def test_the_client_is_given_the_chosen_adapter():
    text = PATCH.read_text(encoding="utf-8")
    assert '{"bluez": {"adapter": adapter.rsplit("/", 1)[-1]}}' in text
    assert "await self._pinespeak_adapter() or manager.get_default_adapter()" in text
