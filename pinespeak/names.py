"""Product names, always written the way the product is: "pine box" and "Pinebox" are PineBox.

Used for everything transcribed, here and in vidBox. A spelling taught by hand (Correct a word) goes before the ones
here. Paths, addresses and names of files stay as they are.
"""
import re
from functools import lru_cache

from . import archive

# How they are heard, where that is more than their own parts, joined or apart.
HEARD = {
    "PineSpeak": r"pine[ -]?spea(?:k|ch)|pine[ -]?speech|pine[ -]peak", "PineNote": r"pine[ -]?note", "PineShare": r"pine[ -]?share", "PineCam": r"pine[ -]?cam",
    "PinePip": r"pine[ -]?pip", "PineLink": r"pine[ -]?link", "PineNet": r"pine[ -]?net", "PineVoice": r"pine[ -]?voice",
    "DocBox": r"doc?k?[ -]?box", "nSolve": r"n[ -]?solve", "gBox": r"g[ -]?box", "fBox": r"f[ -]?box", "vSnip": r"v[ -]?snip",
    "stageFright": r"stage[ -]?(?:fright|fried)", "vidBox": r"vid[ -]?box|vid[ai]vox",
    "bTok": r"b[ -]?(?:tok|toc|tock|talk)|bee[ -]?to(?:k|ck)|box[ -]?tok", "Tailscale": r"tail[ -]?scale",
    # Apart, these are ordinary words as well.
    "PowerSave": r"power-?save", "PowerLink": r"power-?link", "PowerBackup": r"power-?backup",
}
_letters = lambda word: re.sub(r"[\W_]", "", word).lower()  # noqa: E731


def known():
    """The products with a name of their own making. One that is an ordinary word, such as Monk, is left alone."""
    made = [p["name"] for p in archive.projects() if p["name"] in HEARD or re.search(r"[a-z][A-Z]", p["name"])]
    return list(dict.fromkeys([*made, *HEARD]))


@lru_cache(maxsize=16)
def _finder(names):
    parts = []
    for i, name in enumerate(names):
        heard = HEARD.get(name) or r"[ -]?".join(re.escape(p) for p in re.findall(r"[A-Z]?[^A-Z\W]+|[A-Z]+", name))
        parts.append(f"(?P<n{i}>{heard})")
    return re.compile(r"(?<![\w./\\@#~-])(?:" + "|".join(parts) + r")(?!\w|[/\\@]|-\w|\.\w)", re.I)


def right(text, rules=()):
    """The text with every product's name as it is meant to be."""
    if not isinstance(text, str) or not text:
        return text
    names, taught = tuple(known()), {_letters(r["right"]): r["right"] for r in rules}
    return _finder(names).sub(lambda m: taught.get(_letters(names[int(m.lastgroup[1:])]), names[int(m.lastgroup[1:])]), text)
