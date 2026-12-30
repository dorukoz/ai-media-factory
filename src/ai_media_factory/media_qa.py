import json
import math
import re
import struct
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .assets import file_digest
from .media_tools import MediaTools, run_tool
from .visuals import THUMBNAIL_SIZE, VIDEO_SIZE

DURATION_TOLERANCE = 0.15
PEAK_LIMIT_DBFS = -0.1
TRUE_PEAK_LIMIT_DBTP = -0.5
LUFS_TOLERANCE = 2.0
SILENCE_THRESHOLD_DBFS = -50
MIN_SILENCE_SECONDS = 0.5
MAX_SILENCE_RATIO = 0.05
MAX_SINGLE_SILENCE_SECONDS = 3.0
MAX_BLACK_SECONDS = 0.5
ACCEPTED_SAMPLE_RATES = (44_100, 48_000)
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024  # YouTube 2 MB thumbnail limit


def _duration(value: str | float | None) -> float | None:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) else None


def _is_faststart_mp4(path: Path) -> bool | None:
    """Inspect top-level MP4 boxes to confirm ``moov`` appears before ``mdat``."""
    try:
        file_size = path.stat().st_size
        moov_pos: int | None = None
        mdat_pos: int | None = None
        with path.open("rb") as stream:
            offset = 0
            while offset + 8 <= file_size:
                stream.seek(offset)
                header = stream.read(8)
                if len(header) < 8:
                    break
                box_size, box_type = struct.unpack(">I4s", header)
                if box_size == 1:
                    ext = stream.read(8)
                    if len(ext) < 8:
                        break
                    box_size = struct.unpack(">Q", ext)[0]
                elif box_size == 0:
                    box_size = file_size - offset
                if box_size < 8:
                    return None
                if box_type == b"moov" and moov_pos is None:
                    moov_pos = offset
                elif box_type == b"mdat" and mdat_pos is None:
                    mdat_pos = offset
                if moov_pos is not None and mdat_pos is not None:
                    return moov_pos < mdat_pos
                offset += box_size
        return False if moov_pos is None or mdat_pos is None else moov_pos < mdat_pos
    except OSError:
        return None


