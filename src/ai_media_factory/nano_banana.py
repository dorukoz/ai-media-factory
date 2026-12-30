import base64
import io
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

from PIL import Image, ImageOps

from .assets import AssetProvenance, file_digest, provenance
from .config import DEFAULT_NANO_BANANA_MODEL
from .genai_client import IMAGE_TIMEOUT_MS, call_with_retry, create_genai_client, redact_secrets
from .models import ContentProject
from .visuals import THUMBNAIL_SIZE, VIDEO_SIZE, VisualResult

NANO_BANANA_DISCLOSURE_NOTE = (
    "Contains AI-generated artwork produced with Google Nano Banana. "
    "Disclose synthetic visuals where required by platform policies."
)
NANO_BANANA_LICENSE_NOTE = (
    "Google GenAI API generated image (subject to active API commercial terms; human creative review required)"
)


def default_genai_client(api_key: str) -> Any:
    return create_genai_client(api_key, api_version="v1beta", timeout_ms=IMAGE_TIMEOUT_MS)


def build_master_scene_prompt(project: ContentProject) -> str:
    style = ", ".join(project.channel.visual_style)
    return (
        f"A cinematic 16:9 widescreen illustration of a cozy Istanbul café window overlooking the Bosphorus "
        f"at dusk, capturing the theme '{project.topic}'. "
        f"Visual style cues: {style}. "
        "Warm tungsten café interior on the edges, wooden windowsill with a steaming Turkish tea glass "
        "or porcelain coffee cup, gentle rain streaks on glass, softly glowing ferry and bridge lights "
        "across dark blue water. Rich shadow detail, painterly realism, inviting atmosphere, "
        "zero text, zero logos, zero watermarks."
    )


def build_scene_variation_prompt(project: ContentProject, variation_index: int) -> str:
    moods = {
        2: (
            "shift to deeper late-night ambiance with steadier rain streaks running down the glass, "
            "cooler indigo sky over the Bosphorus, warmer amber reflection pooling on the wooden table, "
            "and softly blurred glowing ferry lights in the distance"
        ),
        3: (
            "shift to quiet blue-hour drizzle just before dawn with misty Bosphorus water, "
            "soft silver-blue horizon haze, delicate rain droplets clinging to the pane, "
            "and gentle golden café lamplight keeping the interior cozy"
        ),
    }
    mood = moods.get(
        variation_index,
        "keep the scene serene while gently shifting the rain intensity and coastal light reflections",
    )
    return (
        f"Using the provided reference image of the Istanbul café window for '{project.topic}', "
        "preserve the exact same camera angle, window frame mullions, coffee cup/tea glass, table placement, "
        f"and Bosphorus skyline composition. Only {mood}. "
        "Maintain painterly realism, crisp shadow detail, 16:9 widescreen framing, no text, no watermarks."
    )


def build_thumbnail_prompt(project: ContentProject) -> str:
    return (
        f"Create a high-impact 16:9 YouTube thumbnail based on the provided Istanbul café window scene "
        f"for '{project.topic}'. Keep the cozy café window, steaming cup, rain, and glowing Bosphorus lights "
        "clearly visible and unobstructed across the center and right side of the frame. "
        "Place clean, crisp, high-contrast editorial typography in the upper-left corner only: "
        f"main title 'BOSPHORUS SESSIONS' in warm cream serif/sans display letters, with a smaller clean "
        f"subtitle '{project.topic}' directly underneath. Subtle dark vignette behind the upper-left text "
        "for mobile readability. Cinematic color contrast, no extra logos or watermarks."
    )


def _decode_bytes(data: bytes | str) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, str):
        return base64.b64decode(data)
    raise ValueError("Unsupported image payload type in Nano Banana response.")


def _extract_image_bytes(response: Any) -> tuple[bytes, str | None]:
    interaction_id = getattr(response, "id", None)
    if not isinstance(interaction_id, str):
        interaction_id = None

    for item in getattr(response, "outputs", None) or ():
        item_type = getattr(item, "type", None)
        data = getattr(item, "data", None)
        mime_type = getattr(item, "mime_type", None) or ""
        if (item_type == "image" or str(mime_type).startswith("image/")) and data is not None:
            return _decode_bytes(data), interaction_id

    for candidate in getattr(response, "candidates", None) or ():
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or ():
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None) is not None:
                mime_type = getattr(inline, "mime_type", None) or ""
                if str(mime_type).startswith("image/"):
                    return _decode_bytes(inline.data), interaction_id

    raise RuntimeError("Nano Banana API response did not contain an image payload.")


def _save_jpeg(raw_bytes: bytes, destination: Path, size: tuple[int, int], *, quality: int = 93) -> None:
    with Image.open(io.BytesIO(raw_bytes)) as original:
        fitted = ImageOps.fit(
            ImageOps.exif_transpose(original).convert("RGB"),
            size,
            method=Image.Resampling.LANCZOS,
        )
        fitted.save(destination, format="JPEG", quality=quality)


def _image_reference_part(image_bytes: bytes) -> dict[str, str]:
    return {
        "type": "image",
        "data": base64.b64encode(image_bytes).decode("ascii"),
        "mime_type": "image/jpeg",
    }


