import base64
import mimetypes
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

from .assets import AssetProvenance, file_digest, provenance
from .config import DEFAULT_LYRIA_MODEL
from .genai_client import DEFAULT_TIMEOUT_MS, call_with_retry, create_genai_client, redact_secrets
from .media_tools import MediaTools
from .models import ContentProject
from .music import MusicResult, master_audio

LYRIA_SAMPLE_RATE = 48_000
TARGET_LUFS = -14.0
MAX_LYRIA_DURATION_SECONDS = 300
MIN_REFERENCE_AUDIO_SECONDS = 3.0
MAX_REFERENCE_AUDIO_BYTES = 20 * 1024 * 1024  # 20 MB inline payload guard
DURATION_SHORTFALL_TOLERANCE_SECONDS = 1.0

LYRIA_DISCLOSURE_NOTE = (
    "Contains AI-generated instrumental music produced with Google Lyria. "
    "Enable YouTube altered/synthetic content disclosure when uploading."
)
LYRIA_LICENSE_NOTE = (
    "Google GenAI API generated output (subject to active API commercial terms; human creative review required)"
)

_MIME_EXTENSIONS = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/mp4": ".m4a",
}


def default_genai_client(api_key: str) -> Any:
    return create_genai_client(api_key, api_version="v1beta", timeout_ms=DEFAULT_TIMEOUT_MS)


def build_lyria_prompt(project: ContentProject, *, has_reference_audio: bool = False) -> str:
    genres = ", ".join(project.channel.genres)
    lines = [
        f"Compose a {project.duration_seconds}-second cozy, late-night Turkish-inspired café jazz instrumental "
        f"titled '{project.topic}' for the channel '{project.channel.name}'.",
        f"Musical direction: {genres}.",
        "Instrumentation: warm nylon-string guitar with subtle Anatolian melodic phrasing, "
        "soft upright piano or Rhodes chords, mellow upright bass, gentle brushed drums, "
        "intimate late-night Istanbul café room acoustics.",
        "Mood: unhurried, nostalgic, rain-softened, soothing for studying, reading, or late-night listening.",
        "Strict constraint: purely instrumental only — no vocals, no singing, no humming, no spoken word.",
    ]
    if has_reference_audio:
        lines.append(
            "Use the provided instrumental audio reference as the harmonic seed, guitar voicing, and rhythmic groove, "
            "expanding it naturally into a cohesive full-length arrangement."
        )
    return " ".join(lines)


def _decode_bytes(data: bytes | str) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, str):
        return base64.b64decode(data)
    raise ValueError("Unsupported audio payload type in Lyria response.")


def _extract_audio_payload(response: Any) -> tuple[bytes, str, str | None]:
    interaction_id = getattr(response, "id", None)
    if not isinstance(interaction_id, str):
        interaction_id = None

    for item in getattr(response, "outputs", None) or ():
        item_type = getattr(item, "type", None)
        data = getattr(item, "data", None)
        mime_type = getattr(item, "mime_type", None) or "audio/wav"
        if (item_type == "audio" or str(mime_type).startswith("audio/")) and data is not None:
            return _decode_bytes(data), str(mime_type), interaction_id

    for candidate in getattr(response, "candidates", None) or ():
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or ():
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None) is not None:
                mime_type = getattr(inline, "mime_type", None) or "audio/wav"
                if str(mime_type).startswith("audio/"):
                    return _decode_bytes(inline.data), str(mime_type), interaction_id

    raise RuntimeError("Lyria API response did not contain an audio payload.")


def _extension_for_mime(mime_type: str) -> str:
    clean = mime_type.split(";", 1)[0].strip().lower()
    if clean in _MIME_EXTENSIONS:
        return _MIME_EXTENSIONS[clean]
    guessed = mimetypes.guess_extension(clean)
    return guessed if guessed in (".wav", ".mp3", ".ogg", ".flac", ".m4a") else ".wav"


