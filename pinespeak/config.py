"""Configuration is server-owned; clients cannot supply filesystem roots or provider URLs."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

@dataclass
class Config:
    data_dir: Path
    recordings_dir: Path
    legacy_transcripts_dir: Path
    clients_file: Path
    clip_url: str = "http://127.0.0.1:5000"
    whisper_url: str = "http://127.0.0.1:8178"
    # Writes the notebook's titles. An empty model turns that off.
    ollama_url: str = "http://127.0.0.1:11434"
    title_model: str = "gemma4:e2b"
    # Makes a plan or one document out of several entries. An empty model turns that off.
    plan_model: str = "gemma4:e4b-it-qat"
    # Sorts requests about PineSpeak into the documentation in the user's own words. Empty: nothing is sorted.
    words_model: str = "gemma4:12b-it-qat"
    # A vLLM server whose models can be chosen for the notebook's templates, such as http://10.0.0.2:8000. Empty: none.
    vllm_url: str = ""
    # Decides whether a computer asking for its PineLink key is signed in to Pine Box.
    pinebox_url: str = "http://127.0.0.1:8096"
    public_url: str = "http://10.89.1.246:8179"
    interval: int = 60
    presence_interval: int = 10
    presence_stale_after: int = 30
    scheduler: bool = True
    legacy_scheduler: bool = False
    device_operations: bool = True
    model: str = "large-v3-turbo"
    language: str = "en"
    max_attempts: int = 4
    # Where PineLink's library backup keeps each note beside its recording. The folder buttons open it.
    library_folder: str = r"\\10.89.1.125\QuickSwap\PineSpeak"
    # The notebook's status bar. Home Assistant on Spark holds a connection to each of these speakers.
    voice_devices: dict = field(default_factory=lambda: {"nabu": ["10.89.1.161", 6053], "pinevoice": ["10.89.1.205", 10700]})
    pinecam_url: str = "http://127.0.0.1:8100"
    pinecam_status_dir: str = "/home/ehm_eckx/pinevoice-stack/spark-agent/data"
    # Fonts for the notebook: the first of these folders that is there is used. The first is
    # \\10.89.1.125\QuickSwap\Fonts mounted read-only; the second is Spark's own copy of it.
    font_dirs: tuple = ("/mnt/gbox/quickswap-fonts", "~/samples/Fonts")
    # Remove a recording from the Clip this long after its words were last
    # pasted or copied. The Spark copy always stays. 0 turns this off.
    offload_used_after_hours: float = 24.0

    @classmethod
    def load(cls):
        home = Path.home()
        base = home / "pineSpeak"
        path = Path(os.getenv("PINESPEAK_CONFIG", str(base / "runtime/config.json")))
        values = json.loads(path.read_text()) if path.exists() else {}
        defaults = {
            "data_dir": str(base / "data"),
            "recordings_dir": str(home / "services/reSpeaker_Clip/applications/clip/tests/recordings"),
            "legacy_transcripts_dir": str(home / "services/respeaker/transcripts"),
            "clients_file": str(base / "runtime/clients.json"),
        }
        defaults.update(values)
        for key in ("data_dir", "recordings_dir", "legacy_transcripts_dir", "clients_file"):
            defaults[key] = Path(defaults[key]).expanduser().resolve()
        config = cls(**defaults)
        config.font_dirs = tuple(Path(f).expanduser() for f in config.font_dirs)
        if (config.interval < 10 or config.max_attempts < 1 or config.presence_interval < 5
                or config.presence_stale_after < config.presence_interval * 2):
            raise ValueError("Invalid scheduler interval or retry limit")
        if config.offload_used_after_hours != 0 and config.offload_used_after_hours < 1:
            raise ValueError("offload_used_after_hours must be 0 (off) or at least 1")
        return config
