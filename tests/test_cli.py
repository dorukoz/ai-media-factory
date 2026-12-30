import json
from uuid import UUID, uuid4

from ai_media_factory import cli


def test_cli_produce_and_status(monkeypatch, capsys, tmp_path, channel_path):
    def render(_image, _audio, destination, duration_seconds, *, ffmpeg_binary):
        assert duration_seconds == 5
        assert ffmpeg_binary == "local-ffmpeg"
        destination.write_bytes(b"test video")

    monkeypatch.setenv("AMF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AMF_FFMPEG_BINARY", "local-ffmpeg")
    monkeypatch.setenv("AMF_LOG_LEVEL", "INFO")
    monkeypatch.setattr(cli, "render_video", render)

    assert cli.main(["init"]) == 0
    database = json.loads(capsys.readouterr().out)["database"]
    assert database == str(tmp_path / "projects.sqlite3")

    args = ["produce", "--topic", "Rain", "--duration-seconds", "5", "--channel-config", str(channel_path)]
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    project_id = str(UUID(captured.out.strip()))
    logs = [json.loads(line) for line in captured.err.splitlines()]
    assert [log["event"] for log in logs] == ["project_started", "project_completed"]
    assert all(log["project_id"] == project_id for log in logs)

    assert cli.main(["status", project_id]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["status"] == "completed"
    assert status["channel"]["id"] == "bosphorus-sessions"


def test_cli_returns_nonzero_for_unknown_project(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("AMF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AMF_LOG_LEVEL", "INFO")
    project_id = str(uuid4())
    assert cli.main(["status", project_id]) == 1
    error = json.loads(capsys.readouterr().err)
    assert error["event"] == "project_not_found"
    assert error["project_id"] == project_id


def test_cli_produce_video_wires_lyria_nano_banana_and_reference_audio(
    monkeypatch, capsys, tmp_path, channel_path
):
    captured = {}
    ref_audio = tmp_path / "riff.wav"
    ref_audio.write_bytes(b"riff")
    fake_id = uuid4()

    def fake_produce_video(store, settings, channel, topic, duration, music_provider, image, **kwargs):
        captured["music_provider"] = music_provider
        captured["visual_provider"] = kwargs["visual_provider"]
        captured["video_size"] = kwargs["video_size"]
        captured["title_overlay"] = kwargs["title_overlay"]
        captured["warm_grade"] = kwargs["warm_grade"]
        return fake_id

    monkeypatch.setenv("AMF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-key")
    monkeypatch.setattr(cli, "produce_video", fake_produce_video)

    code = cli.main([
        "produce-video",
        "--topic", "Rainy Kadikoy",
        "--duration-seconds", "10",
        "--channel-config", str(channel_path),
        "--audio-provider", "lyria",
        "--visual-provider", "nano_banana",
        "--reference-audio", str(ref_audio),
    ])
    assert code == 0
    assert capsys.readouterr().out.strip() == str(fake_id)
    assert type(captured["music_provider"]).__name__ == "LyriaMusicProvider"
    assert captured["music_provider"].reference_audio == ref_audio
    assert type(captured["visual_provider"]).__name__ == "NanoBananaVisualProvider"
    assert captured["video_size"] == (2560, 1440)
    assert captured["warm_grade"] is True
    assert "Rainy Kadikoy" in captured["title_overlay"]


def test_cli_rejects_reference_audio_with_fluidsynth(monkeypatch, capsys, tmp_path, channel_path):
    monkeypatch.setenv("AMF_DATA_DIR", str(tmp_path))
    ref_audio = tmp_path / "riff.wav"
    ref_audio.write_bytes(b"riff")
    code = cli.main([
        "produce-video",
        "--channel-config", str(channel_path),
        "--audio-provider", "fluidsynth",
        "--reference-audio", str(ref_audio),
    ])
    assert code == 1
    assert "reference-audio" in capsys.readouterr().err


def test_cli_list_and_recover_commands(monkeypatch, capsys, tmp_path, channel_path):
    from ai_media_factory.models import ContentProject
    from ai_media_factory.storage import ProjectStore
    from ai_media_factory.config import load_channel

    monkeypatch.setenv("AMF_DATA_DIR", str(tmp_path))
    store = ProjectStore(tmp_path / "projects.sqlite3")
    store.initialize()
    stuck = ContentProject(
        id=uuid4(),
        channel=load_channel(channel_path),
        topic="Interrupted session",
        duration_seconds=30,
        artifact_dir=tmp_path / "stuck",
    )
    store.create(stuck)
    store.start(stuck.id)

    assert cli.main(["list", "--status", "running"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [row["id"] for row in listed] == [str(stuck.id)]

    assert cli.main(["recover"]) == 0
    recovered = json.loads(capsys.readouterr().out)
    assert recovered == {"recovered": [str(stuck.id)]}
    assert store.get(stuck.id).status.value == "failed"

