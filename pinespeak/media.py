"""Canonical audio validation and non-destructive adoption of legacy transcripts."""
from collections import OrderedDict
import hashlib
import io
import json
import re
import subprocess
import threading
import time
import uuid
import wave
from pathlib import Path

_WAV_CACHE_LOCK = threading.Lock()
_WAV_CACHE = OrderedDict()
_WAV_CACHE_MAX = 4


def _pcm_to_wav_bytes(pcm: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def cache_wav(path, digest: str, wav_bytes: bytes) -> None:
    key = (str(Path(path).resolve()), str(digest))
    with _WAV_CACHE_LOCK:
        _WAV_CACHE[key] = wav_bytes
        _WAV_CACHE.move_to_end(key)
        while len(_WAV_CACHE) > _WAV_CACHE_MAX:
            _WAV_CACHE.popitem(last=False)


def get_cached_wav(path, digest: str | None = None) -> bytes | None:
    resolved = str(Path(path).resolve())
    with _WAV_CACHE_LOCK:
        if digest is not None:
            val = _WAV_CACHE.get((resolved, str(digest)))
            if val is not None:
                _WAV_CACHE.move_to_end((resolved, str(digest)))
            return val
        for key in reversed(list(_WAV_CACHE.keys())):
            if key[0] == resolved:
                return _WAV_CACHE[key]
    return None

def contained(root: Path, path: Path) -> Path:
    root, path = root.resolve(), path.resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("Asset is outside the configured repository")
    return path

def digest_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    try:
        with tmp.open("w",encoding="utf-8") as f:
            json.dump(value,f,ensure_ascii=False,indent=2)
            f.flush()
            import os
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

def ogg_opus_packets(path):
    """Read packet boundaries so container validity cannot mask stale audio."""
    pending=bytearray()
    headers=0
    with Path(path).open("rb") as stream:
        while True:
            page=stream.read(27)
            if not page:
                break
            if len(page)!=27 or (page[:4]!=b"OggS" or page[4]!=0):
                raise ValueError("Invalid OGG page")
            lengths=stream.read(page[26])
            if len(lengths)!=page[26]:
                raise ValueError("Truncated OGG segment table")
            for size in lengths:
                block=stream.read(size)
                if len(block)!=size:
                    raise ValueError("Truncated OGG payload")
                pending.extend(block)
                if size<255:
                    packet=bytes(pending);pending.clear()
                    if headers<2:
                        expected=b"OpusHead" if headers==0 else b"OpusTags"
                        if not packet.startswith(expected):
                            raise ValueError("Expected an Opus stream")
                        headers+=1
                    else:
                        yield packet
    if pending or headers!=2:
        raise ValueError("Incomplete OGG stream")

def verify_ogg_chunks(path,chunks):
    raw_hash=hashlib.sha256()
    count=0
    for chunk in chunks:
        with chunk.open("rb") as stream:
            while True:
                prefix=stream.read(2)
                if not prefix:
                    break
                if len(prefix)!=2:
                    raise ValueError("Truncated raw Opus frame header")
                size=int.from_bytes(prefix,"little")
                packet=stream.read(size)
                if not 1<=size<=1275 or len(packet)!=size:
                    raise ValueError("Truncated or invalid raw Opus frame")
                raw_hash.update(prefix);raw_hash.update(packet);count+=1
    ogg_hash=hashlib.sha256()
    ogg_count=0
    for packet in ogg_opus_packets(path):
        if not 1<=len(packet)<=1275:
            raise ValueError("Invalid OGG Opus packet")
        ogg_hash.update(len(packet).to_bytes(2,"little"));ogg_hash.update(packet);ogg_count+=1
    if not count or count!=ogg_count or raw_hash.digest()!=ogg_hash.digest():
        raise ValueError("Playable OGG does not contain exactly the validated raw audio; synchronization is required")

# The Clip's service files recordings under this name when it could not ask the pendant for its own. There is one pendant.
UNNAMED,PENDANT="Unknown_Device","Clip_B1FB"

class Media:
    def __init__(self,config,store):
        self.config,self.store=config,store

    def inspect(self,path):
        path=contained(self.config.recordings_dir,path)
        rel=path.relative_to(self.config.recordings_dir.resolve())
        if len(rel.parts)!=3 or path.suffix!=".ogg" or path.stem!=path.parent.name:
            raise ValueError("Only canonical device/session/session.ogg recordings are accepted")
        before=path.stat()
        if before.st_size<=0:
            raise ValueError("Empty audio asset")
        digest=digest_file(path)
        # Single-pass full decode: validates every Opus packet (-xerror),
        # computes exact sample duration, and caches 16 kHz mono WAV in memory
        # so Whisper avoids spawning ffprobe + two separate ffmpeg processes.
        decoded=subprocess.run(
            ["ffmpeg","-nostdin","-v","error","-xerror","-i",str(path),
             "-ar","16000","-ac","1","-c:a","pcm_s16le","-f","s16le","pipe:1"],
            capture_output=True,timeout=120,check=True)
        pcm=decoded.stdout
        if not pcm or len(pcm)<2:
            raise ValueError("Decoded audio stream is empty")
        duration=round(len(pcm)/32000.0,6)
        after=path.stat()
        if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns) or digest_file(path)!=digest:
            raise ValueError("Audio changed while being validated")
        cache_wav(path,digest,_pcm_to_wav_bytes(pcm))
        metadata={"provenance":"sdk_complete"}
        for name in ("session.json","bookmarks.json"):
            p=contained(self.config.recordings_dir,path.parent/name)
            if p.exists():
                metadata[name]=json.loads(p.read_text())
        return {"id":uuid.uuid5(uuid.NAMESPACE_URL,"pinespeak:"+rel.parts[0]+":"+rel.parts[1]).hex,
                "device_id":PENDANT if rel.parts[0]==UNNAMED else rel.parts[0],"session_id":rel.parts[1],"path":str(path),
                "digest":digest,"size":after.st_size,"duration":duration,"metadata":metadata}

    def legacy(self,path):
        relative=path.relative_to(self.config.recordings_dir.resolve())
        target=contained(self.config.legacy_transcripts_dir,self.config.legacy_transcripts_dir/relative)
        target=target.with_suffix(".ogg.json")
        if not target.exists():
            return None
        value=json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(value,dict) or not isinstance(value.get("text"),str):
            raise ValueError("Legacy transcript has no valid text field")
        return value

    def import_legacy(self):
        result={"imported":0,"unchanged":0,"skipped":[]}
        for path in sorted(self.config.recordings_dir.glob("*/*/*.ogg")):
            try:
                path=contained(self.config.recordings_dir,path)
                transcript=self.legacy(path)
                if transcript is None:
                    result["skipped"].append({"file":path.name,"reason":"No legacy transcript or verified sync"})
                    continue
                info=self.inspect(path)
                info["metadata"]["provenance"]="legacy_transcript_and_validated_audio"
                if self.store.index(info,transcript):
                    result["imported"]+=1
                else:
                    result["unchanged"]+=1
            except Exception as e:
                result["skipped"].append({"file":path.name,"reason":str(e)[:300]})
        return result

    def resume_file(self,sid):
        """Resume from the first missing or incomplete local chunk, never a remote counter."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",sid):
            raise ValueError("Invalid session identifier")
        directories=list(self.config.recordings_dir.glob("*/"+sid))
        if len(directories)>1:
            raise ValueError("Multiple local devices share this session identifier")
        if not directories:
            return "0001.opus"
        directory=contained(self.config.recordings_dir,directories[0])
        session=self.store.session(sid)
        metadata=session["metadata"] if session else {}
        expected_count,expected_size=metadata.get("files"),metadata.get("size")
        if not isinstance(expected_count,int) or not 1<=expected_count<=9999:
            return "0001.opus"
        total=0
        for number in range(1,expected_count+1):
            filename=f"{number:04d}.opus"
            chunk=contained(self.config.recordings_dir,directory/filename)
            if not chunk.is_file():
                return filename
            before=chunk.stat()
            frames=0
            try:
                with chunk.open("rb") as stream:
                    while True:
                        prefix=stream.read(2)
                        if not prefix:break
                        if len(prefix)!=2:raise ValueError("Incomplete frame header")
                        size=int.from_bytes(prefix,"little")
                        if not 1<=size<=1275 or len(stream.read(size))!=size:
                            raise ValueError("Incomplete frame payload")
                        frames+=1
                after=chunk.stat()
                if not frames or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                    return filename
            except (OSError,ValueError):
                return filename
            total+=after.st_size
        # Re-fetch the whole session if apparently complete chunks disagree
        # with the firmware's inventory. A count alone cannot verify the audio.
        if total!=expected_size:
            return "0001.opus"
        extras=[p for p in directory.glob("*.opus") if re.fullmatch(r"[0-9]{4}",p.stem)
                and int(p.stem)>expected_count]
        if extras:
            raise ValueError("Local session has unexpected extra chunks; original files retained")
        return None

    def import_synced(self,sid):
        try:
            paths=list(self.config.recordings_dir.glob("*/"+sid+"/"+sid+".ogg"))
            if len(paths)!=1:
                raise ValueError("Expected exactly one canonical OGG after synchronization")
            path=contained(self.config.recordings_dir,paths[0])
            session=self.store.session(sid)
            metadata=session["metadata"] if session else {}
            expected_count,expected_size=metadata.get("files"),metadata.get("size")
            if not isinstance(expected_count,int) or expected_count<=0 or not isinstance(expected_size,int) or expected_size<=0:
                raise ValueError("Device inventory is required to verify synchronized audio")
            chunks=[contained(self.config.recordings_dir,p) for p in sorted(path.parent.glob("*.opus"))
                    if re.fullmatch(r"[0-9]{4}",p.stem)]
            sizes=[p.stat().st_size for p in chunks]
            # A recording stopped on a segment boundary has an empty last file on
            # the Clip, which is never sent. Every byte being here proves it empty.
            empty_tail=(len(chunks)==expected_count-1
                        and [p.stem for p in chunks]==[f"{n:04d}" for n in range(1,expected_count)])
            if (not (len(chunks)==expected_count or empty_tail)
                    or sum(sizes)!=expected_size or any(n<=0 for n in sizes)):
                raise ValueError(f"Local raw audio does not match device inventory: expected {expected_count} chunks/{expected_size} bytes, found {len(chunks)}/{sum(sizes)}. Legacy text retained; source unverified.")
            verify_ogg_chunks(path,chunks)
            info=self.inspect(path)
        except Exception as exc:
            self.store.verification(sid,str(exc))
            raise
        self.store.index(info)
        self.store.verification(sid)
        return self.store.get(info["id"])

    def audio(self,rid):
        row=self.store.get(rid)
        if row is None or row.get("trashed"):
            raise KeyError(rid)
        if row["metadata"].get("verification_error"):
            raise ValueError("Audio source is unverified; synchronization is required")
        path=contained(self.config.recordings_dir,Path(row["path"]))
        if not path.is_file() or path.stat().st_size!=row["size"]:
            raise ValueError("Audio is unavailable or changed; synchronization is required")
        return path

    def artifact(self,job):
        return self.config.data_dir/"transcripts"/job["recording_id"]/(job["id"]+".json")
