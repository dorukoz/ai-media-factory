from uuid import uuid4

import pytest
from pydantic import ValidationError

from ai_media_factory.config import Settings
from ai_media_factory.models import ChannelConfig, ContentProject, ProjectStatus


def test_bosphorus_channel_defaults(channel):
    assert channel.id == "bosphorus-sessions"
    assert channel.metadata_language == "en"
    assert channel.default_duration_seconds == 300
    assert channel.default_upload_privacy == "private"


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": "../bosphorus"},
        {"genres": []},
        {"default_upload_privacy": "public"},
        {"unexpected_field": True},
    ],
)
def test_invalid_channel_config_is_rejected(channel, overrides):
    with pytest.raises(ValidationError):
        ChannelConfig.model_validate(channel.model_dump() | overrides)


@pytest.mark.parametrize("duration", [0, 7201, "300", True])
def test_invalid_project_duration_is_rejected(channel, tmp_path, duration):
    with pytest.raises(ValidationError, match="duration_seconds"):
        ContentProject(
            id=uuid4(), channel=channel, topic="Rain on the Bosphorus",
            duration_seconds=duration, artifact_dir=tmp_path,
        )


def test_long_project_duration_is_valid(channel, tmp_path):
    project = ContentProject(
        id=uuid4(), channel=channel, topic="Rain on the Bosphorus",
        duration_seconds=7200, artifact_dir=tmp_path,
    )
    assert project.status == ProjectStatus.PENDING
    assert project.duration_seconds == 7200


def test_settings_read_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("AMF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AMF_LOG_LEVEL", "debug")
    monkeypatch.setenv("AMF_FFMPEG_BINARY", "/opt/ffmpeg")
    settings = Settings.from_env()
    assert settings.database_path == tmp_path / "projects.sqlite3"
    assert settings.artifacts_root == tmp_path / "artifacts"
    assert settings.log_level == "DEBUG"
    assert settings.ffmpeg_binary == "/opt/ffmpeg"


def test_invalid_log_level_is_rejected(monkeypatch):
    monkeypatch.setenv("AMF_LOG_LEVEL", "verbose")
    with pytest.raises(ValidationError, match="log_level"):
        Settings.from_env()

