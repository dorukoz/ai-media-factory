import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .models import ChannelConfig, NonEmptyText


class Settings(BaseModel):
    data_dir: Path = Path(".media-factory")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    ffmpeg_binary: NonEmptyText = "ffmpeg"
    ffprobe_binary: NonEmptyText = "ffprobe"
    fluidsynth_binary: NonEmptyText = "fluidsynth"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            data_dir=Path(os.environ.get("AMF_DATA_DIR") or ".media-factory").expanduser(),
            log_level=os.environ.get("AMF_LOG_LEVEL", "INFO").strip().upper(),
            ffmpeg_binary=os.environ.get("AMF_FFMPEG_BINARY", "ffmpeg"),
            ffprobe_binary=os.environ.get("AMF_FFPROBE_BINARY", "ffprobe"),
            fluidsynth_binary=os.environ.get("AMF_FLUIDSYNTH_BINARY", "fluidsynth"),
        )

    @property
    def database_path(self) -> Path:
        return self.data_dir.resolve() / "projects.sqlite3"

    @property
    def artifacts_root(self) -> Path:
        return self.data_dir.resolve() / "artifacts"


def load_channel(path: Path) -> ChannelConfig:
    return ChannelConfig.model_validate_json(path.read_text(encoding="utf-8"))

