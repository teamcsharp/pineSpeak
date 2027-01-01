"""Add the required companion history entries to an existing staged manifest."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


PROMPT = 'Include visible PineCam and Stagefright graphics in desktop sharing, and let screenshot and annotation tools appear above them.'

HISTORY = f'''### #661 · 010127 · ~00:50 CST

**Prompt:** "{PROMPT}"

- Root causes: `PineCamPicture`, `RegionFrame`, the HUD dot and swarm explicitly excluded their windows from OS capture; Stagefright's guard and gboxAvatar's timer/blur handler repeatedly moved their windows above a newly opened screenshot or annotation tool.
- `source/electron/showInCaptures.ts`, `pinecam.ts`, `regionFrame.ts`, `stagefright.ts`: visible camera, entrance, dot, swarm, constellation and menu remain visible in desktop sharing. Display affinity is reset on show. Entrance graphics keep their click-through behavior.
- `source/electron/stagefright.ts`, `gboxAvatar.ts`: normal floating topmost order; HUD health checks still repair a lost window and follow monitor changes, but do not periodically raise the HUD/camera over another app. Removed the avatar's repeated timer and blur raises. The avatar's explicit `hideFromCapture` preference remains honored, false by default.
- Companion PineSpeak/PineBox changes: Live Link and entry/volume panels use normal floating order; PineBox's talk overlay no longer reasserts topmost on every status refresh. These are maintained in PineSpeak/the PineBox runner, not this repository.
- Verification: 173 Node regression tests passed (six focused capture/topmost tests plus 167 Live Link tests); staged changes passed the full vidBox Electron typecheck, and companion CJS syntax checks passed. Build and live Discord/ShareX capture confirmation are pending; no camera/microphone activation or running-app restart was performed for these checks.

Tokens/Time: measured backfill pending

---

'''

CHANGELOG = '''## v31.409.0 - Camera and Stagefright graphics appear in desktop sharing   -   010127

**Fixed**
- PineCam, Stagefright's entrance graphics, recording dot and swarm no longer request exclusion from OS screen capture. The visible camera and graphics can be included in Discord desktop sharing, screenshots and screen recordings.
- Stagefright menus and camera/avatars stop repeatedly raising themselves above ShareX or other newly opened screenshot/annotation tools. Floating windows retain ordinary always-on-top behavior; the HUD health check still repairs missing windows and follows monitor changes.
- Entrance graphics remain click-through. The avatar's explicit hide-from-capture preference still applies and remains off by default.

**Verification**
- 173 Node regression tests passed, including six focused capture/topmost checks; full staged vidBox Electron typecheck and companion CJS syntax checks passed. Build and live Discord/ShareX verification are pending. No camera/microphone activation or running-app restart was part of testing.

---

'''


def main() -> None:
    output = Path("runtime/capture-visibility").resolve()
    manifest = output / "manifest.json"
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    for filename, marker, content in (
        ("prompt_history.md", b"### #660 ", HISTORY),
        ("changelog.md", b"## v31.408.0 ", CHANGELOG),
    ):
        target = Path("C:/_tools/vidBox/docs") / filename
        original = target.read_bytes()
        index = original.index(marker)
        if original[:index].find(b"### #661 ") >= 0 or original[:index].find(b"## v31.409.0 ") >= 0:
            raise ValueError("Newer entry already exists; review before staging")
        newline = "\r\n" if b"\r\n" in original else "\n"
        staged_bytes = original[:index] + content.replace("\n", newline).encode("utf-8") + original[index:]
        dest = output / "vidbox/docs" / filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(staged_bytes)
        entry = {"target": str(target), "staged": str(dest), "original_sha256": hashlib.sha256(original).hexdigest(), "sha256": hashlib.sha256(staged_bytes).hexdigest()}
        entries = [item for item in entries if Path(item["target"]) != target]
        entries.append(entry)
        print(json.dumps(entry))
    manifest.write_text(json.dumps(entries, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