def _parse_loudnorm_output(stderr: str) -> dict[str, float] | None:
    start = stderr.rfind("{")
    end = stderr.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        raw = json.loads(stderr[start : end + 1])
        input_i = float(raw["input_i"])
        input_tp = float(raw["input_tp"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if not (math.isfinite(input_i) and math.isfinite(input_tp)):
        return None
    return {"integrated_lufs": input_i, "true_peak_dbtp": input_tp}


def verify_thumbnail(path: Path) -> dict:
    """Validate thumbnail existence, JPEG format, dimensions, and YouTube 2 MB limit."""
    checks: dict[str, dict] = {}
    exists = path.is_file()
    size = path.stat().st_size if exists else 0
    checks["thumbnail_exists"] = {"passed": exists and size > 0, "observed": size, "expected": "nonempty JPEG"}
    checks["thumbnail_size_bytes"] = {
        "passed": exists and 0 < size <= MAX_THUMBNAIL_BYTES,
        "observed": size,
        "expected": {"max_bytes": MAX_THUMBNAIL_BYTES},
    }
    dimensions = None
    fmt = None
    if exists and size > 0:
        try:
            with Image.open(path) as img:
                img.verify()
            with Image.open(path) as img:
                fmt = img.format
                dimensions = img.size
        except (OSError, UnidentifiedImageError):
            dimensions = None
    checks["thumbnail_format"] = {"passed": fmt == "JPEG", "observed": fmt, "expected": "JPEG"}
    checks["thumbnail_dimensions"] = {
        "passed": dimensions == THUMBNAIL_SIZE,
        "observed": dimensions,
        "expected": THUMBNAIL_SIZE,
    }
    return {"passed": all(item["passed"] for item in checks.values()), "checks": checks}


def verify_media(
    video: Path,
    music: Path,
    target_seconds: int,
    tools: MediaTools,
    *,
    target_size: tuple[int, int] = VIDEO_SIZE,
    target_lufs: float | None = None,
    thumbnail: Path | None = None,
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
    check("pixel_format", video_stream.get("pix_fmt") == "yuv420p", video_stream.get("pix_fmt"), "yuv420p")
    check("audio_codec", audio_stream.get("codec_name") == "aac", audio_stream.get("codec_name"), "aac")
    check("audio_channels", audio_stream.get("channels") == 2, audio_stream.get("channels"), 2)
    sample_rate = int(audio_stream["sample_rate"]) if str(audio_stream.get("sample_rate", "")).isdigit() else None
    check("audio_sample_rate", sample_rate in ACCEPTED_SAMPLE_RATES, sample_rate, ACCEPTED_SAMPLE_RATES)
    faststart = _is_faststart_mp4(video) if size else None
    check("faststart", faststart is True, faststart, True)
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
    silent_intervals: list[float] = []
    black_intervals: list[float] = []
    loudness_stats: dict[str, float] | None = None
    if videos and audios:
        try:
            audio_filters = (
                f"volumedetect,silencedetect=n={SILENCE_THRESHOLD_DBFS}dB:d={MIN_SILENCE_SECONDS}"
            )
            if target_lufs is not None:
                audio_filters += f",loudnorm=I={target_lufs:.2f}:TP={TRUE_PEAK_LIMIT_DBTP:.2f}:print_format=json"
            result = run_tool(
                tools.ffmpeg, "-hide_banner", "-nostats", "-v", "info", "-xerror",
                "-err_detect", "explode", "-protocol_whitelist", "file,pipe", "-i", video,
                "-map", "0:v:0", "-map", "0:a:0", "-threads", "2",
                "-vf", f"blackdetect=d={MAX_BLACK_SECONDS}:pix_th=0.05",
                "-af", audio_filters,
                "-f", "null", "-",
                timeout=1800,
            )
            decoded = True
            peaks = re.findall(r"max_volume:\s*(-?[\d.]+)\s*dB", result.stderr)
            peak_dbfs = float(peaks[-1]) if peaks else None
            silent_intervals = [float(value) for value in re.findall(r"silence_duration:\s*([\d.]+)", result.stderr)]
            black_intervals = [float(value) for value in re.findall(r"black_duration:\s*([\d.]+)", result.stderr)]
            if target_lufs is not None:
                loudness_stats = _parse_loudnorm_output(result.stderr)
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(str(exc))

    check("full_decode", decoded, decoded, True)
    music_peak_dbfs: float | None = None
    if decoded and music.is_file():
        try:
            music_scan = run_tool(
                tools.ffmpeg, "-hide_banner", "-nostats", "-v", "info",
                "-protocol_whitelist", "file,pipe", "-i", music,
                "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-",
                timeout=300,
            )
            music_peaks = re.findall(r"max_volume:\s*(-?[\d.]+)\s*dB", music_scan.stderr)
            music_peak_dbfs = float(music_peaks[-1]) if music_peaks else None
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(str(exc))
    observed_peaks = [value for value in (peak_dbfs, music_peak_dbfs) if value is not None]
    worst_peak = max(observed_peaks) if observed_peaks else None
    check("audio_clipping", worst_peak is not None and worst_peak < PEAK_LIMIT_DBFS, worst_peak,
          {"peak_dbfs_below": PEAK_LIMIT_DBFS, "video_peak_dbfs": peak_dbfs, "music_peak_dbfs": music_peak_dbfs})
    total_silence = sum(silent_intervals)
    longest_silence = max(silent_intervals, default=0.0)
    silence_limit = max(MIN_SILENCE_SECONDS, MAX_SILENCE_RATIO * target_seconds)
    longest_limit = min(MAX_SINGLE_SILENCE_SECONDS, silence_limit)
    check(
        "excessive_silence", decoded and total_silence <= silence_limit and longest_silence <= longest_limit,
        {"total_seconds": round(total_silence, 4), "longest_seconds": longest_silence} if decoded else None,
        {"total_seconds_at_most": silence_limit, "longest_seconds_at_most": longest_limit,
         "threshold_dbfs": SILENCE_THRESHOLD_DBFS, "minimum_interval_seconds": MIN_SILENCE_SECONDS},
    )
    total_black = sum(black_intervals)
    check(
        "black_frames", decoded and total_black <= MAX_BLACK_SECONDS,
        {"total_seconds": round(total_black, 4)} if decoded else None,
        {"total_seconds_at_most": MAX_BLACK_SECONDS},
    )

    if target_lufs is not None:
        observed_lufs = loudness_stats["integrated_lufs"] if loudness_stats else None
        observed_tp = loudness_stats["true_peak_dbtp"] if loudness_stats else None
        check(
            "integrated_loudness",
            observed_lufs is not None and abs(observed_lufs - target_lufs) <= LUFS_TOLERANCE,
            observed_lufs,
            {"target_lufs": target_lufs, "tolerance_lu": LUFS_TOLERANCE},
        )
        check(
            "true_peak",
            observed_tp is not None and observed_tp <= TRUE_PEAK_LIMIT_DBTP,
            observed_tp,
            {"max_dbtp": TRUE_PEAK_LIMIT_DBTP},
        )

    if thumbnail is not None:
        thumb_report = verify_thumbnail(thumbnail)
        checks.update(thumb_report["checks"])

    passed = all(item["passed"] for item in checks.values())
    return {"passed": passed, "checks": checks, "errors": errors,
            "video_sha256": file_digest(video) if size else None}
