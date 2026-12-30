"""Short films for a page: from PineCam, or recorded in the Notebook's window, cut to length as an MP4 under 20 MB."""
import asyncio
import json
import tempfile
import time
from pathlib import Path

import httpx

LARGEST = 20_000_000  # bytes of a finished film, always
INCOMING = 64 * 1024 * 1024
LONGEST = 180  # seconds
SOUND = 128_000  # bits a second


class CameraError(Exception):
    """A message that is safe to show."""


def _reader(head):
    """Which reader ffmpeg may use for this file; nothing else is opened."""
    if head[:4] == b"\x1aE\xdf\xa3":
        return "matroska"
    if head[4:8] == b"ftyp":
        return "mov"
    raise CameraError("That is not a film the Notebook recorded")


async def _run(program, *arguments, limit=170):
    process = await asyncio.create_subprocess_exec(program, *map(str, arguments), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, problem = await asyncio.wait_for(process.communicate(), limit)
    except BaseException as exc:
        if process.returncode is None:
            process.kill()
            await process.wait()
        if isinstance(exc, asyncio.TimeoutError):
            raise CameraError("The film took too long to make. Try a shorter one") from exc
        raise
    if process.returncode:
        raise CameraError("The film could not be read: " + problem.decode(errors="replace").strip()[-160:])
    return out


async def _length(path, reader):
    """Seconds. A browser's own recording does not say how long it is, so its last picture is looked up."""
    seen = json.loads(await _run("ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", reader, "-show_entries", "format=duration:stream=codec_type", "-of", "json", path))
    kinds = {s.get("codec_type") for s in seen.get("streams", [])}
    try:
        return float(seen["format"]["duration"]), kinds
    except (KeyError, ValueError):
        times = (await _run("ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", reader, "-show_entries", "packet=pts_time", "-of", "csv=p=0", path)).decode().split()
        return max((float(t.strip(",")) for t in times if t.strip(",") not in ("", "N/A")), default=0.0), kinds


async def cut(film, sound=b"", start=0.0, end=0.0, volume=1.0, crop=None, drawing=b""):
    """One MP4 out of a recording. `crop` is the part of the picture to keep, as (left, top, width, height) between 0 and 1,
    and `drawing` a PNG laid over that part. `sound` is a separate recording that ended together with the film. end 0: to its end; volume 0: silent."""
    with tempfile.TemporaryDirectory() as folder:
        source, voice, out = Path(folder) / "film", Path(folder) / "sound", Path(folder) / "out.mp4"
        source.write_bytes(film)
        reader = _reader(film[:12])
        length, kinds = await _length(source, reader)
        if "video" not in kinds or not length:
            raise CameraError("There is no picture in that recording")
        end = min(end or length, length)
        seconds = min(end - start, LONGEST)
        if start < 0 or seconds < .1:
            raise CameraError("The end has to come after the start")
        given = ["-protocol_whitelist", "file", "-ss", f"{start:.3f}", "-f", reader, "-i", source]
        heard = "0:a:0" if "audio" in kinds else None
        if sound and volume:
            sounds = _reader(sound[:12])
            voice.write_bytes(sound)
            # Both stopped at the same moment; PineCam's film starts a little before it was asked for.
            ahead = length - (await _length(voice, sounds))[0]
            skip = start - ahead
            given += ["-protocol_whitelist", "file", *(["-ss", f"{skip:.3f}"] if skip >= 0 else ["-itsoffset", f"{-skip:.3f}"]), "-f", sounds, "-i", voice]
            heard = "1:a:0"
        shape = "scale=w='min(1920,iw)':h=-2:flags=lanczos,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
        if crop:
            x, y, w, h = crop
            shape = f"crop=w=max(2\\,trunc(iw*{w:.6f}/2)*2):h=max(2\\,trunc(ih*{h:.6f}/2)*2):x=iw*{x:.6f}:y=ih*{y:.6f}," + shape
        picture = f"[0:v:0]{shape}[out]"
        if drawing:
            if not drawing.startswith(b"\x89PNG\r\n\x1a\n"):
                raise CameraError("The drawing could not be read")
            over = Path(folder) / "drawing"
            over.write_bytes(drawing)
            place = given.count("-i")
            given += ["-protocol_whitelist", "file", "-f", "png_pipe", "-i", over]
            picture = f"[0:v:0]{shape}[film];[{place}:v]loop=-1:1,setpts=N/15/TB[still];[still][film]scale2ref=w=iw:h=ih[over][under];[under][over]overlay=shortest=1,format=yuv420p[out]"
        loud = ["-map", "[loud]", "-c:a", "aac", "-b:a", SOUND, "-ar", 48000, "-ac", 2] if heard and volume else ["-an"]
        if heard and volume:
            picture += f";[{heard}]volume={volume:.2f},aresample=async=1:first_pts=0[loud]"
        most = min(5_000_000, int((LARGEST * .94 * 8 - SOUND * seconds) / seconds))
        for rate in (most, most * .7, most * .45):
            await _run("ffmpeg", "-nostdin", "-loglevel", "error", "-y", *given, "-t", f"{seconds:.3f}", "-filter_complex", picture, "-map", "[out]", *loud,
                       "-fpsmax", 60, "-c:v", "libx264", "-preset", "veryfast", "-crf", 22,
                       "-maxrate", int(rate), "-bufsize", int(rate * 1.5), "-threads", 6, "-movflags", "+faststart", "-map_metadata", -1, out)
            if out.stat().st_size < LARGEST:
                return out.read_bytes()
        raise CameraError("The film would be over 20 MB. Choose a shorter part")


class PineCam:
    def __init__(self, url, folder):
        self.url, self.key = url.rstrip("/"), Path(folder) / "pinecam_feed_key"

    async def get(self, path, timeout=6.0):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=3), trust_env=False) as client:
                answer = await client.get(self.url + path, headers={"Authorization": "Bearer " + self.key.read_text().strip()})
        except (httpx.HTTPError, OSError) as exc:
            raise CameraError("PineCam is not answering") from exc
        if answer.status_code != 200:
            raise CameraError("PineCam has no picture right now")
        return answer

    async def open(self, path):
        """An endless answer, part by part. It ends when the reader goes, or after ten minutes."""
        client = httpx.AsyncClient(timeout=httpx.Timeout(15, connect=3), trust_env=False)
        try:
            answer = await client.send(client.build_request("GET", self.url + path, headers={"Authorization": "Bearer " + self.key.read_text().strip()}), stream=True)
            if answer.status_code != 200:
                raise CameraError("PineCam has no picture right now")
        except (httpx.HTTPError, OSError, CameraError) as exc:
            await client.aclose()
            raise CameraError(str(exc) if isinstance(exc, CameraError) else "PineCam is not answering") from exc

        async def parts():
            until = time.monotonic() + 600
            try:
                async for part in answer.aiter_raw():
                    yield part
                    if time.monotonic() > until:
                        return
            except httpx.HTTPError:
                return
            finally:
                await answer.aclose()
                await client.aclose()
        return parts()

    async def live(self):
        try:
            return bool((await self.get("/state", 3)).json().get("live"))
        except (CameraError, ValueError):
            return False
