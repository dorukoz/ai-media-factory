import math
import re
from pathlib import Path

from .assets import file_digest
from .media_tools import MediaTools, run_tool
from .visuals import VIDEO_SIZE

DURATION_TOLERANCE = 0.15
PEAK_LIMIT_DBFS = -0.1
SILENCE_THRESHOLD_DBFS = -50
MIN_SILENCE_SECONDS = 0.5


def _duration(value: str | float | None) -> float | None:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) else None


def verify_media(
    video: Path,
    music: Path,
    target_seconds: int,
    tools: MediaTools,
    *,
    target_size: tuple[int, int] = VIDEO_SIZE,
) -> dict:
    checks = {}
    errors = []

    def check(key: str, passed: bool, observed, expected) -> None:
        checks[key] = {"passed": passed, "observed": observed, "expected": expected}

    def check_duration(key: str, value: str | float | None) -> None:
        seconds = _duration(value)
        check(key, seconds is not None and abs(seconds - target_seconds) <= DURATION_TOLERANCE,
              seconds, {"seconds": target_seconds, "tolerance_seconds": DURATION_TOLERANCE})

    size = video.stat().st_size if video.is_file() else 0
    check("file_size", size > 0, size, "nonempty file in bytes")
    try:
        result = tools.probe(video) if size else {}
    except (OSError, RuntimeError, ValueError) as exc:
        result = {}
        errors.append(str(exc))

    media_format = result.get("format", {})
    streams = result.get("streams", [])
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    audios = [stream for stream in streams if stream.get("codec_type") == "audio"]
    video_stream = videos[0] if videos else {}
    audio_stream = audios[0] if audios else {}
    formats = media_format.get("format_name", "").split(",")
    check("mp4_container", "mp4" in formats, media_format.get("format_name"), "MP4")
    check("streams", len(videos) == len(audios) == 1, {"video": len(videos), "audio": len(audios)},
          {"video": 1, "audio": 1})
    resolution = (video_stream.get("width"), video_stream.get("height"))
    check("resolution", resolution == target_size, resolution, target_size)
    check("video_codec", video_stream.get("codec_name") == "h264", video_stream.get("codec_name"), "h264")
    check("audio_codec", audio_stream.get("codec_name") == "aac", audio_stream.get("codec_name"), "aac")
    check_duration("container_duration", media_format.get("duration"))
    check_duration("video_duration", video_stream.get("duration"))
    check_duration("audio_duration", audio_stream.get("duration"))
    try:
        wav = tools.probe(music)
        check_duration("music_wav_duration", wav.get("format", {}).get("duration"))
    except (OSError, RuntimeError, ValueError) as exc:
        errors.append(str(exc))
        check_duration("music_wav_duration", None)

    decoded = False
    peak_dbfs = None
    silent_intervals = []
    if videos and audios:
        try:
            result = run_tool(
                tools.ffmpeg, "-hide_banner", "-nostats", "-v", "info", "-xerror",
                "-err_detect", "explode", "-protocol_whitelist", "file,pipe", "-i", video,
                "-map", "0:v:0", "-map", "0:a:0", "-threads", "2",
                "-af", f"volumedetect,silencedetect=n={SILENCE_THRESHOLD_DBFS}dB:d={MIN_SILENCE_SECONDS}",
                "-f", "null", "-",
            )
            decoded = True
            peaks = re.findall(r"max_volume:\s*(-?[\d.]+)\s*dB", result.stderr)
            peak_dbfs = float(peaks[-1]) if peaks else None
            silent_intervals = [float(value) for value in re.findall(r"silence_duration:\s*([\d.]+)", result.stderr)]
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(str(exc))

    check("full_decode", decoded, decoded, True)
    check("audio_clipping", peak_dbfs is not None and peak_dbfs < PEAK_LIMIT_DBFS, peak_dbfs,
          {"peak_dbfs_below": PEAK_LIMIT_DBFS})
    total_silence = sum(silent_intervals)
    longest_silence = max(silent_intervals, default=0.0)
    silence_limit = max(MIN_SILENCE_SECONDS, 0.2 * target_seconds)
    longest_limit = min(5.0, silence_limit)
    check(
        "excessive_silence", decoded and total_silence <= silence_limit and longest_silence <= longest_limit,
        {"total_seconds": round(total_silence, 4), "longest_seconds": longest_silence} if decoded else None,
        {"total_seconds_at_most": silence_limit, "longest_seconds_at_most": longest_limit,
         "threshold_dbfs": SILENCE_THRESHOLD_DBFS, "minimum_interval_seconds": MIN_SILENCE_SECONDS},
    )
    passed = all(item["passed"] for item in checks.values())
    return {"passed": passed, "checks": checks, "errors": errors,
            "video_sha256": file_digest(video) if size else None}

