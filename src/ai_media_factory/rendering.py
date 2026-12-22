import os
import shutil
import subprocess
from pathlib import Path

from .media_tools import MediaTools, run_tool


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


def render_production_video(
    image: Path, music: Path, destination: Path, duration: int, tools: MediaTools,
) -> None:
    partial = destination.with_suffix(".partial.mp4")
    try:
        run_tool(
            tools.ffmpeg, "-hide_banner", "-v", "error", "-y", "-xerror", "-filter_threads", "1",
            "-loop", "1", "-framerate", "24", "-protocol_whitelist", "file,pipe", "-i", image,
            "-protocol_whitelist", "file,pipe", "-i", music, "-map", "0:v:0", "-map", "1:a:0",
            "-map_metadata", "-1", "-t", str(duration), "-c:v", "libx264", "-preset", "veryfast",
            "-threads", "3", "-tune", "stillimage", "-crf", "21", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", partial,
        )
        if partial.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty video.")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)

