import base64
import io
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image

from ai_media_factory.models import ContentProject
from ai_media_factory.nano_banana import NanoBananaVisualProvider
from ai_media_factory.visuals import RESOLUTION_PRESETS, THUMBNAIL_SIZE


def _png_bytes(color: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (128, 72), color).save(buf, format="PNG")
    return buf.getvalue()


def test_nano_banana_generates_locked_scenes_thumbnail_and_provenance(channel, tmp_path):
    calls: list[dict] = []
    colors = ["#223344", "#1b263b", "#3d405b", "#5c3d2e"]

    class FakeInteractions:
        def create(self, **kwargs):
            index = len(calls)
            calls.append(kwargs)
            return SimpleNamespace(
                id=f"int-nb-00{index + 1}",
                outputs=[
                    SimpleNamespace(
                        type="image",
                        mime_type="image/png",
                        data=base64.b64encode(_png_bytes(colors[index])).decode("ascii"),
                    )
                ],
            )

    class FakeClient:
        interactions = FakeInteractions()

    project = ContentProject(
        id=uuid4(),
        channel=channel,
        topic="Rainy Ferry from Kadikoy",
        duration_seconds=300,
        artifact_dir=tmp_path,
    )
    target_size = RESOLUTION_PRESETS["1440p"]
    provider = NanoBananaVisualProvider(
        api_key="test-key",
        model="gemini-nano-banana-3",
        video_size=target_size,
        client_factory=lambda _key: FakeClient(),
    )
    result = provider.create(project, tmp_path)

    assert len(calls) == 4
    assert isinstance(calls[0]["input"], str)
    # Scenes 2, 3, and thumbnail all use scene_01 as reference image input.
    for call in calls[1:]:
        assert isinstance(call["input"], list)
        assert call["input"][1]["type"] == "image"
        assert call["input"][1]["mime_type"] == "image/jpeg"
    assert "BOSPHORUS SESSIONS" in calls[3]["input"][0]
    assert "Rainy Ferry from Kadikoy" in calls[3]["input"][0]

    assert [path.name for path in result.scenes] == ["scene_01.jpg", "scene_02.jpg", "scene_03.jpg"]
    assert (tmp_path / "background.jpg").is_file()
    for scene in result.scenes:
        with Image.open(scene) as img:
            assert img.size == target_size
    with Image.open(result.thumbnail) as thumb:
        assert thumb.size == THUMBNAIL_SIZE

    assert not result.placeholder
    assert result.details["synthetic_media_disclosure"] is True
    assert [r.role for r in result.provenance] == ["scene_01", "scene_02", "scene_03", "thumbnail"]
    master_hash = result.provenance[0].sha256
    for record in result.provenance[1:]:
        assert record.reference_file == "scene_01.jpg"
        assert record.reference_sha256 == master_hash
        assert record.provider == "nano_banana"
        assert record.model == "gemini-nano-banana-3"
        assert record.disclosure_note
