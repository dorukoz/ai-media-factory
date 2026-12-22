import json
import wave
from uuid import UUID

import pytest

from ai_media_factory.models import ChannelConfig, ProjectStatus
from ai_media_factory.pipeline import ProductionError, produce_project


def test_pipeline_builds_and_records_mock_artifacts(store, channel, tmp_path):
    def render(image, audio, destination, duration_seconds):
        assert image.read_bytes().startswith(b"P6\n640 360\n255\n")
        with wave.open(str(audio), "rb") as wav:
            assert wav.getnframes() == 2 * wav.getframerate()
            assert wav.getnchannels() == 1
        assert duration_seconds == 300
        destination.write_bytes(b"test video")

    project_id = produce_project(store, tmp_path, channel, "Rain on the Bosphorus", None, renderer=render)
    project = store.get(project_id)
    assert project.status == ProjectStatus.COMPLETED
    assert project.channel == channel
    assert project.duration_seconds == 300
    assert project.artifact_dir == tmp_path / str(project_id)
    assert (project.artifact_dir / "video.mp4").read_bytes() == b"test video"
    plan = json.loads((project.artifact_dir / "plan.json").read_text(encoding="utf-8"))
    assert plan["metadata_language"] == "en"
    assert plan["upload_privacy"] == "private"
    assert "Bosphorus Sessions" in plan["title"]
    assert "Istanbul" in plan["visual_brief"]


def test_multiple_channels_and_runs_use_distinct_artifact_directories(store, channel, tmp_path):
    def render(_image, _audio, destination, duration_seconds):
        assert duration_seconds == 5
        destination.write_bytes(b"test video")

    another_channel = ChannelConfig.model_validate(channel.model_dump() | {"id": "another-channel"})
    first = produce_project(store, tmp_path, channel, "Rain", 5, renderer=render)
    second = produce_project(store, tmp_path, another_channel, "Rain", 5, renderer=render)

    assert first != second
    assert store.get(first).artifact_dir != store.get(second).artifact_dir
    assert store.get(first).channel.id == channel.id
    assert store.get(second).channel.id == another_channel.id


@pytest.mark.parametrize(
    ("render_error", "raised_type", "stored_error"),
    [
        (OSError("render failed"), ProductionError, "render failed"),
        (KeyboardInterrupt(), KeyboardInterrupt, "KeyboardInterrupt"),
    ],
)
def test_render_failure_is_recorded(store, channel, tmp_path, render_error, raised_type, stored_error):
    def render(_image, _audio, _destination, _duration_seconds):
        raise render_error

    artifacts = tmp_path / "artifacts"
    with pytest.raises(raised_type):
        produce_project(store, artifacts, channel, "Rain", 5, renderer=render)

    (failed_run,) = artifacts.iterdir()
    project = store.get(UUID(failed_run.name))
    assert project.status == ProjectStatus.FAILED
    assert project.error == stored_error
    assert (failed_run / "plan.json").exists()
    assert not (failed_run / "video.mp4").exists()

