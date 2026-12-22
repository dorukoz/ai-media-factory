import os
import shutil
import subprocess
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont

from .media_tools import MediaTools, run_tool
from .visuals import VIDEO_SIZE

FRAME_RATE = 24
WARM_GRADE_FILTER = "eq=contrast=1.04:brightness=0.01:saturation=1.08:gamma=1.02"


@lru_cache(maxsize=8)
def _ffmpeg_has_filter(ffmpeg_binary: str, filter_name: str) -> bool:
    try:
        result = subprocess.run(
            [ffmpeg_binary, "-hide_banner", "-filters"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
    except OSError:
        return False
    if result.returncode != 0:
        return False
    needle = f" {filter_name} "
    return any(needle in line for line in result.stdout.splitlines())


def _escape_filter_path(path: Path) -> str:
    value = str(path.resolve())
    return value.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _render_title_overlay_png(text: str, destination: Path, video_size: tuple[int, int]) -> None:
    width, height = video_size
    overlay = Image.new("RGBA", video_size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_size = max(24, round(height * 0.032))
    font = ImageFont.load_default(size=font_size)
    margin_x = round(width * 0.035)
    margin_y = round(height * 0.055)
    bbox = draw.textbbox((0, 0), text, font=font)
    text_height = bbox[3] - bbox[1]
    x = margin_x
    y = height - margin_y - text_height
    draw.text((x + 2, y + 2), text, font=font, fill=(0, 0, 0, 165))
    draw.text((x, y), text, font=font, fill=(246, 216, 170, 232))
    overlay.save(destination, format="PNG")


def _ken_burns_filter(index: int, frames: int, video_size: tuple[int, int]) -> str:
    width, height = video_size
    oversample_w = round(width * 1.15) // 2 * 2
    oversample_h = round(height * 1.15) // 2 * 2
    step = 0.08 / max(frames, 1)
    pattern = index % 3
    if pattern == 0:
        # Gentle slow push-in toward center.
        zoom = f"min(1.0+{step:.8f}*on,1.08)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif pattern == 1:
        # Subtle slow pan right at slight zoom.
        zoom = "1.06"
        x = f"(iw-iw/zoom)*(on/{max(frames, 1)})"
        y = "ih/2-(ih/zoom/2)"
    else:
        # Gentle slow pull-out revealing the full window.
        zoom = f"max(1.08-{step:.8f}*on,1.0)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    return (
        f"scale={oversample_w}:{oversample_h}:force_original_aspect_ratio=increase,"
        f"crop={oversample_w}:{oversample_h},"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps={FRAME_RATE},"
        "setsar=1,format=yuv420p"
    )


def render_video(
    image: Path, audio: Path, destination: Path, duration_seconds: int, *, ffmpeg_binary: str
) -> None:
    executable = shutil.which(os.path.expanduser(ffmpeg_binary))
    if executable is None:
        raise FileNotFoundError(
            f"FFmpeg executable {ffmpeg_binary!r} was not found. "
            "Install FFmpeg or set AMF_FFMPEG_BINARY."
        )

    partial = destination.with_suffix(".partial.mp4")
    command = [
        executable, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-loop", "1", "-framerate", "24", "-i", str(image),
        "-stream_loop", "-1", "-i", str(audio),
        "-t", str(duration_seconds), "-c:v", "libx264", "-preset", "veryfast",
        "-tune", "stillimage", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k",
        "-movflags", "+faststart", str(partial),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, errors="replace", check=False
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or "No error output."
            raise RuntimeError(f"FFmpeg exited with code {result.returncode}. {detail}")
        if partial.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty video.")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)


def _build_dynamic_command(
    scenes: list[Path],
    music: Path,
    partial: Path,
    duration: int,
    tools: MediaTools,
    *,
    video_size: tuple[int, int],
    title_overlay: str | None,
    warm_grade: bool,
    scratch: Path,
) -> list[str]:
    width, height = video_size
    count = len(scenes)
    fade_seconds = min(2.0, duration / (count * 2.5)) if count > 1 else 0.0
    clip_seconds = (duration + (count - 1) * fade_seconds) / count
    clip_frames = max(1, round(clip_seconds * FRAME_RATE))

    command: list[str] = [
        tools.ffmpeg, "-hide_banner", "-v", "error", "-y", "-xerror", "-filter_threads", "2",
    ]
    for scene in scenes:
        command.extend(["-protocol_whitelist", "file,pipe", "-i", str(scene)])
    audio_index = count
    command.extend(["-protocol_whitelist", "file,pipe", "-i", str(music)])

    filter_chains: list[str] = []
    for index in range(count):
        filter_chains.append(f"[{index}:v]{_ken_burns_filter(index, clip_frames, video_size)}[v{index}]")

    current_label = "v0"
    if count > 1:
        offset_step = clip_seconds - fade_seconds
        for index in range(1, count):
            offset = index * offset_step
            next_label = f"xf{index}"
            filter_chains.append(
                f"[{current_label}][v{index}]xfade=transition=fade:duration={fade_seconds:.3f}"
                f":offset={offset:.3f}[{next_label}]"
            )
            current_label = next_label

    post_filters: list[str] = []
    if warm_grade:
        post_filters.append(WARM_GRADE_FILTER)

    clean_title = title_overlay.strip() if title_overlay else ""
    if clean_title:
        if _ffmpeg_has_filter(tools.ffmpeg, "drawtext"):
            title_file = scratch / "title.txt"
            title_file.write_text(clean_title, encoding="utf-8")
            font_size = max(24, round(height * 0.032))
            margin_x = round(width * 0.035)
            margin_y = round(height * 0.055)
            post_filters.append(
                f"drawtext=textfile='{_escape_filter_path(title_file)}'"
                f":fontcolor=0xF6D8AA@0.90:fontsize={font_size}:x={margin_x}:y=h-th-{margin_y}"
                ":shadowcolor=0x000000@0.65:shadowx=2:shadowy=2"
            )
        else:
            if post_filters:
                graded_label = "vpost"
                filter_chains.append(f"[{current_label}]{','.join(post_filters)}[{graded_label}]")
                current_label = graded_label
                post_filters = []
            overlay_path = scratch / "title_overlay.png"
            _render_title_overlay_png(clean_title, overlay_path, video_size)
            overlay_index = audio_index + 1
            command.extend(["-protocol_whitelist", "file,pipe", "-i", str(overlay_path)])
            filter_chains.append(f"[{current_label}][{overlay_index}:v]overlay=0:0:format=auto[vout]")
            current_label = "vout"

    if post_filters:
        filter_chains.append(f"[{current_label}]{','.join(post_filters)}[vout]")
        current_label = "vout"

    is_high_res = width >= 2560
    crf = "18" if is_high_res else "20"
    audio_bitrate = "256k" if is_high_res else "192k"

    command.extend([
        "-filter_complex", ";".join(filter_chains),
        "-map", f"[{current_label}]",
        "-map", f"{audio_index}:a:0",
        "-map_metadata", "-1",
        "-t", str(duration),
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-profile:v", "high",
        "-threads", "3",
        "-crf", crf,
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", audio_bitrate,
        "-movflags", "+faststart",
        str(partial),
    ])
    return command


def render_production_video(
    image: Path | Sequence[Path],
    music: Path,
    destination: Path,
    duration: int,
    tools: MediaTools,
    *,
    video_size: tuple[int, int] = VIDEO_SIZE,
    title_overlay: str | None = None,
    warm_grade: bool = False,
    motion: bool | None = None,
) -> None:
    scenes = [image] if isinstance(image, Path) else list(image)
    if not scenes:
        raise ValueError("At least one scene image is required to render a video.")

    use_dynamic = (len(scenes) > 1) if motion is None else motion
    use_dynamic = use_dynamic or warm_grade or bool(title_overlay and title_overlay.strip())

    partial = destination.with_suffix(".partial.mp4")
    try:
        if not use_dynamic and len(scenes) == 1:
            width, height = video_size
            is_high_res = width >= 2560
            crf = "19" if is_high_res else "21"
            audio_bitrate = "256k" if is_high_res else "192k"
            run_tool(
                tools.ffmpeg, "-hide_banner", "-v", "error", "-y", "-xerror", "-filter_threads", "1",
                "-loop", "1", "-framerate", str(FRAME_RATE), "-protocol_whitelist", "file,pipe", "-i", scenes[0],
                "-protocol_whitelist", "file,pipe", "-i", music, "-map", "0:v:0", "-map", "1:a:0",
                "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1",
                "-map_metadata", "-1", "-t", str(duration), "-c:v", "libx264", "-preset", "veryfast",
                "-threads", "3", "-tune", "stillimage", "-crf", crf, "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", audio_bitrate, "-movflags", "+faststart", partial,
            )
        else:
            with TemporaryDirectory(prefix=".render-assets-", dir=destination.parent) as scratch:
                command = _build_dynamic_command(
                    scenes,
                    music,
                    partial,
                    duration,
                    tools,
                    video_size=video_size,
                    title_overlay=title_overlay,
                    warm_grade=warm_grade,
                    scratch=Path(scratch),
                )
                run_tool(*command)
        if partial.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty video.")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)

