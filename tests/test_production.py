import json
from subprocess import CompletedProcess
from uuid import UUID

import pytest

from ai_media_factory import production
from ai_media_factory.config import Settings
from ai_media_factory.models import ProjectStatus, ReviewStatus
from ai_media_factory.music import LocalMIDIMusicProvider, MusicResult
from ai_media_factory.pipeline import ProductionError


class ExampleMusic:
    def create(self, _project, directory, _tools):
        audio = directory / "music.wav"
        audio.write_bytes(b"test soundtrack")
        return MusicResult(audio, [], {"provider": "test"})


@pytest.fixture
def simulated_tools(monkeypatch):
    monkeypatch.setattr(production, "executable", lambda command, _variable: command)
    monkeypatch.setattr(production, "run_tool", lambda *args: CompletedProcess(args, 0, "test version", ""))


def test_retry_preserves_failed_run_and_opens_manual_review(store, channel, tmp_path, monkeypatch, simulated_tools):
    settings = Settings(data_dir=tmp_path)

    def fail(_image, _audio, destination, _duration, _tools):
        destination.write_bytes(b"unfinished video")
        raise RuntimeError("forced render error")

    monkeypatch.setattr(production, "render_production_video", fail)
    with pytest.raises(ProductionError, match="forced render error"):
        production.produce_video(store, settings, channel, "Rain", 2, ExampleMusic())

    (failed_dir,) = settings.artifacts_root.iterdir()
    failed_id = UUID(failed_dir.name)
    failed_report = (failed_dir / "production_report.json").read_bytes()
    assert json.loads(failed_report)["errors"] == [{"stage": "video_render", "message": "forced render error"}]
    assert (failed_dir / "music.wav").exists()
    assert not (failed_dir / "final_video.mp4").exists()
    assert not (failed_dir / ".candidate.mp4").exists()
    assert store.get(failed_id).status == ProjectStatus.FAILED
    assert store.get_review(failed_id) is None

    def render(_image, _audio, destination, _duration, _tools):
        destination.write_bytes(b"test video")

    monkeypatch.setattr(production, "render_production_video", render)
    monkeypatch.setattr(production, "verify_media", lambda *_: {"passed": True, "checks": {}})
    next_id = production.produce_video(store, settings, channel, "Rain", 2, ExampleMusic())
    assert next_id != failed_id
    assert (failed_dir / "production_report.json").read_bytes() == failed_report
    assert store.get(failed_id).status == ProjectStatus.FAILED
    completed = store.get(next_id)
    assert completed.status == ProjectStatus.COMPLETED
    assert (completed.artifact_dir / "final_video.mp4").read_bytes() == b"test video"
    assert store.get_review(next_id)["status"] == "pending"
    store.record_review(next_id, ReviewStatus.APPROVED, "Creative review passed")
    assert store.get_review(next_id)["status"] == "approved"
    assert store.get_review(next_id)["reviewed_at"] is not None
    assert store.get_review(next_id)["note"] == "Creative review passed"
    with pytest.raises(ValueError, match="no production review record"):
        store.record_review(failed_id, ReviewStatus.APPROVED, None)


def test_missing_ffprobe_records_failed_run(store, channel, tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path, ffprobe_binary=str(tmp_path / "missing-ffprobe"))
    # Let the first lookup succeed so the test is independent of installed FFmpeg binaries.
    locate = production.executable
    monkeypatch.setattr(
        production, "executable",
        lambda command, variable: "test-ffmpeg" if variable == "AMF_FFMPEG_BINARY" else locate(command, variable),
    )
    with pytest.raises(ProductionError, match="AMF_FFPROBE_BINARY"):
        production.produce_video(store, settings, channel, "Rain", 2, ExampleMusic())
    (failed_dir,) = settings.artifacts_root.iterdir()
    report = json.loads((failed_dir / "production_report.json").read_text())
    assert report["errors"][0]["stage"] == "preflight"
    assert report["costs_usd"] == {"api": 0, "hosting": 0}
    assert store.get(UUID(failed_dir.name)).status == ProjectStatus.FAILED


def test_missing_instrument_bank_is_reported(store, channel, tmp_path, monkeypatch, simulated_tools):
    monkeypatch.setattr("ai_media_factory.music.executable", lambda command, _variable: command)
    settings = Settings(data_dir=tmp_path)
    provider = LocalMIDIMusicProvider(tmp_path / "missing.sf3")
    with pytest.raises(ProductionError, match="SoundFont missing"):
        production.produce_video(store, settings, channel, "Rain", 2, provider)
    (failed_dir,) = settings.artifacts_root.iterdir()
    report = json.loads((failed_dir / "production_report.json").read_text())
    assert report["errors"][0]["stage"] == "music"


def test_failed_qa_blocks_final_file_and_manual_review(store, channel, tmp_path, monkeypatch, simulated_tools):
    settings = Settings(data_dir=tmp_path)

    def render(_image, _audio, destination, _duration, _tools):
        destination.write_bytes(b"test candidate")

    report = {"passed": False, "checks": {"audio_duration": {"passed": False}}}
    monkeypatch.setattr(production, "render_production_video", render)
    monkeypatch.setattr(production, "verify_media", lambda *_: report)
    with pytest.raises(ProductionError, match="audio_duration"):
        production.produce_video(store, settings, channel, "Rain", 2, ExampleMusic())
    (failed_dir,) = settings.artifacts_root.iterdir()
    assert json.loads((failed_dir / "qa_report.json").read_text()) == report
    assert not (failed_dir / "final_video.mp4").exists()
    assert store.get_review(UUID(failed_dir.name)) is None
