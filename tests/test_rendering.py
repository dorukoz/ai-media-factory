from pathlib import Path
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


def test_dynamic_multi_scene_command_uses_xfade_zoompan_grade_and_1440p(monkeypatch, tmp_path):
    scenes = [tmp_path / f"scene_0{i}.jpg" for i in (1, 2, 3)]
    for scene in scenes:
        scene.write_bytes(b"img")
    music = tmp_path / "music.wav"
    music.write_bytes(b"wav")
    destination = tmp_path / "final_video.mp4"
    captured: list[str] = []

    def fake_run_tool(*command):
        captured.extend(str(part) for part in command)
        Path(command[-1]).write_bytes(b"mp4 data")
        return CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(rendering, "run_tool", fake_run_tool)
    monkeypatch.setattr(rendering, "_ffmpeg_has_filter", lambda _bin, _name: True)

    tools = rendering.MediaTools("/opt/ffmpeg", "/opt/ffprobe")
    rendering.render_production_video(
        scenes,
        music,
        destination,
        300,
        tools,
        video_size=(2560, 1440),
        title_overlay="Rain: Late Night | Bosphorus Sessions",
        warm_grade=True,
    )

    assert destination.read_bytes() == b"mp4 data"
    joined = " ".join(captured)
    assert "zoompan=" in joined
    assert "xfade=transition=fade" in joined
    assert "eq=contrast=" in joined
    assert "drawtext=textfile=" in joined
    assert "2560x1440" in joined
    assert "-crf 18" in joined
    assert "-b:a 256k" in joined
    assert "-profile:v high" in joined


def test_dynamic_command_falls_back_to_png_overlay_without_drawtext(monkeypatch, tmp_path):
    scene = tmp_path / "scene_01.jpg"
    scene.write_bytes(b"img")
    music = tmp_path / "music.wav"
    music.write_bytes(b"wav")
    destination = tmp_path / "final_video.mp4"
    captured: list[str] = []

    def fake_run_tool(*command):
        captured.extend(str(part) for part in command)
        Path(command[-1]).write_bytes(b"mp4 data")
        return CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(rendering, "run_tool", fake_run_tool)
    monkeypatch.setattr(rendering, "_ffmpeg_has_filter", lambda _bin, _name: False)

    tools = rendering.MediaTools("/opt/ffmpeg", "/opt/ffprobe")
    rendering.render_production_video(
        scene,
        music,
        destination,
        10,
        tools,
        video_size=(1920, 1080),
        title_overlay="Midnight Ferry",
        motion=True,
    )

    joined = " ".join(captured)
    assert "title_overlay.png" in joined
    assert "overlay=0:0:format=auto" in joined
    assert "drawtext=" not in joined

