"""Deterministic spoken labels. A reference annotates a clip; it never delivers it."""
import re
import unicodedata

MAX_REFERENCE_LENGTH = 160
_PREFIX = re.compile(
    r"\A[ \t]*(?:this[ \t]+is[ \t]+for[ \t]+session|for[ \t]+session|session)"
    r"(?:[ \t]*:[ \t]*|[ \t]+)(?P<label>[^.:\r\n!?;]{1,160})[.:]\s*",
    re.IGNORECASE,
)

def normalize(value):
    """Compare labels exactly after Unicode, case, and whitespace normalization."""
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())

def validate_override(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > MAX_REFERENCE_LENGTH:
        raise ValueError("Session reference must be at most 160 characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Session reference must be a single line")
    return value.strip()

def parse(text):
    """Only a bounded, explicitly delimited opening can be a spoken reference."""
    text = str(text or "")
    match = _PREFIX.match(text[:512])
    if match is None:
        return None
    label = match.group("label").strip()
    if not label or len(label) > MAX_REFERENCE_LENGTH or any(ord(ch) < 32 or ord(ch) == 127 for ch in label):
        return None
    return {"label": label, "body_text": text[match.end():]}

def label_for(text, override=None):
    if override is not None:
        return str(override).strip()
    parsed = parse(text)
    return parsed["label"] if parsed else ""

def describe(text, override=None, destinations=()):
    text = str(text or "")
    parsed = parse(text)
    label = label_for(text, override)
    source = "manual" if override is not None else ("spoken" if parsed else "none")
    result = {"label": label, "source": source, "match_status": "none"}
    if label:
        key = normalize(label)
        # Deduplicate by ID: one target matching both its name and ID is one match.
        matches = {str(item["id"]): item for item in destinations
                   if key in (normalize(item["id"]), normalize(item["name"]))}
        result["match_status"] = "unmatched"
        if len(matches) == 1:
            target = next(iter(matches.values()))
            result.update(match_status="matched", destination_id=target["id"],
                          destination_name=target["name"], kind=target["kind"])
        elif len(matches) > 1:
            result["match_status"] = "ambiguous"
    body = parsed["body_text"] if parsed and override != "" else text
    return result, body