def _probe_audio_duration(path: Path, tools: MediaTools) -> float | None:
    try:
        info = tools.probe(path)
        raw_duration = info.get("format", {}).get("duration")
        if raw_duration is not None:
            return float(raw_duration)
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def _prepare_reference_input(path: Path, tools: MediaTools) -> tuple[Path, str, str, float | None]:
    source = path.expanduser().resolve(strict=True)
    if source.suffix.lower() not in (".wav", ".mp3") or not source.is_file():
        raise ValueError("Reference audio must be a regular WAV or MP3 file.")
    size = source.stat().st_size
    if size == 0:
        raise ValueError("Reference audio file is empty.")
    if size > MAX_REFERENCE_AUDIO_BYTES:
        raise ValueError(
            f"Reference audio exceeds the {MAX_REFERENCE_AUDIO_BYTES // (1024 * 1024)} MB inline upload limit. "
            "Trim to a 10–30 second instrumental motif or convert to MP3."
        )
    mime_type = "audio/wav" if source.suffix.lower() == ".wav" else "audio/mpeg"
    digest = file_digest(source)
    info = tools.probe(source)
    audio_streams = [stream for stream in info.get("streams", []) if stream.get("codec_type") == "audio"]
    video_streams = [stream for stream in info.get("streams", []) if stream.get("codec_type") == "video"]
    if len(audio_streams) != 1 or video_streams:
        raise ValueError("Reference audio must contain exactly one audio stream and no video streams.")
    raw_duration = info.get("format", {}).get("duration")
    duration = float(raw_duration) if raw_duration is not None else None
    if duration is not None and duration < MIN_REFERENCE_AUDIO_SECONDS:
        raise ValueError(f"Reference audio must be at least {MIN_REFERENCE_AUDIO_SECONDS:.0f} seconds long.")
    return source, mime_type, digest, duration


