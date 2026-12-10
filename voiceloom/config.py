"""Settings: every VOICELOOM_* variable from the ARCHITECTURE Configuration table."""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

log = logging.getLogger(__name__)

QWEN3_BF16 = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"
QWEN3_8BIT = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit"
# The pinned revision for each known Qwen3 repo (FR-9). An empty VOICELOOM_QWEN3_REVISION means "use this pin".
KNOWN_QWEN3_REVISIONS: dict[str, str] = {
    QWEN3_BF16: "a6eb4f68e4b056f1215157bb696209bc82a6db48",
    QWEN3_8BIT: "e7dd0585652209fa0d7783659aad4e8a324de11c",
}


def _default_data() -> Path:
    return Path.home() / "Library" / "Application Support" / "Voiceloom"


REPO_ROOT = Path(__file__).resolve().parents[1]


def user_library() -> Path:
    """The user's real data folder (the VOICELOOM_DATA default that start.sh uses)."""
    return _default_data()


def dev_data_dir() -> Path:
    """The repo-local data folder (`./data`, gitignored) that dev and QA tools use instead of the user's library:
    the devserver serves it and scripts/seed.py fills it, so both must take it from here."""
    return REPO_ROOT / "data"


DEV_MARKER = ".voiceloom-dev"  # a data folder holding this file is dev/QA data (devserver, scripts/seed.py)


def is_user_library(path: Path) -> bool:
    """True when `path` is the user's real library: same resolved path, or the same folder on disk reached
    another way (a symlink, a different case on a case-insensitive volume, a bind mount)."""
    mine, library = path.expanduser(), user_library().expanduser()
    if mine.resolve() == library.resolve():
        return True
    try:
        return os.path.samefile(mine, library)
    except OSError:  # either one does not exist yet
        return False


def mark_dev_data(path: Path) -> None:
    """Mark a data folder as dev/QA data, so scripts/seed.py may write into it."""
    path.mkdir(parents=True, exist_ok=True)
    (path / DEV_MARKER).touch()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VOICELOOM_", extra="ignore")

    # API
    host: str = "127.0.0.1"
    port: int = 7860
    allowed_hosts: str = ""
    url: str = "http://127.0.0.1:7860"
    data: Path = Field(default_factory=_default_data)

    # Backends (NFR-6)
    metadata_backend: str = "sqlite"
    blob_backend: str = "local"
    queue_backend: str = "sqlite"

    # Engines
    engines: str = "kokoro,qwen3tts"
    stock_engine: str = "kokoro"
    clone_engine: str = "qwen3tts"
    kokoro_model: str = "mlx-community/Kokoro-82M-bf16"
    kokoro_revision: str = "a71e4d38b236d968966a2002c4c895dbd12b1c3c"
    kokoro_langs: str = "a,b"
    qwen3_model: str = QWEN3_BF16
    qwen3_revision: str = ""  # empty: the pinned revision for a known model, else "main" (resolved_qwen3_revision)
    # Qwen3 sampling, passed to every generate call (FR-10)
    qwen3_temperature: float = 0.6
    qwen3_top_p: float = 0.9
    qwen3_top_k: int = 50
    qwen3_repetition_penalty: float = 1.05
    asr_model: str = "mlx-community/whisper-large-v3-turbo-asr-fp16"
    asr_revision: str = "624c19c9af5603fa73b83bce14d4aeea96156d18"
    asr_engine: str = "whisper"
    # Reference window for cloning (FR-3): target length and the preferred range, in seconds
    clone_ref_s: float = 15
    clone_ref_min_s: float = 12
    clone_ref_max_s: float = 20
    # Pause after each script boundary, in ms (FR-15); `end` is always 0
    pause_sentence_ms: int = 350
    pause_question_ms: int = 450
    pause_ellipsis_ms: int = 800
    pause_paragraph_ms: int = 900
    pause_clause_ms: int = 150
    # Fake engine knobs (tests and QA with VOICELOOM_ENGINES=fake)
    fake_delay_s: float = 0
    fake_fail_on_text: str = ""

    # Worker
    idle_unload_s: float = 300
    worker_poll_ms: int = 250
    heartbeat_s: float = 5
    worker_alive_s: float = 15
    worker_nice: int = 10
    job_max_attempts: int = 2
    events_retention_h: float = 24

    # SSE
    sse_poll_ms: int = 200
    sse_keepalive_s: float = 15

    # Limits
    max_script_chars: int = 20000
    segment_max_chars: int = 300
    max_upload_mb: int = 20
    sample_min_s: float = 10
    sample_max_s: float = 90

    # Audio / export
    target_lufs: float = -20
    mp3_bitrate: str = "192k"
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    min_free_gb: float = 2

    log_level: str = "INFO"
    # Dev only: trust the Vite dev server's origin (localhost:5173) on state-changing requests. The devserver sets it.
    dev_origins: bool = False
    python: str = "3.12"

    @property
    def allowed_host_list(self) -> list[str]:
        extra = [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]
        return ["127.0.0.1", "localhost", *extra]

    @property
    def resolved_qwen3_revision(self) -> str:
        """The explicit revision, else the pin for a known model, else "main" (with a warning)."""
        if self.qwen3_revision.strip():
            return self.qwen3_revision.strip()
        pinned = KNOWN_QWEN3_REVISIONS.get(self.qwen3_model)
        if pinned:
            return pinned
        log.warning("unknown Qwen3 model %s with no VOICELOOM_QWEN3_REVISION set: loading 'main'", self.qwen3_model)
        return "main"

    @property
    def engine_list(self) -> list[str]:
        return [e.strip() for e in self.engines.split(",") if e.strip()]

    @property
    def is_loopback(self) -> bool:
        return self.host in LOOPBACK_HOSTS

    @property
    def db_path(self) -> Path:
        return self.data / "voiceloom.db"

    @property
    def blobs_dir(self) -> Path:
        return self.data / "blobs"


def data_dir(settings: Settings) -> Path:
    """Create the data folder (user-only, 0700) and its subfolders; return it."""
    root = settings.data.expanduser()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    for sub in ("blobs", "run", "logs"):
        (root / sub).mkdir(exist_ok=True, mode=0o700)
    return root


@lru_cache
def get_settings() -> Settings:
    return Settings()
