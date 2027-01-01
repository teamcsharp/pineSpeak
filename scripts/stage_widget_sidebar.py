"""Stage only widget-sidebar controls against the maintained notebook HTML."""
from __future__ import annotations
import difflib
import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TARGET = Path(r"\\10.89.1.246\ehm_eckx\pineSpeak\pinespeak\static\notebook.html")
OUT = REPO / "runtime/widget-sidebar-deploy"


def main():
    original = TARGET.read_bytes()
    remote = original.decode("utf-8")
    local = (REPO / "pinespeak/static/notebook.html").read_text(encoding="utf-8")
    eol = "\r\n" if "\r\n" in remote else "\n"
    if "widgetRailControls" in remote or "widgetsCollapsed" in remote:
        raise ValueError("Remote already contains widget sidebar code; review before patching")
    css_start = "/* Quiet edge controls for the clock, icons and media sidebar. */"
    css = local[local.index(css_start):local.index("</style>", local.index(css_start))]
    js_start = "const widgetsCollapsed="
    js = local[local.index(js_start):local.index("let whenTurn=0;", local.index(js_start))]
    old_reels = "function placeReels(room){if(room)reelRoom=room;const g=reelRoom;"
    new_reels = "function placeReels(room){if(room)reelRoom=room;if(widgetsCollapsed())return;const g=reelRoom;"
    prefix = " for(const s of secs)if(!whenOn(s.dataset.id)||bare)s.querySelector('.when')?.remove();const want=c&&!bare?secs.filter(s=>whenOn(s.dataset.id)).slice(0,40):[],media=c?mediaRoom():new Map();"
    old_branch = prefix + "if(!want.length&&!media.size){placeReels({media});for(const s of secs)s.style.minHeight='';page.style.paddingLeft=page.style.paddingRight=doc.style.marginLeft=doc.style.marginRight='';return;}"
    new_branch = next(line for line in local.splitlines() if line.startswith(prefix))
    if "paintWidgetRail(" not in new_branch or "clearWidgetRoom(" not in new_branch:
        raise ValueError("Local widget layout branch was not found")
    if new_reels not in local:
        raise ValueError("Local collapsed reel guard was not found")
    edits = [
        ("</style>", css + "</style>"),
        ("let whenTurn=0;", js + "let whenTurn=0;"),
        (old_reels, new_reels),
        (old_branch, new_branch),
    ]
    patched = remote
    encoded_edits = []
    for before, after in edits:
        before, after = before.replace("\n", eol), after.replace("\n", eol)
        if patched.count(before) != 1:
            raise ValueError(f"Expected exactly one remote anchor, found {patched.count(before)}: {before[:100]}")
        patched = patched.replace(before, after)
        encoded_edits.append((before, after))
    recovered = patched
    for before, after in reversed(encoded_edits):
        if recovered.count(after) != 1:
            raise ValueError("Reverse patch verification failed")
        recovered = recovered.replace(after, before)
    if recovered.encode("utf-8") != original:
        raise ValueError("Unrelated remote content changed")
    data = patched.encode("utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "notebook.original.html").write_bytes(original)
    (OUT / "notebook.html").write_bytes(data)
    (OUT / "widget-sidebar.patch").write_text("".join(difflib.unified_diff(remote.splitlines(True), patched.splitlines(True), fromfile="remote/notebook.html", tofile="patched/notebook.html")), encoding="utf-8", newline="")
    manifest = {"target":str(TARGET),"staged":str(OUT / "notebook.html"),"backup":str(OUT / "notebook.original.html"),
                "original_sha256":hashlib.sha256(original).hexdigest(),"sha256":hashlib.sha256(data).hexdigest(),
                "edits":4,"scope":"widget sidebar controls only; reverse patch restores original bytes exactly"}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
