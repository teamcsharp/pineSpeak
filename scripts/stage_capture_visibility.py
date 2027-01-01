"""Stage narrow capture-visibility fixes for the companion desktop repositories.

This only writes below --output. The manifest records original and staged hashes
so a separate, approved application step can detect concurrent source edits.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def replace(text: str, old: str, new: str, count: int = 1) -> str:
    if text.count(old) != count:
        raise ValueError(f"Expected {count} occurrences, found {text.count(old)}: {old[:120]}")
    return text.replace(old, new)


def stage(vidbox: Path, pinebox: Path, output: Path) -> list[dict]:
    entries = []

    def put(target: Path, rel: str, change) -> None:
        original = target.read_bytes() if target.exists() else None
        text = original.decode("utf-8").replace("\r\n", "\n") if original else ""
        edited = change(text)
        newline = "\r\n" if original and b"\r\n" in original else "\n"
        content = edited.replace("\n", newline).encode("utf-8")
        dest = output / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        entries.append({"target": str(target), "staged": str(dest.resolve()), "original_sha256": sha(original) if original else None, "sha256": sha(content)})

    helper = '''import type { BrowserWindow } from 'electron'

/** Camera, status, and entrance graphics are part of the user's visible desktop.
 * Reapply on show because Windows can reset display affinity for hidden windows. */
export function showInCaptures(w: BrowserWindow): void {
  const apply = (): void => { if (!w.isDestroyed()) w.setContentProtection(false) }
  apply()
  w.on('show', apply)
}
'''
    put(vidbox / "electron/showInCaptures.ts", "vidbox/electron/showInCaptures.ts", lambda _: helper)

    def pinecam(t: str) -> str:
        t = replace(t, "import { leaveOutOfRecordings } from './leaveOut'", "import { showInCaptures } from './showInCaptures'")
        t = replace(t, "    // Never part of the screen recording: its own recording can be placed on the video afterwards.\n    leaveOutOfRecordings(w)", "    // The visible camera belongs in Discord sharing and desktop screenshots.\n    showInCaptures(w)")
        return replace(t, "setAlwaysOnTop(true, 'screen-saver')", "setAlwaysOnTop(true, 'floating')", 2)

    put(vidbox / "electron/pinecam.ts", "vidbox/electron/pinecam.ts", pinecam)

    def frame(t: str) -> str:
        t = replace(t, "import { leaveOutOfRecordings } from './leaveOut'", "import { showInCaptures } from './showInCaptures'")
        t = replace(t, "It takes no clicks and is in no recording,", "It takes no clicks and remains visible in desktop sharing,")
        t = replace(t, "// Empty until it is told what to draw, which is after it was left out of recordings again.", "// Empty until it is told what to draw; ordinary floating order yields to capture tools.")
        t = replace(t, "leaveOutOfRecordings(w)", "showInCaptures(w)")
        return replace(t, "setAlwaysOnTop(true, 'screen-saver')", "setAlwaysOnTop(true, 'floating')", 2)

    put(vidbox / "electron/regionFrame.ts", "vidbox/electron/regionFrame.ts", frame)

    def stagefright(t: str) -> str:
        t = replace(t, "import { leaveOutOfRecordings } from './leaveOut'", "import { showInCaptures } from './showInCaptures'")
        t = replace(t, "import { cameraGuard, DOT_MARGIN, DOT_WINDOW, dotGuard, LOOK_MS, strayed } from '../shared/dotGuard'", "import { DOT_MARGIN, DOT_WINDOW, strayed } from '../shared/dotGuard'")
        t = replace(t, "    // Belt-and-braces: exclude the subtle 5px dot indicator from DXGI screen capture.\n    try { w.setContentProtection(true) } catch { /* best-effort */ }", "    showInCaptures(w)")
        t = replace(t, "    // Like the dot: never in the recording.\n    leaveOutOfRecordings(made)", "    showInCaptures(made)")
        t = replace(t, "    // The dot stays out of recordings; the open menu has to show up in the user's screenshots.\n    this.hudWin.setContentProtection(!expanded)", "    // Keep the dot, constellation, and menu visible in desktop sharing.\n    this.hudWin.setContentProtection(false)")
        begin = t.index("  private hudGuard: NodeJS.Timeout | undefined")
        end = t.index("  private raiseHud(): void {", begin)
        t = t[:begin] + '''  private hudGuard: NodeJS.Timeout | undefined
  private swarmRaisedAt = 0
  private hudMadeAt = 0
  /** Repair a lost renderer and follow display changes without stealing the top
   * position back from ShareX, Snipping Tool, or another foreground overlay. */
  private guardHud(): void {
    clearTimeout(this.hudGuard)
    const cfg = this.config
    if (!cfg) return
    try {
      const w = this.hudWin
      if (!w || w.isDestroyed()) {
        if (Date.now() - this.hudMadeAt > 2000) { this.ensureHudWindow(cfg); return }
      } else {
        const spot = this.hudSpot(cfg)
        if (strayed(w.getBounds(), spot)) w.setPosition(spot.x, spot.y)
        this.syncSwarm()
      }
    } catch (e) {
      console.warn('[stagefright] looking after the dot:', e)
    }
    this.hudGuard = setTimeout(() => this.guardHud(), 1000)
  }

''' + t[end:]
        t = replace(t, "    this.hudRaisedAt = Date.now()\n", "")
        t = replace(t, " // Windows drops this now and then", " // Explicit UI actions may raise it; periodic guards never do.")
        # Dialogs use ordinary topmost order too. A newly opened screenshot tool wins.
        return t.replace("setAlwaysOnTop(true, 'screen-saver')", "setAlwaysOnTop(true, 'floating')")

    put(vidbox / "electron/stagefright.ts", "vidbox/electron/stagefright.ts", stagefright)

    def avatar(t: str) -> str:
        begin = t.index("  private syncTopRaiser(): void {")
        end = t.index("  private applyCaptureProtection(", begin)
        t = t[:begin] + t[end:]
        t = re.sub(r"^.*(?:private topRaiser:|this\.syncTopRaiser\(\)|clearInterval\(this\.topRaiser\)|this\.topRaiser = undefined).*$\n?", "", t, flags=re.M)
        t = replace(t, "        w.on('blur', () => {\n          if (this.prefs.alwaysOnTop !== false) this.applyAlwaysOnTop(w, true)\n        })\n", "")
        t = replace(t, "w.setAlwaysOnTop(true, 'screen-saver', 1)", "w.setAlwaysOnTop(true, 'floating')")
        return t

    put(vidbox / "electron/gboxAvatar.ts", "vidbox/electron/gboxAvatar.ts", avatar)

    def desktop(t: str) -> str:
        t = replace(t, '''  /* "screen-saver" is the highest ordinary level; plain alwaysOnTop loses
   * to another always-on-top window, and this must lose to nothing. */
  talkOverlayWin.setAlwaysOnTop(true, "screen-saver");''', '''  /* Float over apps while allowing a newer screenshot/annotation window above us. */
  talkOverlayWin.setAlwaysOnTop(true, "floating");''')
        t = replace(t, '''    /* Re-assert the level: another app going full screen can demote it. */
    win.setAlwaysOnTop(true, "screen-saver");''', '''    /* Status refreshes must not raise the overlay above a user's capture tool. */''')
        return t

    put(pinebox / "main.js", "pinebox/main.js", desktop)
    output.mkdir(parents=True, exist_ok=True)
    (output / "manifest.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")
    return entries


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--vidbox", type=Path, default=Path("C:/_tools/vidBox/source"))
    cli.add_argument("--pinebox", type=Path, default=Path.home() / "AppData/Local/PineBoxDesktop/runner/desktop")
    cli.add_argument("--output", type=Path, default=Path("runtime/capture-visibility"))
    args = cli.parse_args()
    print(json.dumps(stage(args.vidbox, args.pinebox, args.output), indent=2))
