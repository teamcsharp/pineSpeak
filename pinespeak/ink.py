"""What is drawn on a page, and reading handwriting with the small model on Spark's own Ollama."""
import base64
import binascii
import json
import re
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

LIMIT = 2_500_000  # characters of one page's ink; PineLink passes on up to 4 MB
Colour = Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]
ASK = {"text": "Write out exactly the handwriting in this picture. Reply with only the words in it.",
       "math": "Write out exactly the handwriting in this picture as one line of plain math, with ^ for powers, sqrt() for roots "
               "and / for fractions. Do not solve it. Reply with only that."}


class Stroke(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    k: Literal["pen", "marker", "galaxy", "fountain", "brush", "shape"]
    c: Colour
    w: float = Field(ge=.5, le=80)
    p: list[Annotated[float, Field(ge=-20000, le=200000)]] = Field(min_length=2, max_length=20000)  # x, y, x, y ... from the page's top left

    @field_validator("p")
    @classmethod
    def pairs(cls, p):
        if len(p) % 2:
            raise ValueError("A stroke is made of pairs")
        return p


class Ink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strokes: list[Stroke] = Field(default_factory=list, max_length=8000)
    paper: Literal["", "narrow", "college", "standard", "wide", "small", "medium", "large"] = ""
    shade: Colour | Literal[""] = ""


class Handwriting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    picture: str = Field(min_length=100, max_length=2_000_000)  # a PNG, base64
    want: Literal["text", "math"] = "text"


def pack(ink):
    """Ink as it is kept, or None for a page without any."""
    if not ink or not (ink["strokes"] or ink["paper"] or ink["shade"]):
        return None
    kept = json.dumps(ink, separators=(",", ":"))
    if len(kept) > LIMIT:
        raise ValueError("There is too much ink on this page. Go on drawing on a new page.")
    return kept


def tidy(said):
    """The model's answer without the wrapping models like to add."""
    said = re.sub(r"^```\w*\n?|\n?```$", "", str(said or "").strip()).strip()
    said = re.sub(r"^(?:\$\$?|\\\(|\\\[)|(?:\$\$?|\\\)|\\\])$", "", said).strip()
    return said[:4000]


async def read(url, model, req):
    if not model:
        raise RuntimeError("Reading handwriting is turned off on Spark")
    try:
        if not base64.b64decode(req.picture, validate=True).startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("That is not a PNG picture")
    except binascii.Error:
        raise ValueError("That is not a PNG picture") from None
    try:
        async with httpx.AsyncClient(base_url=url, timeout=httpx.Timeout(60, connect=4), trust_env=False) as client:
            answer = await client.post("/api/chat", json={
                "model": model, "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 400},
                "messages": [{"role": "user", "content": ASK[req.want], "images": [req.picture]}]})
            answer.raise_for_status()
            said = tidy(answer.json()["message"]["content"])
    except (httpx.HTTPError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Spark could not read the handwriting just now") from exc
    if not said:
        raise ValueError("No words were found in that handwriting")
    return said
