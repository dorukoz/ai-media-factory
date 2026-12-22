import math
import struct
import wave
from pathlib import Path

from .models import ContentPlan, ContentProject


def mock_plan(project: ContentProject) -> ContentPlan:
    channel = project.channel
    return ContentPlan(
        title=f"{project.topic} | {channel.name}",
        description=f"Local mock preview for {channel.name} with placeholder audio and artwork.",
        music_brief=f"{project.topic}. Draw on {', '.join(channel.genres)}.",
        visual_brief=f"{project.topic}. Draw on {', '.join(channel.visual_style)}.",
        metadata_language=channel.metadata_language,
        upload_privacy=channel.default_upload_privacy,
    )


def mock_music(_plan: ContentPlan, destination: Path) -> None:
    sample_rate = 16_000
    loop_seconds = 2
    frequencies = (165, 220, 262)
    samples = bytearray()
    for sample in range(sample_rate * loop_seconds):
        time = sample / sample_rate
        envelope = math.sin(math.pi * time / loop_seconds) ** 2
        signal = sum(math.sin(math.tau * frequency * time) for frequency in frequencies)
        samples.extend(struct.pack("<h", int(700 * envelope * signal)))

    with wave.open(str(destination), "wb") as audio:
        audio.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        audio.writeframes(samples)


def mock_image(_plan: ContentPlan, destination: Path) -> None:
    width, height = 640, 360
    with destination.open("wb") as image:
        image.write(f"P6\n{width} {height}\n255\n".encode("ascii"))
        for row in range(height):
            color = bytes((
                28 + 76 * row // height,
                45 + 9 * row // height,
                64 - 28 * row // height,
            ))
            image.write(color * width)

