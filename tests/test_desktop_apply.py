import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("desktop_apply", Path(__file__).parents[1] / "scripts/apply_desktop_fixes.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


@pytest.fixture
def stage(tmp_path, monkeypatch):
    output, desktop = tmp_path / "stage", tmp_path / "desktop"
    output.mkdir()
    desktop.mkdir()
    monkeypatch.setattr(module, "STAGE", output)
    monkeypatch.setattr(module, "DESKTOPS", (desktop,))
    monkeypatch.setattr(module, "VIDBOX", tmp_path / "vidbox")
    entries = []

    def add(name, old=b"old", new=b"new"):
        target, staged, backup = desktop / name, output / (name + ".new"), output / (name + ".old")
        if old is not None:
            target.write_bytes(old)
            backup.write_bytes(old)
        staged.write_bytes(new)
        entries.append({"target": str(target), "staged": str(staged), "backup": str(backup) if old is not None else None,
                        "original_sha256": module.sha(old) if old is not None else None, "sha256": module.sha(new)})
        return target

    return add, {"schema": 1, "files": entries}, desktop


def test_all_baselines_are_checked_before_any_write(stage):
    add, manifest, _ = stage
    first, second = add("main.js"), add("preload.js")
    second.write_bytes(b"concurrent edit")
    with pytest.raises(ValueError, match="Baseline changed"):
        module.prepare(manifest)
    assert first.read_bytes() == b"old"
    assert second.read_bytes() == b"concurrent edit"


@pytest.mark.parametrize("original", [b"old", None])
def test_failed_batch_rolls_back_written_files(stage, monkeypatch, original):
    add, manifest, _ = stage
    first, second = add("main.js", old=original), add("preload.js")
    prepared = module.prepare(manifest)
    write = module.atomic_write

    def fail_second(file, data):
        if file == second:
            raise OSError("simulated unavailable share")
        write(file, data)

    monkeypatch.setattr(module, "atomic_write", fail_second)
    with pytest.raises(OSError, match="unavailable share"):
        module.apply(prepared)
    assert module.read_optional(first) == original
    assert second.read_bytes() == b"old"


def test_staged_tampering_and_unlisted_paths_are_rejected(stage):
    add, manifest, desktop = stage
    add("main.js")
    entry = manifest["files"][0]
    Path(entry["staged"]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="Staged content changed"):
        module.prepare(manifest)
    entry["target"] = str(desktop / "config.json")
    with pytest.raises(ValueError, match="non-allowlisted"):
        module.prepare(manifest)


def test_checked_batch_writes_only_reviewed_contents(stage):
    add, manifest, _ = stage
    first, second = add("main.js"), add("preload.js", old=None)
    assert module.apply(module.prepare(manifest)) == 2
    assert first.read_bytes() == second.read_bytes() == b"new"
