from subprocess import CompletedProcess

import pytest

from ai_media_factory import rendering


def test_renderer_passes_arguments_and_publishes_finished_file(monkeypatch, tmp_path):
    image, audio, destination = (tmp_path / name for name in ("still image.ppm", "audio.wav", "video.mp4"))
    partial = tmp_path / "video.partial.mp4"

    def run(command, **kwargs):
        assert command[0] == "/opt/ffmpeg"
        assert command[command.index("-t") + 1] == "300"
        assert str(image) in command
        assert str(audio) in command
        assert command[-1] == str(partial)
        assert kwargs.get("shell", False) is False
        partial.write_bytes(b"rendered video")
        return CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(rendering.shutil, "which", lambda _name: "/opt/ffmpeg")
    monkeypatch.setattr(rendering.subprocess, "run", run)
    rendering.render_video(image, audio, destination, 300, ffmpeg_binary="ffmpeg")

    assert destination.read_bytes() == b"rendered video"
    assert not partial.exists()


def test_renderer_removes_partial_file_on_failure(monkeypatch, tmp_path):
    partial = tmp_path / "video.partial.mp4"
    destination = tmp_path / "video.mp4"

    def run(command, **_kwargs):
        partial.write_bytes(b"truncated")
        return CompletedProcess(command, 1, "", "invalid input")

    monkeypatch.setattr(rendering.shutil, "which", lambda _name: "/opt/ffmpeg")
    monkeypatch.setattr(rendering.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="invalid input"):
        rendering.render_video(
            tmp_path / "image.ppm", tmp_path / "audio.wav", destination, 5, ffmpeg_binary="ffmpeg"
        )

    assert not destination.exists()
    assert not partial.exists()


def test_renderer_reports_missing_binary(monkeypatch, tmp_path):
    monkeypatch.setattr(rendering.shutil, "which", lambda _name: None)
    with pytest.raises(FileNotFoundError, match="AMF_FFMPEG_BINARY"):
        rendering.render_video(
            tmp_path / "image.ppm", tmp_path / "audio.wav", tmp_path / "video.mp4", 5,
            ffmpeg_binary="ffmpeg",
        )


def test_renderer_keeps_empty_file_out_of_final_path(monkeypatch, tmp_path):
    destination = tmp_path / "video.mp4"
    partial = destination.with_suffix(".partial.mp4")

    def run(command, **_kwargs):
        partial.touch()
        return CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(rendering.shutil, "which", lambda _name: "/opt/ffmpeg")
    monkeypatch.setattr(rendering.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="empty video"):
        rendering.render_video(
            tmp_path / "image.ppm", tmp_path / "audio.wav", destination, 5, ffmpeg_binary="ffmpeg"
        )

    assert not destination.exists()
    assert not partial.exists()

