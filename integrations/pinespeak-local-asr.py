"""Persistent local ASR worker for PineSpeak desktop clients.

Auto-discovers local transcription models installed on the active PC — starting
with Handy's Parakeet V3 int8 ONNX model (%APPDATA%\\com.pais.handy\\models) —
and serves low-latency NDJSON transcription requests over stdin/stdout so the
ONNX sessions stay warm in memory.
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import time
import wave
from pathlib import Path

TDT_DURATIONS = (0, 1, 2, 3, 4)


def handy_dirs() -> list[Path]:
    dirs: list[Path] = []
    if os.name == "nt":
        for env in ("APPDATA", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                dirs.append(Path(base) / "com.pais.handy")
                dirs.append(Path(base) / "Handy")
    else:
        home = Path.home()
        dirs.extend([
            home / ".config" / "com.pais.handy",
            home / ".local" / "share" / "com.pais.handy",
            home / "Library" / "Application Support" / "com.pais.handy",
        ])
    seen = set()
    out = []
    for d in dirs:
        key = str(d).lower()
        if key not in seen and d.exists():
            seen.add(key)
            out.append(d)
    return out


def discover_local_model() -> dict | None:
    """Find the fastest installed local ASR model (preferring Handy Parakeet V3)."""
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except Exception:
        return None

    for root in handy_dirs():
        models_dir = root / "models"
        if not models_dir.is_dir():
            continue
        # Check Handy's active model preference if present
        preferred: list[str] = []
        settings_path = root / "settings_store.json"
        if settings_path.is_file():
            try:
                settings = json.loads(settings_path.read_text(encoding="utf-8")).get("settings", {})
                sel = settings.get("selected_model") or settings.get("model")
                if isinstance(sel, str) and sel:
                    preferred.append(sel)
            except Exception:
                pass
        candidates = sorted(
            [p for p in models_dir.iterdir() if p.is_dir()],
            key=lambda p: (
                0 if any(pref.lower() in p.name.lower() for pref in preferred) else 1,
                0 if "parakeet" in p.name.lower() and "v3" in p.name.lower() else 1,
                0 if "parakeet" in p.name.lower() else 2,
                p.name.lower(),
            ),
        )
        for model_dir in candidates:
            cfg_path = model_dir / "config.json"
            nemo = model_dir / "nemo128.onnx"
            vocab = model_dir / "vocab.txt"
            enc = next((p for p in model_dir.glob("encoder*.onnx") if not p.name.startswith("._")), None)
            dec = next((p for p in model_dir.glob("decoder_joint*.onnx") if not p.name.startswith("._")), None)
            if nemo.is_file() and vocab.is_file() and enc and dec:
                model_type = "nemo-conformer-tdt"
                if cfg_path.is_file():
                    try:
                        model_type = json.loads(cfg_path.read_text(encoding="utf-8")).get("model_type", model_type)
                    except Exception:
                        pass
                return {
                    "provider": "handy",
                    "engine": model_type,
                    "model": f"handy/{model_dir.name}",
                    "dir": str(model_dir),
                    "nemo": str(nemo),
                    "encoder": str(enc),
                    "decoder_joint": str(dec),
                    "vocab": str(vocab),
                }
    return None


def decode_audio_bytes(data: bytes) -> tuple["object", float]:
    """Decode WAV/OGG/Opus/MP3 bytes into 16kHz mono float32 numpy array."""
    import numpy as np

    # Fast path for standard 16-bit PCM WAV
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                if sw == 2 and sr == 16000:
                    raw = wf.readframes(wf.getnframes())
                    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                    if ch > 1:
                        pcm = pcm.reshape(-1, ch).mean(axis=1)
                    return pcm, len(pcm) / 16000.0
        except Exception:
            pass

    # General path via PyAV (decodes OGG/Opus/WebM/MP3/WAV in memory)
    import av

    chunks = []
    resampler = av.AudioResampler(format="fltp", layout="mono", rate=16000)
    with av.open(io.BytesIO(data)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("No audio stream found")
        for frame in container.decode(stream):
            for out_frame in resampler.resample(frame):
                arr = out_frame.to_ndarray()
                if arr.ndim == 2:
                    arr = arr[0]
                chunks.append(arr.astype(np.float32, copy=False))
        for out_frame in resampler.resample(None):
            arr = out_frame.to_ndarray()
            if arr.ndim == 2:
                arr = arr[0]
            chunks.append(arr.astype(np.float32, copy=False))
    if not chunks:
        return np.zeros(0, dtype=np.float32), 0.0
    pcm = np.concatenate(chunks)
    return pcm, len(pcm) / 16000.0


class ParakeetTDT:
    def __init__(self, spec: dict):
        import onnxruntime as ort

        self.spec = spec
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        cores = os.cpu_count() or 4
        opts.intra_op_num_threads = max(1, min(4, cores // 2))
        opts.inter_op_num_threads = 1

        providers = ["CPUExecutionProvider"]
        avail = ort.get_available_providers()
        if "DmlExecutionProvider" in avail:
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]

        self.pre = ort.InferenceSession(spec["nemo"], sess_options=opts, providers=["CPUExecutionProvider"])
        self.enc = ort.InferenceSession(spec["encoder"], sess_options=opts, providers=providers)
        self.dec = ort.InferenceSession(spec["decoder_joint"], sess_options=opts, providers=["CPUExecutionProvider"])

        self.vocab: dict[int, str] = {}
        self.blank_id = 8192
        with open(spec["vocab"], encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if not line:
                    continue
                parts = line.rsplit(" ", 1)
                if len(parts) == 2 and parts[1].isdigit():
                    tok, idx = parts[0], int(parts[1])
                    self.vocab[idx] = tok
                    if tok == "<blk>":
                        self.blank_id = idx
        self.vocab_size = self.blank_id + 1

    def _transcribe_chunk(self, pcm) -> str:
        import numpy as np

        if len(pcm) < 160:
            return ""
        # Normalize quiet pendant audio and add 0.25s leading/trailing silence
        # so NeMo Parakeet TDT emits every initial/final token reliably on short clips.
        peak = float(np.max(np.abs(pcm)))
        if peak < 1e-4:
            return ""
        if peak < 0.65:
            pcm = pcm * (0.7 / peak)
        pad = np.zeros(4000, dtype=np.float32)
        pcm = np.concatenate([pad, pcm.astype(np.float32, copy=False), pad])
        wf = pcm.reshape(1, -1)
        wf_len = np.array([wf.shape[1]], dtype=np.int64)
        feats, feat_lens = self.pre.run(None, {"waveforms": wf, "waveforms_lens": wf_len})
        enc_out, enc_lens = self.enc.run(None, {"audio_signal": feats, "length": feat_lens})
        t_max = int(enc_lens[0])
        if t_max <= 0:
            return ""

        state1 = np.zeros((2, 1, 640), dtype=np.float32)
        state2 = np.zeros((2, 1, 640), dtype=np.float32)
        last_token = self.blank_id
        tokens: list[int] = []
        t = 0
        emitted = 0
        target_len = np.array([1], dtype=np.int32)

        while t < t_max:
            enc_step = enc_out[:, :, t : t + 1]
            targets = np.array([[last_token]], dtype=np.int32)
            out, _, next_s1, next_s2 = self.dec.run(
                None,
                {
                    "encoder_outputs": enc_step,
                    "targets": targets,
                    "target_length": target_len,
                    "input_states_1": state1,
                    "input_states_2": state2,
                },
            )
            logits = out[0, 0, 0]
            tok_id = int(np.argmax(logits[: self.vocab_size]))
            dur_logits = logits[self.vocab_size :]
            dur_idx = int(np.argmax(dur_logits)) if len(dur_logits) > 0 else 0
            step = TDT_DURATIONS[dur_idx] if dur_idx < len(TDT_DURATIONS) else dur_idx

            if tok_id != self.blank_id:
                tokens.append(tok_id)
                state1 = next_s1
                state2 = next_s2
                last_token = tok_id
                emitted += 1
                if step > 0:
                    t += step
                    emitted = 0
                elif emitted >= 10:
                    t += 1
                    emitted = 0
            else:
                t += max(1, step)
                emitted = 0

        pieces = []
        for tid in tokens:
            tok = self.vocab.get(tid, "")
            if not tok or (tok.startswith("<") and tok.endswith(">")):
                continue
            pieces.append(tok)
        text = "".join(pieces).replace("\u2581", " ").strip()
        return text

    def transcribe_bytes(self, data: bytes) -> dict:
        t0 = time.perf_counter()
        pcm, seconds = decode_audio_bytes(data)
        if seconds <= 0.05:
            return {
                "ok": True,
                "text": "",
                "model": self.spec["model"],
                "audio_seconds": round(seconds, 3),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        # Chunk long recordings (> 90s) cleanly to keep memory bounded
        max_samples = 90 * 16000
        if len(pcm) <= max_samples:
            text = self._transcribe_chunk(pcm)
        else:
            parts = []
            for start in range(0, len(pcm), max_samples):
                chunk = self._transcribe_chunk(pcm[start : start + max_samples])
                if chunk:
                    parts.append(chunk)
            text = " ".join(parts).strip()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {
            "ok": True,
            "text": text,
            "model": self.spec["model"],
            "audio_seconds": round(seconds, 3),
            "elapsed_ms": elapsed_ms,
            "ms_per_audio_sec": round(elapsed_ms / max(0.25, seconds), 1),
        }


def main() -> int:
    args = sys.argv[1:]
    if "--probe" in args:
        spec = discover_local_model()
        out = {
            "available": bool(spec),
            "provider": spec["provider"] if spec else None,
            "model": spec["model"] if spec else None,
            "engine": spec["engine"] if spec else None,
        }
        print(json.dumps(out), flush=True)
        return 0

    spec = discover_local_model()
    if not spec:
        print(json.dumps({"ok": False, "error": "no_local_model"}), flush=True)
        return 1

    if "--file" in args:
        idx = args.index("--file")
        path = Path(args[idx + 1])
        t_load = time.perf_counter()
        engine = ParakeetTDT(spec)
        load_ms = round((time.perf_counter() - t_load) * 1000.0, 1)
        res = engine.transcribe_bytes(path.read_bytes())
        res["load_ms"] = load_ms
        print(json.dumps(res, ensure_ascii=False), flush=True)
        return 0

    if "--daemon" in args:
        t_load = time.perf_counter()
        engine = ParakeetTDT(spec)
        # Warm up ONNX buffers and measure true local speed on a 1.0s synthetic
        # speech-like waveform (NOT pure zeros, which some models short-circuit
        # to 0.1ms and falsely outrank Spark GPU!).
        bench_ms_per_sec = 400.0
        try:
            import numpy as np
            t_grid = np.linspace(0.0, 1.0, 16000, dtype=np.float32)
            sample = (0.12 * np.sin(2.0 * np.pi * 220.0 * t_grid) + 0.06 * np.sin(2.0 * np.pi * 660.0 * t_grid)).astype(np.float32)
            engine._transcribe_chunk(sample[:4800])
            tb = time.perf_counter()
            engine._transcribe_chunk(sample)
            bench_ms_per_sec = round((time.perf_counter() - tb) * 1000.0, 1)
        except Exception:
            pass
        load_ms = round((time.perf_counter() - t_load) * 1000.0, 1)
        try:
            exec_providers = list(engine.enc.get_providers())
        except Exception:
            exec_providers = ["CPUExecutionProvider"]
        if exec_providers == ["CPUExecutionProvider"] and bench_ms_per_sec < 120.0:
            bench_ms_per_sec = 400.0
        print(
            json.dumps({
                "ready": True,
                "provider": spec["provider"],
                "model": spec["model"],
                "execution_providers": exec_providers,
                "ms_per_audio_sec": bench_ms_per_sec,
                "load_ms": load_ms,
            }),
            flush=True,
        )
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                op = req.get("op")
                if op == "ping":
                    print(json.dumps({"ok": True, "model": spec["model"]}), flush=True)
                elif op == "transcribe":
                    raw = base64.b64decode(req["audio_b64"])
                    res = engine.transcribe_bytes(raw)
                    print(json.dumps(res, ensure_ascii=False), flush=True)
                else:
                    print(json.dumps({"ok": False, "error": "unknown_op"}), flush=True)
            except Exception as exc:
                print(json.dumps({"ok": False, "error": str(exc)[:200]}), flush=True)
        return 0

    print(json.dumps({"ok": False, "error": "missing_mode"}), flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
