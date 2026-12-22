import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .assets import AssetInput, AssetProvenance, provenance
from .models import ContentProject

VIDEO_SIZE = (1920, 1080)
RESOLUTION_PRESETS: dict[str, tuple[int, int]] = {
    "1080p": (1920, 1080),
    "1440p": (2560, 1440),
}
THUMBNAIL_SIZE = (1280, 720)


@dataclass(frozen=True)
class VisualResult:
    scenes: list[Path]
    thumbnail: Path
    provenance: list[AssetProvenance]
    placeholder: bool = False
    details: dict = field(default_factory=dict)
    timings_seconds: dict[str, float] = field(default_factory=dict)


class VisualProvider(Protocol):
    def create(self, project: ContentProject, output_dir: Path) -> VisualResult:
        """Create one or more scene frames and a thumbnail with provenance."""


@dataclass(frozen=True)
class LocalVisualProvider:
    asset: AssetInput | None = None
    video_size: tuple[int, int] = VIDEO_SIZE

    def create(self, _project: ContentProject, output_dir: Path) -> VisualResult:
        record = prepare_visual(output_dir, self.asset, video_size=self.video_size)
        return VisualResult(
            scenes=[output_dir / "background.jpg"],
            thumbnail=output_dir / "thumbnail.jpg",
            provenance=[record],
            placeholder=record.placeholder,
            details={"provider": "import" if self.asset else "placeholder", "scene_count": 1},
        )


def prepare_visual(
    output_dir: Path, asset: AssetInput | None, *, video_size: tuple[int, int] = VIDEO_SIZE,
) -> AssetProvenance:
    background = output_dir / "background.jpg"
    if asset is None:
        artwork = placeholder()
    else:
        source = asset.path.expanduser().resolve(strict=True)
        if not source.is_file():
            raise ValueError("Image input must be a regular image file.")
        with Image.open(source, formats=["JPEG", "PNG", "WEBP"]) as original:
            if getattr(original, "is_animated", False):
                raise ValueError("Image input must be a single frame.")
            artwork = ImageOps.exif_transpose(original).convert("RGB")
        record = provenance(
            source,
            "source_image",
            source=asset.source,
            license=asset.license,
            credit=asset.credit,
            provider="import",
        )

    artwork = ImageOps.fit(artwork, video_size, method=Image.Resampling.LANCZOS)
    artwork.save(background, quality=91)
    artwork.resize(THUMBNAIL_SIZE, Image.Resampling.LANCZOS).save(output_dir / "thumbnail.jpg", quality=90)
    if asset is None:
        record = provenance(
            background,
            "background",
            source="Locally drawn café window illustration",
            license="Original project-generated illustration",
            credit="AI Media Factory",
            placeholder=True,
            provider="placeholder",
        )
    return record


def placeholder() -> Image.Image:
    """Draw a labeled café-window illustration from geometric shapes."""
    width, height = 960, 540
    canvas = Image.new("RGB", (width, height), "#241b1a")
    draw = ImageDraw.Draw(canvas)
    for y in range(383):
        draw.line((98, 56 + y, 862, 56 + y), fill=(21 + y // 8, 40 + y // 16, 56 + y // 15))

    rng = random.Random(72)
    for x in range(106, 850, 18):
        top = rng.randint(258, 354)
        draw.rectangle((x, top, x + rng.randint(5, 18), 382), fill="#1d2831")
        if rng.random() < 0.56:
            draw.rectangle((x + 2, top + 10, x + 4, top + 12), fill="#b98c55")
    for x in (227, 743):
        draw.line((x, 228, x, 349), fill="#202832", width=4)
        draw.arc((x - 36, 258, x + 36, 298), 180, 360, fill="#b08753", width=2)
    for offset in range(15):
        draw.line((102 + offset * 10, 304, 853 - offset * 7, 304), fill="#756b57")
        y = 390 + offset * 3
        draw.line((110 + rng.randrange(230), y, 675 + rng.randrange(170), y), fill="#486170")
    for _ in range(210):
        x, y = rng.randrange(104, 850), rng.randrange(62, 416)
        draw.line((x, y, x - 4, y + rng.randrange(4, 17)), fill="#55717c")

    draw.rectangle((92, 50, 867, 443), outline="#120f10", width=13)
    draw.rectangle((84, 42, 875, 451), outline="#694632", width=5)
    draw.line((480, 54, 480, 442), fill="#39251e", width=13)
    draw.line((93, 193, 863, 193), fill="#39251e", width=9)
    draw.rectangle((15, 444, 945, 538), fill="#3d261d")
    draw.line((16, 450, 944, 450), fill="#966444", width=3)
    draw.ellipse((685, 470, 813, 500), fill="#271c18")
    draw.arc((772, 448, 815, 479), 270, 90, fill="#d2ab7b", width=4)
    draw.rounded_rectangle((725, 444, 797, 483), radius=14, fill="#d2ab7b")
    draw.ellipse((725, 439, 797, 454), fill="#704a31", outline="#e5c08b", width=2)
    draw.text((111, 476), "BOSPHORUS SESSIONS", font=ImageFont.load_default(size=22), fill="#f6d8aa")
    draw.text((112, 504), "PLACEHOLDER ARTWORK", font=ImageFont.load_default(size=12), fill="#d9ac80")
    return canvas

