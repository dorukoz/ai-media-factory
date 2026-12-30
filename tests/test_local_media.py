import math
import os
import shutil
import struct
import wave
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image, UnidentifiedImageError

from ai_media_factory.assets import AssetInput
from ai_media_factory.media_qa import verify_media
from ai_media_factory.media_tools import MediaTools, run_tool
from ai_media_factory.models import ContentProject
from ai_media_factory.music import SOUNDFONT_NAME, ImportMusicProvider, LocalMIDIMusicProvider
from ai_media_factory.rendering import render_production_video
from ai_media_factory.visuals import prepare_visual


@pytest.fixture
def media_tools():
    ffmpeg = shutil.which(os.environ.get("AMF_FFMPEG_BINARY", "ffmpeg"))
    ffprobe = shutil.which(os.environ.get("AMF_FFPROBE_BINARY", "ffprobe"))
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg and FFprobe are required for local media integration tests")
    return MediaTools(ffmpeg, ffprobe)


def write_tone(path, seconds=2, level=9500):
    rate = 16_000
    samples = (int(level * math.sin(2 * math.pi * 220 * t / rate)) for t in range(rate * seconds))
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(b"".join(struct.pack("<h", sample) for sample in samples))


def project_at(path, channel):
    return ContentProject(id=uuid4(), channel=channel, topic="Test recording", duration_seconds=2, artifact_dir=path)


def fixture_asset(path):
    return AssetInput(path=path, license="Test fixture created locally", source="pytest fixture", credit="Test suite")


@pytest.mark.parametrize("suffix", ["wav", "mp3"])
def test_music_import_validates_and_masters(media_tools, channel, tmp_path, suffix):
    fixture = tmp_path / "fixture.wav"
    write_tone(fixture)
    source = fixture
    if suffix == "mp3":
        source = tmp_path / "fixture.mp3"
        run_tool(media_tools.ffmpeg, "-v", "error", "-i", fixture, "-c:a", "libmp3lame", source)
    provider = ImportMusicProvider(fixture_asset(source))
    result = provider.create(project_at(tmp_path, channel), tmp_path, media_tools)
    record, = result.provenance
    assert record.file == source.name
    assert record.credit == "Test suite"
    assert record.license == "Test fixture created locally"
    assert len(record.sha256) == 64
    assert not (tmp_path / "composition.mid").exists()

    with wave.open(str(result.audio), "rb") as output:
        assert output.getnchannels() == 2
        assert output.getframerate() == 44_100
        assert output.getnframes() == 88_200
        first = output.readframes(100)
        output.setpos(44_100)
        middle = output.readframes(100)
        output.setpos(88_100)
        last = output.readframes(100)
    peaks = [max(abs(sample) for sample in struct.unpack("<200h", block)) for block in (first, middle, last)]
    assert peaks[0] < peaks[1] / 10
    assert peaks[2] < peaks[1] / 10


@pytest.mark.parametrize("kind", ["corrupt", "short", "wrong_container"])
def test_invalid_audio_is_rejected(media_tools, channel, tmp_path, kind):
    source = tmp_path / ("bad.mp3" if kind == "wrong_container" else "bad.wav")
    if kind == "corrupt":
        source.write_bytes(b"broken file")
        expected = RuntimeError
    else:
        write_tone(source, seconds=1 if kind == "short" else 2)
        expected = ValueError
    with pytest.raises(expected):
        ImportMusicProvider(fixture_asset(source)).create(project_at(tmp_path, channel), tmp_path, media_tools)
    assert not (tmp_path / "music.wav").exists()
    assert not list(tmp_path.glob(".music-import-*"))


def test_artwork_import_and_invalid_image(tmp_path):
    source = tmp_path / "cafe.png"
    Image.new("RGB", (64, 40), "#694630").save(source)
    record = prepare_visual(tmp_path, fixture_asset(source))
    assert record.role == "source_image"
    assert not record.placeholder
    assert record.source == "pytest fixture"
    with Image.open(tmp_path / "background.jpg") as background, Image.open(tmp_path / "thumbnail.jpg") as thumbnail:
        assert background.size == (1920, 1080)
        assert thumbnail.size == (1280, 720)

    corrupt = tmp_path / "invalid.jpg"
    corrupt.write_bytes(b"broken image")
    with pytest.raises(UnidentifiedImageError):
        prepare_visual(tmp_path, fixture_asset(corrupt))


