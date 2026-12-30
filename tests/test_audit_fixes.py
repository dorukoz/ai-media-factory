import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image

from ai_media_factory.genai_client import call_with_retry, is_transient_error, redact_secrets
from ai_media_factory.lyria import MAX_LYRIA_DURATION_SECONDS, LyriaMusicProvider
from ai_media_factory.media_qa import MAX_THUMBNAIL_BYTES, _is_faststart_mp4, verify_thumbnail
from ai_media_factory.media_tools import MediaTools, run_tool
from ai_media_factory.models import ContentProject, ProjectStatus
from ai_media_factory.music import _parse_loudnorm_summary, master_audio
from ai_media_factory.rendering import _escape_filter_path
from ai_media_factory.storage import ProjectStore


def _write_wav(path: Path, seconds: int = 3, rate: int = 16_000, level: int = 8000) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        frames = b"".join(
            struct.pack("<h", int(level * math.sin(2 * math.pi * 220 * i / rate)))
            for i in range(rate * seconds)
        )
        wav.writeframes(frames)


def test_redact_secrets_strips_explicit_and_pattern_keys():
    raw = (
        "Failed calling https://example.com?key=AIzaSyDummySecretValue123456789 "
        "with header Bearer tok_abc123 and custom_secret=my-real-secret"
    )
    cleaned = redact_secrets(raw, ("my-real-secret",))
    assert "AIzaSyDummySecretValue123456789" not in cleaned
    assert "tok_abc123" not in cleaned
    assert "my-real-secret" not in cleaned
    assert "[REDACTED]" in cleaned


def test_call_with_retry_retries_transient_only():
    attempts = 0
    sleeps: list[float] = []

    def flaky():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("HTTP 503 service unavailable")
        return "ok"

    result, retries = call_with_retry(flaky, max_attempts=3, base_delay=0.5, sleep=sleeps.append)
    assert result == "ok"
    assert retries == 2
    assert sleeps == [0.5, 1.0]

    assert not is_transient_error(ValueError("400 invalid argument"))
    non_transient_calls = 0

    def bad_request():
        nonlocal non_transient_calls
        non_transient_calls += 1
        raise ValueError("400 invalid argument")

    with pytest.raises(ValueError, match="400"):
        call_with_retry(bad_request, max_attempts=3, sleep=sleeps.append)
    assert non_transient_calls == 1


def test_lyria_rejects_duration_over_single_shot_limit(channel, tmp_path):
    project = ContentProject(
        id=uuid4(),
        channel=channel,
        topic="Too long",
        duration_seconds=MAX_LYRIA_DURATION_SECONDS + 1,
        artifact_dir=tmp_path,
    )
    provider = LyriaMusicProvider(api_key="test-key", client_factory=lambda _k: SimpleNamespace())
    with pytest.raises(ValueError, match="Single-shot Lyria generation supports at most"):
        provider.create(project, tmp_path, MediaTools("ffmpeg", "ffprobe"))


def test_lyria_rejects_short_generated_audio_instead_of_padding_silence(channel, tmp_path):
    wav_path = tmp_path / "short.wav"
    _write_wav(wav_path, seconds=2)
    wav_bytes = wav_path.read_bytes()

    class FakeInteractions:
        def create(self, **_kwargs):
            return SimpleNamespace(
                id="int-short",
                outputs=[SimpleNamespace(type="audio", mime_type="audio/wav", data=wav_bytes)],
            )

    class FakeClient:
        interactions = FakeInteractions()

    class FakeTools(MediaTools):
        def probe(self, _path: Path) -> dict:
            return {"format": {"duration": "2.0"}, "streams": [{"codec_type": "audio"}]}

    project = ContentProject(
        id=uuid4(), channel=channel, topic="Short output", duration_seconds=10, artifact_dir=tmp_path
    )
    provider = LyriaMusicProvider(api_key="test-key", client_factory=lambda _k: FakeClient())
    with pytest.raises(RuntimeError, match="Refusing to silently pad trailing silence"):
        provider.create(project, tmp_path, FakeTools("ffmpeg", "ffprobe"))


