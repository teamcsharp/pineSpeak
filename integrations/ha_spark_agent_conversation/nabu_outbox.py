"""Keeps every Nabu utterance on disk until PineSpeak has confirmed its words."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


class NabuOutbox:
    """One .pcm (16 kHz mono 16-bit) and one .json per utterance. Blocking calls."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _write(self, path: Path, data: bytes) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(path.suffix + ".part")
        with open(partial, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(partial, path)

    def add(self, key: str, pcm: bytes, *, inject: bool) -> None:
        self._write(self.directory / f"{key}.pcm", pcm)
        self._write(
            self.directory / f"{key}.json",
            json.dumps({"id": key, "at": time.time(), "inject": inject, "text": None}).encode(),
        )

    def set_text(self, key: str, text: str) -> None:
        path = self.directory / f"{key}.json"
        if path.is_file():
            self._write(path, json.dumps({**json.loads(path.read_text()), "text": text}).encode())

    def entries(self) -> list[dict[str, Any]]:
        found = []
        for path in sorted(self.directory.glob("*.json")) if self.directory.is_dir() else []:
            try:
                item = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if item.get("id") == path.stem:
                found.append(item)
        return sorted(found, key=lambda item: item.get("at") or 0)

    def audio(self, key: str) -> bytes:
        return (self.directory / f"{key}.pcm").read_bytes()

    def remove(self, key: str) -> None:
        for suffix in (".json", ".pcm"):
            (self.directory / f"{key}{suffix}").unlink(missing_ok=True)
