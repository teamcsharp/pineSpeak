"""Provider boundaries. Only the existing Clip Control process talks to Bluetooth."""
import asyncio
import json
import re
import tempfile
from pathlib import Path
import httpx
from . import phantom, sense

def session_id(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",value):
        raise ValueError("Invalid session identifier")
    return value

class TransferIncomplete(RuntimeError):
    """An interrupted transfer with durable progress can continue without exhausting retries."""
    def __init__(self,message,progress=False):
        super().__init__(message)
        self.progress=progress

class Clip:
    def __init__(self,url,resume_file=None):
        self.resume_file=resume_file
        self.client=httpx.AsyncClient(base_url=url,timeout=390,trust_env=False)
        self.lock=asyncio.Lock()

    async def request(self,method,path,body=None):
        async with self.lock:
            response=await self.client.request(method,path,json=body)
            data=response.json()
            if response.is_error:
                raise RuntimeError(str(data.get("error",data.get("detail","Clip control request failed")))[:300])
            if not data.get("ok"):
                raise RuntimeError(data.get("error","Clip operation failed"))
            return data

    async def status(self):
        return (await self.request("GET","/api/status"))["data"]

    async def recent_sessions(self,per_page=12):
        response=await self.request("GET",f"/api/sessions?page=1&per_page={int(per_page)}")
        data=response.get("data",{})
        batch=data if isinstance(data,list) else data.get("sessions",[])
        if not isinstance(batch,list):
            raise RuntimeError("Invalid session list")
        return batch

    async def session_info(self,sid):
        session_id(sid)
        batch=await self.recent_sessions(per_page=12)
        for item in batch:
            if isinstance(item,dict) and str(item.get("id"))==sid:
                return item
        return None

    async def sessions(self):
        rows,seen=[],set()
        should_yield=getattr(self,"_should_yield",None)
        for page in range(1,10001):
            if page>1 and callable(should_yield) and should_yield():
                return None
            response=await self.request("GET",f"/api/sessions?page={page}&per_page=12")
            data=response.get("data",{})
            batch=data if isinstance(data,list) else data.get("sessions",[])
            if not isinstance(batch,list):
                raise RuntimeError("Invalid session list")
            fresh=[s for s in batch if s["id"] not in seen]
            if batch and not fresh:
                raise RuntimeError("Clip pagination repeated a page; refusing to truncate the library")
            rows.extend(fresh)
            seen.update(s["id"] for s in fresh)
            if isinstance(data,list):
                return rows
            total=data.get("total")
            if total is not None and len(seen)>=int(total):
                return rows
            if not batch:
                if total and len(seen)<int(total):
                    raise RuntimeError("Clip returned an incomplete session inventory")
                return rows
        raise RuntimeError("Session pagination limit exceeded")

    async def glyphy(self,task):
        """Show a task on the Clip's screen. Decoration: never waits in line and never fails."""
        try:
            await self.client.post("/api/glyphy/"+task,timeout=3)
        except Exception:
            pass

    async def sync(self,sid):
        session_id(sid)
        body={"delete_after":False}
        start_file=None
        if self.resume_file is not None:
            start_file=await asyncio.to_thread(self.resume_file,sid)
            if start_file is not None:
                if not re.fullmatch(r"[0-9]{4}\.opus",str(start_file)):
                    raise ValueError("Invalid local resume offset")
                body["start_file"]=start_file
        async def made_progress():
            if self.resume_file is None or start_file is None:return False
            try:
                following=await asyncio.to_thread(self.resume_file,sid)
                return following is None or int(following[:4])>int(start_file[:4])
            except Exception:
                return False
        try:
            response=await self.request("POST","/api/sync/"+sid,body)
        except Exception as exc:
            if await made_progress():
                raise TransferIncomplete(str(exc),progress=True) from exc
            raise
        # The SDK early-return path verifies device synced count and local
        # chunk count but omits complete for already_synced sessions.
        # Accept only its explicit status with a consistent nonempty manifest.
        files=response.get("files",[])
        count=response.get("file_count")
        verified_existing=(
            "complete" not in response and response.get("status")=="already_synced"
            and isinstance(count,int) and count>0 and isinstance(files,list)
            and len(files)==count
            and all(isinstance(f,dict) and re.fullmatch(r"[0-9]{4}\.opus",str(f.get("name","")))
                    and isinstance(f.get("size"),int) and f["size"]>0 for f in files)
            and len({f["name"] for f in files})==count
            and sum(f["size"] for f in files)==response.get("total_size")
        )
        if response.get("complete") is not True and not verified_existing:
            raise TransferIncomplete("Clip transfer incomplete; original retained and retry scheduled",progress=await made_progress())
        return response

    async def delete_session(self,sid):
        # Matches the official SDK's destructive-command session validation.
        if not re.fullmatch(r"[0-9]{14}",sid):
            raise ValueError("Device session identifier must be exactly 14 decimal digits")
        result=await self.request("DELETE","/api/sessions/"+sid)
        if result.get("data",{}).get("deleted") is not True:
            raise RuntimeError("Clip did not confirm session deletion; local copy retained")
        return result

    async def control(self,action):
        if action not in ("start","stop","pause","resume","bookmark"):
            raise ValueError("Unsupported device action")
        return await self.request("POST","/api/record/"+action,{})

def format_dialogue(text):
    """Normalize raw ASR output into clean, properly capitalized prose without abnormal line gaps."""
    if not isinstance(text,str):
        return ""
    text=phantom.words_only(text)
    s=re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]","",text)
    s=s.replace("\r\n","\n").replace("\r","\n")
    paragraphs=re.split(r"\n[ \t]*\n+",s)
    cleaned=[]
    for para in paragraphs:
        p=re.sub(r"[ \t]*\n[ \t]*"," ",para)
        p=re.sub(r"[ \t]+"," ",p).strip()
        if not p:
            continue
        p=re.sub(r"\s+([,?!;:])",r"\1",p)
        p=re.sub(r"\s+(\.(?!\.))",r"\1",p)
        p=re.sub(r"([?!])([A-Za-z])",r"\1 \2",p)
        p=re.sub(r",([A-Za-z])",r", \1",p)
        p=re.sub(r"([a-z])\.([A-Z])",r"\1. \2",p)
        if not re.match(r"^(?:https?://|www\.|/|\\|--)",p,re.IGNORECASE):
            p=re.sub(r"^([^A-Za-z0-9]*)([a-z])",lambda m:m.group(1)+m.group(2).upper(),p)
        p=re.sub(r"([.!?]\s+)([a-z])",lambda m:m.group(1)+m.group(2).upper(),p)
        p=re.sub(r"\bi\b","I",p)
        p=re.sub(r"\bi('(m|ve|ll|d))\b",lambda m:"I"+m.group(1),p)
        if len(p.split())>=4 and re.search(r"[A-Za-z0-9]$",p):
            p+="."
        cleaned.append(p)
    return "\n\n".join(cleaned)