@dataclass(frozen=True)
class LyriaMusicProvider:
    api_key: str
    model: str = DEFAULT_LYRIA_MODEL
    reference_audio: Path | None = None
    seed: int | None = None
    target_lufs: float = TARGET_LUFS
    sample_rate: int = LYRIA_SAMPLE_RATE
    max_duration_seconds: int = MAX_LYRIA_DURATION_SECONDS
    allow_short_output: bool = False
    max_attempts: int = 3
    client_factory: Callable[[str], Any] = default_genai_client

    def create(self, project: ContentProject, output_dir: Path, tools: MediaTools) -> MusicResult:
        if not self.api_key.strip():
            raise ValueError("GEMINI_API_KEY (or GOOGLE_API_KEY) is required for Lyria generation.")
        if project.duration_seconds > self.max_duration_seconds:
            raise ValueError(
                f"Single-shot Lyria generation supports at most {self.max_duration_seconds} seconds "
                f"(requested {project.duration_seconds}s). Generate shorter tracks and sequence them for long mixes."
            )

        ref_source: Path | None = None
        ref_sha256: str | None = None
        ref_duration: float | None = None
        ref_mime: str | None = None

        if self.reference_audio is not None:
            ref_source, ref_mime, ref_sha256, ref_duration = _prepare_reference_input(self.reference_audio, tools)

        prompt = build_lyria_prompt(project, has_reference_audio=ref_source is not None)
        client = self.client_factory(self.api_key.strip())

        if ref_source is not None and ref_mime is not None:
            ref_bytes = ref_source.read_bytes()
            request_input: Any = [
                prompt,
                {
                    "type": "audio",
                    "data": base64.b64encode(ref_bytes).decode("ascii"),
                    "mime_type": ref_mime,
                },
            ]
        else:
            request_input = prompt

        kwargs: dict[str, Any] = {"model": self.model, "input": request_input}
        if self.seed is not None:
            kwargs["config"] = {"seed": self.seed}

        gen_started = perf_counter()
        try:
            response, retries = call_with_retry(
                lambda: client.interactions.create(**kwargs),
                max_attempts=self.max_attempts,
            )
        except Exception as exc:
            raise RuntimeError(redact_secrets(f"Lyria API request failed: {exc}", (self.api_key,))) from exc
        generation_seconds = perf_counter() - gen_started

        audio_bytes, mime_type, interaction_id = _extract_audio_payload(response)
        raw_path = output_dir / f"lyria_raw{_extension_for_mime(mime_type)}"
        raw_path.write_bytes(audio_bytes)
        if raw_path.stat().st_size == 0:
            raise RuntimeError("Lyria returned empty audio output.")

        raw_duration = _probe_audio_duration(raw_path, tools)
        if (
            not self.allow_short_output
            and raw_duration is not None
            and raw_duration < project.duration_seconds - DURATION_SHORTFALL_TOLERANCE_SECONDS
        ):
            raise RuntimeError(
                f"Lyria returned {raw_duration:.2f}s of audio, shorter than requested "
                f"{project.duration_seconds}s. Refusing to silently pad trailing silence."
            )

        master_started = perf_counter()
        music_path = output_dir / "music.wav"
        with TemporaryDirectory(prefix=".lyria-master-", dir=output_dir) as scratch:
            raw_copy = Path(scratch) / raw_path.name
            shutil.copyfile(raw_path, raw_copy)
            mastering_info = master_audio(
                tools,
                raw_copy,
                music_path,
                project.duration_seconds,
                normalize_lufs=self.target_lufs,
                sample_rate=self.sample_rate,
            )
        mastering_seconds = perf_counter() - master_started

        disclosure = LYRIA_DISCLOSURE_NOTE
        if ref_source is not None:
            disclosure = (
                f"{LYRIA_DISCLOSURE_NOTE} Guided by user-supplied instrumental reference '{ref_source.name}'."
            )

        provenance_records: list[AssetProvenance] = [
            provenance(
                music_path,
                "generated_audio",
                source=f"Google Lyria ({self.model})",
                license=LYRIA_LICENSE_NOTE,
                credit="Google Lyria / AI Media Factory",
                provider="lyria",
                model=self.model,
                prompt=prompt,
                seed=self.seed,
                reference_file=ref_source.name if ref_source else None,
                reference_sha256=ref_sha256,
                interaction_id=interaction_id,
                disclosure_note=disclosure,
            ),
            provenance(
                raw_path,
                "raw_generated_audio",
                source=f"Google Lyria raw output ({self.model})",
                license=LYRIA_LICENSE_NOTE,
                credit="Google Lyria",
                provider="lyria",
                model=self.model,
                prompt=prompt,
                seed=self.seed,
                reference_file=ref_source.name if ref_source else None,
                reference_sha256=ref_sha256,
                interaction_id=interaction_id,
                disclosure_note=disclosure,
            ),
        ]
        if ref_source is not None:
            provenance_records.append(
                provenance(
                    ref_source,
                    "reference_audio",
                    source=f"Local reference audio ({ref_source.name})",
                    license="User-supplied reference recording",
                    credit="Channel operator",
                    provider="import",
                )
            )

        details = {
            "provider": "lyria",
            "model": self.model,
            "interaction_id": interaction_id,
            "seed": self.seed,
            "reference_audio": ref_source.name if ref_source else None,
            "reference_duration_seconds": ref_duration,
            "raw_audio_file": raw_path.name,
            "raw_duration_seconds": raw_duration,
            "raw_mime_type": mime_type,
            "mastering": mastering_info,
            "synthetic_media_disclosure": True,
            "api_usage": {
                "provider": "lyria",
                "model": self.model,
                "requests": 1,
                "retries": retries,
                "audio_seconds_requested": project.duration_seconds,
                "audio_seconds_returned": raw_duration,
            },
        }
        return MusicResult(
            audio=music_path,
            provenance=provenance_records,
            details=details,
            timings_seconds={
                "lyria_generation": generation_seconds,
                "audio_mastering": mastering_seconds,
            },
        )