def test_fluidsynth_renders_a_short_local_score(media_tools, channel, tmp_path):
    synth = shutil.which(os.environ.get("AMF_FLUIDSYNTH_BINARY", "fluidsynth"))
    data_dir = Path(os.environ.get("AMF_DATA_DIR", ".media-factory"))
    font = data_dir / "assets" / SOUNDFONT_NAME
    if not synth or not font.is_file():
        pytest.skip("FluidSynth and the documented SoundFont are required for this integration test")
    audio = LocalMIDIMusicProvider(font, synth).create(project_at(tmp_path, channel), tmp_path, media_tools)
    with wave.open(str(audio.audio), "rb") as wav:
        assert wav.getnframes() == 88_200
        assert any(wav.readframes(88_200))
    assert (tmp_path / "composition.mid").is_file()
    assert audio.provenance[1].role == "instrument_bank"
    assert audio.timings_seconds["fluidsynth_render"] > 0


@pytest.mark.parametrize("level, bad_check", [(9500, None), (0, "excessive_silence"), (32767, "audio_clipping")])
def test_render_and_media_qa(media_tools, tmp_path, level, bad_check):
    music = tmp_path / "music.wav"
    write_tone(music, level=level)
    visual = prepare_visual(tmp_path, None)
    assert visual.placeholder
    video = tmp_path / "test.mp4"
    render_production_video(tmp_path / "background.jpg", music, video, 2, media_tools)
    report = verify_media(video, music, 2, media_tools)
    assert report["checks"]["full_decode"]["passed"]
    assert report["checks"]["resolution"]["observed"] == (1920, 1080)
    assert len(report["video_sha256"]) == 64
    if bad_check:
        assert not report["passed"]
        assert not report["checks"][bad_check]["passed"]
    else:
        assert report["passed"]


def test_corrupt_video_fails_integrity_checks(media_tools, tmp_path):
    music = tmp_path / "music.wav"
    write_tone(music)
    video = tmp_path / "corrupt.mp4"
    video.write_bytes(b"broken MP4")
    report = verify_media(video, music, 2, media_tools)
    assert not report["passed"]
    assert not report["checks"]["full_decode"]["passed"]
    assert not report["checks"]["streams"]["passed"]
    assert report["errors"]


def test_renderer_failure_does_not_publish_partial_video(media_tools, tmp_path):
    output = tmp_path / "final_video.mp4"
    with pytest.raises(RuntimeError):
        render_production_video(tmp_path / "missing.jpg", tmp_path / "missing.wav", output, 2, media_tools)
    assert not output.exists()
    assert not list(tmp_path.glob("*.partial.mp4"))


def test_multi_scene_dynamic_render_loudnorm_and_1440p_qa(media_tools, tmp_path):
    from ai_media_factory.music import master_audio

    raw = tmp_path / "raw.wav"
    music = tmp_path / "music.wav"
    write_tone(raw, seconds=3, level=6000)
    info = master_audio(media_tools, raw, music, 3, normalize_lufs=-14.0, sample_rate=48_000)
    assert info["method"] == "ffmpeg_loudnorm_2pass"
    assert info["target_lufs"] == -14.0
    with wave.open(str(music), "rb") as wav:
        assert wav.getnchannels() == 2
        assert wav.getframerate() == 48_000

    scenes = []
    for idx, color in enumerate(("#25364a", "#1c2838", "#352928"), start=1):
        path = tmp_path / f"scene_0{idx}.jpg"
        Image.new("RGB", (320, 180), color).save(path, format="JPEG")
        scenes.append(path)

    video = tmp_path / "multi_1440p.mp4"
    target_size = (2560, 1440)
    render_production_video(
        scenes,
        music,
        video,
        3,
        media_tools,
        video_size=target_size,
        title_overlay="Rain on the Bosphorus — Bosphorus Sessions",
        warm_grade=True,
    )
    report = verify_media(
        video, music, 3, media_tools, target_size=target_size, target_lufs=-14.0
    )
    assert report["passed"], f"QA failed: {report}"
    assert report["checks"]["resolution"]["observed"] == target_size
    assert report["checks"]["pixel_format"]["passed"]
    assert report["checks"]["faststart"]["passed"]
    assert report["checks"]["audio_channels"]["passed"]
    assert report["checks"]["black_frames"]["passed"]
    assert report["checks"]["integrated_loudness"]["passed"]
    assert report["checks"]["true_peak"]["passed"]