class Whisper:
    def __init__(self,config):
        self.config=config
        self.inference_lock=asyncio.Lock()
        self.prompt_provider=None
        self.client=httpx.AsyncClient(base_url=config.whisper_url,timeout=360,trust_env=False)

    def _whisper_data(self):
        data={"response_format":"json","language":self.config.language}
        if callable(self.prompt_provider):
            try:
                prompt=str(self.prompt_provider() or "").strip()
                if prompt:
                    data["prompt"]=prompt
            except Exception:
                pass
        return data

    async def health(self):
        r=await self.client.get("/health",timeout=5)
        r.raise_for_status()
        return r.json()

    async def transcribe(self,path,on_transcribing):
        async with self.inference_lock:
            return await self._transcribe(path,on_transcribing)

    async def transcribe_pcm(self,pcm):
        """Called only while Live link owns inference_lock; raw PCM stays in memory."""
        import io
        import wave
        buffer=io.BytesIO()
        with wave.open(buffer,"wb") as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(16000)
            wav.writeframes(pcm)
        response=await self.client.post("/inference",
            files={"file":("phrase.wav",buffer.getvalue(),"audio/wav")},
            data=self._whisper_data(),timeout=60)
        response.raise_for_status()
        result=response.json()
        if not isinstance(result,dict) or not isinstance(result.get("text"),str):
            raise ValueError("Whisper returned no text field")
        result["text"]=format_dialogue(await self._really_said(result["text"],buffer.getvalue()))
        return await self._sensible(result,buffer.getvalue())

    async def word_times(self,wav):
        """(word, start, end) for everything heard in a short WAV."""
        response=await self.client.post("/inference",files={"file":("head.wav",wav,"audio/wav")},timeout=60,
            data={"response_format":"verbose_json","language":self.config.language,"max_len":"1","split_on_word":"true","token_timestamps":"true"})
        response.raise_for_status()
        return [(s["text"],float(s["start"]),float(s["end"])) for s in response.json()["segments"]]

    async def _sensible(self,result,wav):
        """Words in a loop, or hardly any for the time, are what Whisper makes of noise. It then listens again in short
        pieces, which know nothing of each other, and only what was clearly heard is kept."""
        try:
            seconds=sense.length(wav)
            if not sense.doubtful(result["text"],seconds):
                return result
            parts,loud=[],0
            for piece in await asyncio.to_thread(sense.pieces,wav):
                response=await self.client.post("/inference",files={"file":("piece.wav",piece,"audio/wav")},timeout=60,
                    data={"response_format":"verbose_json","language":self.config.language,"no_context":"true","no_language_probabilities":"true"})
                response.raise_for_status()
                segments=response.json()["segments"]
                parts.append(sense.heard(segments))
                loud+=not parts[-1] and sense.noisy(segments)
            if parts:
                text,noise=sense.judge(result["text"],parts,seconds,loud)
                result={**result,"text":format_dialogue(text),"noise":noise}
        except Exception:
            pass  # never lose words over this check
        return result

    async def _really_said(self,text,wav):
        """Whisper writes "Thank you." for silence. Such an ending stays only when it is also heard without the silence."""
        text=phantom.words_only(text)
        at=phantom.ending(text)
        if at is None:
            return text
        try:
            part=await asyncio.to_thread(phantom.spoken_part,wav)
            if part is None:
                return text
            response=await self.client.post("/inference",files={"file":("phrase.wav",part,"audio/wav")},data=self._whisper_data(),timeout=60)
            response.raise_for_status()
            again=response.json()["text"]
        except Exception:
            return text  # never lose words over this check
        return text if not again.strip() or phantom.ending(again) is not None else text[:at]

    async def check(self,path,result,seconds):
        """The same second look at words that a computer's own transcriber wrote."""
        if not sense.doubtful(str(result.get("text") or ""),float(seconds or 0)):
            return result
        try:
            return await self._sensible(result,await self._wav(path))
        except Exception:
            return result

    async def _wav(self,path):
        from .media import get_cached_wav, _pcm_to_wav_bytes
        wav_bytes=get_cached_wav(path)
        if wav_bytes is None:
            proc=await asyncio.create_subprocess_exec(
                "ffmpeg","-nostdin","-loglevel","error","-i",str(path),
                "-ar","16000","-ac","1","-c:a","pcm_s16le","-f","s16le","pipe:1",
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            try:
                pcm,err=await asyncio.wait_for(proc.communicate(),120)
            except BaseException:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                raise
            if proc.returncode or not pcm:
                raise RuntimeError("Audio preprocessing failed: "+err.decode(errors="replace")[-400:])
            wav_bytes=_pcm_to_wav_bytes(pcm)
        return wav_bytes

    async def _transcribe(self,path,on_transcribing):
        wav_bytes=await self._wav(path)
        on_transcribing()
        response=await self.client.post("/inference",files={"file":("audio.wav",wav_bytes,"audio/wav")},
            data=self._whisper_data())
        response.raise_for_status()
        result=response.json()
        if not isinstance(result,dict) or not isinstance(result.get("text"),str):
            raise ValueError("Whisper returned no text field")
        result["text"]=format_dialogue(await self._really_said(result["text"],wav_bytes))
        return await self._sensible(result,wav_bytes)
