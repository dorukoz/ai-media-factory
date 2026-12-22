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