@dataclass(frozen=True)
class NanoBananaVisualProvider:
    api_key: str
    model: str = DEFAULT_NANO_BANANA_MODEL
    video_size: tuple[int, int] = VIDEO_SIZE
    max_attempts: int = 3
    client_factory: Callable[[str], Any] = default_genai_client

    def _generate(self, client: Any, request_input: Any, label: str) -> tuple[Any, int]:
        try:
            return call_with_retry(
                lambda: client.interactions.create(
                    model=self.model,
                    input=request_input,
                    response_format={"type": "image"},
                ),
                max_attempts=self.max_attempts,
            )
        except Exception as exc:
            raise RuntimeError(
                redact_secrets(f"Nano Banana API request failed ({label}): {exc}", (self.api_key,))
            ) from exc

    def create(self, project: ContentProject, output_dir: Path) -> VisualResult:
        if not self.api_key.strip():
            raise ValueError("GEMINI_API_KEY (or GOOGLE_API_KEY) is required for Nano Banana generation.")

        client = self.client_factory(self.api_key.strip())
        timings: dict[str, float] = {}
        records: list[AssetProvenance] = []
        scenes: list[Path] = []
        total_requests = 0
        total_retries = 0

        # 1. Master scene (scene_01.jpg)
        master_prompt = build_master_scene_prompt(project)
        started = perf_counter()
        master_response, retries = self._generate(client, master_prompt, "scene_01")
        timings["nano_banana_scene_01"] = perf_counter() - started
        total_requests += 1
        total_retries += retries
        master_bytes, master_id = _extract_image_bytes(master_response)
        scene_01 = output_dir / "scene_01.jpg"
        _save_jpeg(master_bytes, scene_01, self.video_size, quality=93)
        scenes.append(scene_01)

        # Keep background.jpg synchronized with master scene for backward compatibility.
        shutil.copyfile(scene_01, output_dir / "background.jpg")

        ref_bytes = scene_01.read_bytes()
        ref_sha256 = file_digest(scene_01)
        records.append(
            provenance(
                scene_01,
                "scene_01",
                source=f"Google Nano Banana ({self.model})",
                license=NANO_BANANA_LICENSE_NOTE,
                credit="Google Nano Banana / AI Media Factory",
                provider="nano_banana",
                model=self.model,
                prompt=master_prompt,
                interaction_id=master_id,
                disclosure_note=NANO_BANANA_DISCLOSURE_NOTE,
            )
        )

        # 2. Matching time-of-day variations (scene_02.jpg, scene_03.jpg)
        for index in (2, 3):
            var_prompt = build_scene_variation_prompt(project, index)
            started = perf_counter()
            var_response, retries = self._generate(
                client,
                [var_prompt, _image_reference_part(ref_bytes)],
                f"scene_0{index}",
            )
            timings[f"nano_banana_scene_0{index}"] = perf_counter() - started
            total_requests += 1
            total_retries += retries
            var_bytes, var_id = _extract_image_bytes(var_response)
            scene_path = output_dir / f"scene_0{index}.jpg"
            _save_jpeg(var_bytes, scene_path, self.video_size, quality=93)
            scenes.append(scene_path)
            records.append(
                provenance(
                    scene_path,
                    f"scene_0{index}",
                    source=f"Google Nano Banana variation ({self.model})",
                    license=NANO_BANANA_LICENSE_NOTE,
                    credit="Google Nano Banana / AI Media Factory",
                    provider="nano_banana",
                    model=self.model,
                    prompt=var_prompt,
                    reference_file=scene_01.name,
                    reference_sha256=ref_sha256,
                    interaction_id=var_id,
                    disclosure_note=NANO_BANANA_DISCLOSURE_NOTE,
                )
            )

        # 3. Thumbnail (thumbnail.jpg) with crisp upper-left typography
        thumb_prompt = build_thumbnail_prompt(project)
        started = perf_counter()
        thumb_response, retries = self._generate(
            client,
            [thumb_prompt, _image_reference_part(ref_bytes)],
            "thumbnail",
        )
        timings["nano_banana_thumbnail"] = perf_counter() - started
        total_requests += 1
        total_retries += retries
        thumb_bytes, thumb_id = _extract_image_bytes(thumb_response)
        thumbnail_path = output_dir / "thumbnail.jpg"
        _save_jpeg(thumb_bytes, thumbnail_path, THUMBNAIL_SIZE, quality=92)
        records.append(
            provenance(
                thumbnail_path,
                "thumbnail",
                source=f"Google Nano Banana thumbnail ({self.model})",
                license=NANO_BANANA_LICENSE_NOTE,
                credit="Google Nano Banana / AI Media Factory",
                provider="nano_banana",
                model=self.model,
                prompt=thumb_prompt,
                reference_file=scene_01.name,
                reference_sha256=ref_sha256,
                interaction_id=thumb_id,
                disclosure_note=NANO_BANANA_DISCLOSURE_NOTE,
            )
        )

        return VisualResult(
            scenes=scenes,
            thumbnail=thumbnail_path,
            provenance=records,
            placeholder=False,
            details={
                "provider": "nano_banana",
                "model": self.model,
                "scene_count": len(scenes),
                "video_size": list(self.video_size),
                "synthetic_media_disclosure": True,
                "api_usage": {
                    "provider": "nano_banana",
                    "model": self.model,
                    "requests": total_requests,
                    "retries": total_retries,
                    "images_generated": len(records),
                },
            },
            timings_seconds=timings,
        )
