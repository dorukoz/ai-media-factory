import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, SecretStr

from .models import ChannelConfig, NonEmptyText

AudioProviderName = Literal["fluidsynth", "lyria", "import"]
VisualProviderName = Literal["placeholder", "nano_banana", "import"]

DEFAULT_LYRIA_MODEL = "lyria-4"
DEFAULT_NANO_BANANA_MODEL = "gemini-nano-banana-3"


class Settings(BaseModel):
    data_dir: Path = Path(".media-factory")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    ffmpeg_binary: NonEmptyText = "ffmpeg"
    ffprobe_binary: NonEmptyText = "ffprobe"
    fluidsynth_binary: NonEmptyText = "fluidsynth"
    gemini_api_key: SecretStr | None = None
    audio_provider: AudioProviderName = "fluidsynth"
    visual_provider: VisualProviderName = "placeholder"
    lyria_model: NonEmptyText = DEFAULT_LYRIA_MODEL
    nano_banana_model: NonEmptyText = DEFAULT_NANO_BANANA_MODEL

    @classmethod
    def from_env(cls) -> "Settings":
        raw_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        return cls(
            data_dir=Path(os.environ.get("AMF_DATA_DIR") or ".media-factory").expanduser(),
            log_level=os.environ.get("AMF_LOG_LEVEL", "INFO").strip().upper(),
            ffmpeg_binary=os.environ.get("AMF_FFMPEG_BINARY", "ffmpeg"),
            ffprobe_binary=os.environ.get("AMF_FFPROBE_BINARY", "ffprobe"),
            fluidsynth_binary=os.environ.get("AMF_FLUIDSYNTH_BINARY", "fluidsynth"),
            gemini_api_key=SecretStr(raw_key) if raw_key else None,
            audio_provider=(os.environ.get("AMF_AUDIO_PROVIDER") or "fluidsynth").strip().lower(),
            visual_provider=(os.environ.get("AMF_VISUAL_PROVIDER") or "placeholder").strip().lower(),
            lyria_model=(os.environ.get("AMF_LYRIA_MODEL") or DEFAULT_LYRIA_MODEL).strip(),
            nano_banana_model=(os.environ.get("AMF_NANO_BANANA_MODEL") or DEFAULT_NANO_BANANA_MODEL).strip(),
        )

    def require_gemini_api_key(self, purpose: str) -> str:
        if self.gemini_api_key is None or not self.gemini_api_key.get_secret_value().strip():
            raise ValueError(
                f"GEMINI_API_KEY (or GOOGLE_API_KEY) is required for {purpose}. "
                "Export it in your shell or switch to a local provider."
            )
        return self.gemini_api_key.get_secret_value().strip()

    @property
    def database_path(self) -> Path:
        return self.data_dir.resolve() / "projects.sqlite3"

    @property
    def artifacts_root(self) -> Path:
        return self.data_dir.resolve() / "artifacts"


def load_channel(path: Path) -> ChannelConfig:
    return ChannelConfig.model_validate_json(path.read_text(encoding="utf-8"))

