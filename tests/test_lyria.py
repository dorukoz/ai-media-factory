import base64
import json
import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ai_media_factory.config import Settings
from ai_media_factory.lyria import LyriaMusicProvider, build_lyria_prompt
from ai_media_factory.media_tools import MediaTools
from ai_media_factory.models import ContentProject
from ai_media_factory.music import _parse_loudnorm_stats


def _write_wav_bytes(seconds: int = 3, rate: int = 16_000, level: int = 8000) -> bytes:
    import io

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        frames = b"".join(
            struct.pack("<h", int(level * math.sin(2 * math.pi * 220 * i / rate)))
            for i in range(rate * seconds)
        )
        wav.writeframes(frames)
    return buffer.getvalue()


def _project(tmp_path: Path, channel, duration: int = 5) -> ContentProject:
    return ContentProject(
        id=uuid4(),
        channel=channel,
        topic="Late Night in Karakoy",
        duration_seconds=duration,
        artifact_dir=tmp_path,
    )


def test_settings_supports_gemini_and_google_api_key_fallback(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "google-fallback-key")
    monkeypatch.setenv("AMF_AUDIO_PROVIDER", "lyria")
    monkeypatch.setenv("AMF_VISUAL_PROVIDER", "nano_banana")
    monkeypatch.setenv("AMF_LYRIA_MODEL", "lyria-4")
    monkeypatch.setenv("AMF_NANO_BANANA_MODEL", "gemini-nano-banana-3")

    settings = Settings.from_env()
    assert settings.audio_provider == "lyria"
    assert settings.visual_provider == "nano_banana"
    assert settings.lyria_model == "lyria-4"
    assert settings.nano_banana_model == "gemini-nano-banana-3"
    assert settings.require_gemini_api_key("test") == "google-fallback-key"
    assert "google-fallback-key" not in repr(settings)

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-primary-key")
    assert Settings.from_env().require_gemini_api_key("test") == "gemini-primary-key"


def test_parse_loudnorm_stats():
    stderr = """
    [Parsed_loudnorm_0 @ 0x1]
    {
        "input_i" : "-18.42",
        "input_tp" : "-2.10",
        "input_lra" : "7.50",
        "input_thresh" : "-28.90",
        "target_offset" : "0.12"
    }
    """
    stats = _parse_loudnorm_stats(stderr)
    assert stats is not None
    assert stats["input_i"] == pytest.approx(-18.42)
    assert stats["target_offset"] == pytest.approx(0.12)
    assert _parse_loudnorm_stats("no json here") is None
    assert _parse_loudnorm_stats('{"input_i": "-inf", "input_tp": "-inf"}') is None


def test_build_lyria_prompt_requests_instrumental_cafe_jazz(channel, tmp_path):
    project = _project(tmp_path, channel, duration=300)
    prompt = build_lyria_prompt(project, has_reference_audio=True)
    assert "Bosphorus Sessions" in prompt
    assert "Late Night in Karakoy" in prompt
    assert "no vocals" in prompt.lower()
    assert "reference" in prompt.lower()


def test_lyria_provider_generates_masters_and_logs_provenance(channel, tmp_path, monkeypatch):
    wav_bytes = _write_wav_bytes(seconds=4)
    ref_path = tmp_path / "guitar_riff.wav"
    ref_path.write_bytes(wav_bytes)
    captured: dict = {}

    class FakeInteractions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                id="int-lyria-001",
                outputs=[
                    SimpleNamespace(
                        type="audio",
                        mime_type="audio/wav",
                        data=base64.b64encode(wav_bytes).decode("ascii"),
                    )
                ],
            )

    class FakeClient:
        interactions = FakeInteractions()

    master_calls: list[dict] = []

    def fake_master(_tools, source: Path, output: Path, duration: int, **kwargs):
        master_calls.append({"source": source.name, "duration": duration, **kwargs})
        output.write_bytes(wav_bytes)
        return {
            "method": "ffmpeg_loudnorm_2pass",
            "target_lufs": kwargs["normalize_lufs"],
            "measured_i_lufs": -18.2,
            "sample_rate": kwargs["sample_rate"],
        }

    class FakeTools(MediaTools):
        def probe(self, _path: Path) -> dict:
            return {"format": {"duration": "4.0"}, "streams": [{"codec_type": "audio"}]}

    monkeypatch.setattr("ai_media_factory.lyria.master_audio", fake_master)

    provider = LyriaMusicProvider(
        api_key="test-secret-key",
        model="lyria-4",
        reference_audio=ref_path,
        seed=77,
        client_factory=lambda key: FakeClient() if key == "test-secret-key" else None,
    )
    out_dir = tmp_path / "run"
    out_dir.mkdir()
    result = provider.create(_project(out_dir, channel, duration=4), out_dir, FakeTools("ffmpeg", "ffprobe"))

    assert captured["model"] == "lyria-4"
    assert isinstance(captured["input"], list)
    assert captured["input"][1]["type"] == "audio"
    assert captured["input"][1]["mime_type"] == "audio/wav"
    assert captured["config"] == {"seed": 77}

    assert (out_dir / "lyria_raw.wav").is_file()
    assert result.audio == out_dir / "music.wav"
    assert master_calls[0]["normalize_lufs"] == -14.0
    assert result.details["provider"] == "lyria"
    assert result.details["interaction_id"] == "int-lyria-001"
    assert result.details["synthetic_media_disclosure"] is True
    assert result.details["mastering"]["method"] == "ffmpeg_loudnorm_2pass"

    roles = [record.role for record in result.provenance]
    assert roles == ["generated_audio", "raw_generated_audio", "reference_audio"]
    gen = result.provenance[0]
    assert gen.provider == "lyria"
    assert gen.model == "lyria-4"
    assert gen.seed == 77
    assert gen.reference_file == "guitar_riff.wav"
    assert gen.reference_sha256 is not None and len(gen.reference_sha256) == 64
    assert gen.interaction_id == "int-lyria-001"
    assert "disclosure" in (gen.disclosure_note or "").lower()
    assert "test-secret-key" not in json.dumps(result.details)


def test_lyria_rejects_short_reference_audio(channel, tmp_path):
    short_ref = tmp_path / "tiny.wav"
    short_ref.write_bytes(_write_wav_bytes(seconds=1))

    class FakeTools(MediaTools):
        def probe(self, _path: Path) -> dict:
            return {"format": {"duration": "1.0"}, "streams": [{"codec_type": "audio"}]}

    provider = LyriaMusicProvider(
        api_key="test-key",
        reference_audio=short_ref,
        client_factory=lambda _key: SimpleNamespace(),
    )
    with pytest.raises(ValueError, match="at least 3 seconds"):
        provider.create(_project(tmp_path, channel, duration=5), tmp_path, FakeTools("ffmpeg", "ffprobe"))
