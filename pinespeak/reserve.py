"""Models that step in when Spark's own Ollama does not answer: a vLLM elsewhere in the house, and a small model of our own.

Ollama holds only a few models at a time, and with a busy graphics card it can take minutes until one has its turn. The small
one runs on the processor, outside Ollama, from the model files Ollama has already downloaded. It starts within seconds, when
it is needed, and ends once nothing has asked for a while."""
import asyncio
import json
import os
import socket
import time
from pathlib import Path

import httpx


class Vllm:
    name = "vLLM"

    def __init__(self, url):
        self.url = url.rstrip("/")

    async def ask(self, messages, shape, room):
        async with httpx.AsyncClient(base_url=self.url, timeout=httpx.Timeout(40, connect=3), trust_env=False) as client:
            listed = await client.get("/v1/models")
            listed.raise_for_status()
            return await chat(client, messages, shape, room, listed.json()["data"][0]["id"])

    async def close(self):
        pass


async def chat(client, messages, shape, room, model="small"):
    answer = await client.post("/v1/chat/completions", json={
        "model": model, "messages": messages, "temperature": 0.1, "max_tokens": room, "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": shape}}})
    answer.raise_for_status()
    return answer.json()["choices"][0]["message"]["content"]


class Processor:
    name = "the reserve model on Spark's processor"
    SERVER = Path("/usr/local/lib/ollama/llama-server")
    MODELS = Path("/usr/share/ollama/.ollama/models")
    WANTED = ("qwen3/1.7b", "qwen3.5/2b", "qwen3/0.6b")  # the first that is there; small enough for a processor
    IDLE = 300

    def __init__(self):
        self.process, self.port, self.used, self.watch, self.lock = None, 0, 0.0, None, asyncio.Lock()

    def file(self):
        """Where Ollama keeps the model. Looked up anew each time, as an update gives it another name."""
        for name in self.WANTED:
            try:
                layers = json.loads((self.MODELS / "manifests/registry.ollama.ai/library" / name).read_text())["layers"]
                path = self.MODELS / "blobs" / next(x["digest"] for x in layers if x["mediaType"].endswith(".model")).replace(":", "-")
            except (OSError, ValueError, KeyError, StopIteration):
                continue
            if os.access(path, os.R_OK):
                return path
        raise RuntimeError("There is no small model for the processor")

    def command(self):
        return [str(self.SERVER), "-m", str(self.file()), "--host", "127.0.0.1", "--port", str(self.port), "-c", "4096", "-t", "6", "-ngl", "0", "--jinja"]

    async def _ready(self):
        if self.process and self.process.returncode is None:
            return
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.process = await asyncio.create_subprocess_exec(*self.command(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                                            env={**os.environ, "CUDA_VISIBLE_DEVICES": ""})
        until = time.monotonic() + 45
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            while True:
                if self.process.returncode is not None:
                    raise RuntimeError("The small model did not start")
                try:
                    if (await client.get(f"http://127.0.0.1:{self.port}/health")).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > until:
                    await self._stop()
                    raise RuntimeError("The small model did not start in time")
                await asyncio.sleep(.2)
        self.watch = asyncio.create_task(self._rest())

    async def _rest(self):
        while True:
            await asyncio.sleep(min(10, self.IDLE))
            async with self.lock:  # not while it is answering
                if time.monotonic() - self.used >= self.IDLE:
                    self.watch = None
                    return await self._stop()

    async def _stop(self):
        process, self.process = self.process, None
        if process and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()

    async def ask(self, messages, shape, room):
        async with self.lock:
            self.used = time.monotonic()
            await self._ready()
            try:
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}", timeout=httpx.Timeout(150, connect=3), trust_env=False) as client:
                    return await chat(client, messages, shape, room)
            except httpx.HTTPError:
                await self._stop()  # a new one next time
                raise
            finally:
                self.used = time.monotonic()

    async def close(self):
        if self.watch:
            self.watch.cancel()
            await asyncio.gather(self.watch, return_exceptions=True)
            self.watch = None
        await self._stop()