def test_loudnorm_summary_parser():
    stderr = """
    Input Integrated:    -18.1 LUFS
    Output Integrated:   -14.0 LUFS
    Output True Peak:     -1.5 dBTP
    Normalization Type:   Linear
    """
    summary = _parse_loudnorm_summary(stderr)
    assert summary == {
        "normalization_type": "linear",
        "output_i_lufs": -14.0,
        "output_tp_db": -1.5,
    }


def test_master_audio_trims_before_loudnorm_on_longer_source(tmp_path):
    import shutil

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg required")
    tools = MediaTools(ffmpeg, ffprobe)
    raw = tmp_path / "long_raw.wav"
    output = tmp_path / "master.wav"
    _write_wav(raw, seconds=6, level=5000)
    info = master_audio(tools, raw, output, 3, normalize_lufs=-14.0, sample_rate=48_000)
    assert info["method"] == "ffmpeg_loudnorm_2pass"
    assert info.get("normalization_type") in ("linear", "dynamic")
    assert output.is_file()
    with wave.open(str(output), "rb") as wav:
        assert wav.getnframes() == 3 * 48_000


def test_run_tool_timeout_raises_runtime_error():
    with pytest.raises(RuntimeError, match="timed out"):
        run_tool("python3", "-c", "import time; time.sleep(5)", timeout=0.2)


def test_storage_wal_list_and_recover_stale_projects(channel, tmp_path):
    db_path = tmp_path / "projects.sqlite3"
    store = ProjectStore(db_path)
    store.initialize()

    p1 = ContentProject(
        id=uuid4(), channel=channel, topic="Stuck run", duration_seconds=60, artifact_dir=tmp_path / "1"
    )
    p2 = ContentProject(
        id=uuid4(), channel=channel, topic="Done run", duration_seconds=60, artifact_dir=tmp_path / "2"
    )
    store.create(p1)
    store.start(p1.id)
    store.create(p2)
    store.start(p2.id)
    store.complete(p2.id)

    assert len(store.list_projects(ProjectStatus.RUNNING)) == 1
    assert len(store.list_projects()) == 2
    recovered = store.recover_stale_projects()
    assert recovered == [p1.id]
    assert store.get(p1.id).status == ProjectStatus.FAILED
    assert store.get(p2.id).status == ProjectStatus.COMPLETED


def test_verify_thumbnail_and_faststart_and_escape(tmp_path):
    thumb = tmp_path / "thumbnail.jpg"
    Image.new("RGB", (1280, 720), "#334455").save(thumb, format="JPEG")
    report = verify_thumbnail(thumb)
    assert report["passed"] is True
    assert report["checks"]["thumbnail_size_bytes"]["expected"]["max_bytes"] == MAX_THUMBNAIL_BYTES

    bad_thumb = tmp_path / "bad_thumb.jpg"
    Image.new("RGB", (640, 360), "#334455").save(bad_thumb, format="JPEG")
    assert verify_thumbnail(bad_thumb)["passed"] is False

    # Build minimal MP4 box layout: moov before mdat -> True, mdat before moov -> False
    fast_mp4 = tmp_path / "fast.mp4"
    fast_mp4.write_bytes(b"\x00\x00\x00\x10ftyp" + b"\x00" * 8 + b"\x00\x00\x00\x08moov" + b"\x00\x00\x00\x08mdat")
    slow_mp4 = tmp_path / "slow.mp4"
    slow_mp4.write_bytes(b"\x00\x00\x00\x10ftyp" + b"\x00" * 8 + b"\x00\x00\x00\x08mdat" + b"\x00\x00\x00\x08moov")
    assert _is_faststart_mp4(fast_mp4) is True
    assert _is_faststart_mp4(slow_mp4) is False

    escaped = _escape_filter_path(Path("/tmp/a:b[c];d,e%f"))
    for ch in (":", "[", "]", ";", ",", "%"):
        assert f"\\{ch}" in escaped
