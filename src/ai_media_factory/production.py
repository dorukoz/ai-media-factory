import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from uuid import UUID

from .assets import AssetInput, write_json
from .config import Settings
from .genai_client import redact_secrets
from .media_qa import verify_media
from .media_tools import MediaTools, executable, run_tool
from .models import ChannelConfig
from .music import MusicProvider
from .pipeline import project_run
from .rendering import render_production_video
from .storage import ProjectStore
from .visuals import VIDEO_SIZE, LocalVisualProvider, VisualProvider

logger = logging.getLogger(__name__)


def produce_video(
    store: ProjectStore,
    settings: Settings,
    channel: ChannelConfig,
    topic: str,
    duration_seconds: int | None,
    music_provider: MusicProvider,
    image: AssetInput | None = None,
    *,
    visual_provider: VisualProvider | None = None,
    video_size: tuple[int, int] = VIDEO_SIZE,
    title_overlay: str | None = None,
    warm_grade: bool = False,
    motion: bool | None = None,
    quality_profile: str = "draft",
) -> UUID:
    started = perf_counter()
    secret_values = (
        (settings.gemini_api_key.get_secret_value(),)
        if settings.gemini_api_key is not None
        else ()
    )
    with project_run(store, settings.artifacts_root, channel, topic, duration_seconds, creative_review=True) as run:
        project = run.project
        directory = project.artifact_dir
        candidate = directory / ".candidate.mp4"
        versions = {}
        details: dict = {"video_size": list(video_size), "quality_profile": quality_profile}
        timings = {}
        errors = []
        music_details: dict = {}
        visual_details: dict = {}
        thumbnail_path: Path | None = None

        @contextmanager
        def stage(name: str) -> Iterator[None]:
            run.stage = name
            stage_start = perf_counter()
            try:
                yield
            finally:
                timings[name] = perf_counter() - stage_start

        try:
            with stage("preflight"):
                tools = MediaTools(
                    executable(settings.ffmpeg_binary, "AMF_FFMPEG_BINARY"),
                    executable(settings.ffprobe_binary, "AMF_FFPROBE_BINARY"),
                )
                for name, command in (("ffmpeg", tools.ffmpeg), ("ffprobe", tools.ffprobe)):
                    versions[name] = run_tool(command, "-version", timeout=30).stdout.splitlines()[0]

            with stage("music"):
                music = music_provider.create(project, directory, tools)
                music_details = music.details
                details["music"] = music.details
                details["provider"] = music.details.get("provider")
                timings.update(music.timings_seconds)
                write_json(directory / "asset_provenance.json", {
                    "assets": [record.model_dump() for record in music.provenance],
                })
                store.record_provenance(project.id, music.provenance)

            with stage("image"):
                active_visual = visual_provider or LocalVisualProvider(image, video_size=video_size)
                visual = active_visual.create(project, directory)
                if not visual.scenes:
                    raise ValueError("Visual provider returned no scene images.")
                thumbnail_path = visual.thumbnail
                visual_details = visual.details
                timings.update(visual.timings_seconds)
                details["placeholder_artwork"] = visual.placeholder
                details["visual"] = visual.details
                all_provenance = [*music.provenance, *visual.provenance]
                write_json(directory / "asset_provenance.json", {
                    "assets": [record.model_dump() for record in all_provenance],
                })
                store.record_provenance(project.id, all_provenance)

            synthetic_disclosure = bool(
                music_details.get("synthetic_media_disclosure")
                or visual_details.get("synthetic_media_disclosure")
            )
            disclosure_notes = [
                record.disclosure_note for record in all_provenance if record.disclosure_note
            ]

            with stage("metadata"):
                description_parts = [f"Instrumental session for {channel.name}."]
                if visual.placeholder:
                    description_parts.append("The background is placeholder artwork.")
                if synthetic_disclosure:
                    description_parts.append(
                        "Includes AI-generated media; enable synthetic content disclosure when uploading."
                    )
                write_json(directory / "metadata.json", {
                    "title": f"{project.topic} | {channel.name}",
                    "description": " ".join(description_parts),
                    "channel_id": channel.id,
                    "channel_name": channel.name,
                    "target_audience": channel.target_audience,
                    "metadata_language": channel.metadata_language,
                    "upload_privacy": channel.default_upload_privacy,
                    "duration_seconds": project.duration_seconds,
                    "resolution": f"{video_size[0]}x{video_size[1]}",
                    "scenes": [scene.name for scene in visual.scenes],
                    "thumbnail": visual.thumbnail.name,
                    "music": music_details,
                    "visual": visual_details,
                    "placeholder_artwork": visual.placeholder,
                    "synthetic_media_disclosure": synthetic_disclosure,
                    "disclosure_notes": disclosure_notes,
                })

            with stage("video_render"):
                render_kwargs: dict = {}
                if video_size != VIDEO_SIZE:
                    render_kwargs["video_size"] = video_size
                if title_overlay is not None:
                    render_kwargs["title_overlay"] = title_overlay
                if warm_grade:
                    render_kwargs["warm_grade"] = warm_grade
                if motion is not None:
                    render_kwargs["motion"] = motion
                if quality_profile != "draft":
                    render_kwargs["quality_profile"] = quality_profile
                render_target: Path | list[Path] = (
                    visual.scenes[0] if len(visual.scenes) == 1 else visual.scenes
                )
                render_production_video(
                    render_target, music.audio, candidate, project.duration_seconds, tools, **render_kwargs,
                )

            with stage("media_qa"):
                qa_kwargs: dict = {}
                if video_size != VIDEO_SIZE:
                    qa_kwargs["target_size"] = video_size
                mastering_target = (music_details.get("mastering") or {}).get("target_lufs")
                if isinstance(mastering_target, (int, float)):
                    qa_kwargs["target_lufs"] = float(mastering_target)
                if thumbnail_path is not None and thumbnail_path.is_file():
                    qa_kwargs["thumbnail"] = thumbnail_path
                report = verify_media(candidate, music.audio, project.duration_seconds, tools, **qa_kwargs)
                write_json(directory / "qa_report.json", report)
                if not report["passed"]:
                    failures = [name for name, check in report["checks"].items() if not check["passed"]]
                    raise RuntimeError(f"Technical media QA failed ({', '.join(failures)}). See qa_report.json.")
                candidate.replace(directory / "final_video.mp4")
        except (Exception, KeyboardInterrupt) as exc:
            message = redact_secrets(str(exc) or type(exc).__name__, secret_values)
            errors.append({"stage": run.stage, "message": message})
            raise
        finally:
            candidate.unlink(missing_ok=True)
            uses_paid_api = bool(
                music_details.get("provider") == "lyria"
                or visual_details.get("provider") == "nano_banana"
            )
            api_usage = [
                entry
                for entry in (music_details.get("api_usage"), visual_details.get("api_usage"))
                if entry
            ]
            costs = (
                {"api": None, "api_status": "external_provider_used", "hosting": 0}
                if uses_paid_api
                else {"api": 0, "hosting": 0}
            )
            try:
                artifacts_bytes = {
                    path.name: path.stat().st_size for path in sorted(directory.iterdir()) if path.is_file()
                }
                write_json(directory / "production_report.json", {
                    "project_id": str(project.id),
                    "result": "failed" if errors else "completed",
                    "duration_seconds": project.duration_seconds,
                    "elapsed_seconds": round(perf_counter() - started, 6),
                    "stage_seconds": {key: round(value, 6) for key, value in timings.items()},
                    "artifacts_bytes": artifacts_bytes,
                    "tools": versions,
                    "details": details,
                    "errors": errors,
                    "api_usage": api_usage,
                    "costs_usd": costs,
                })
            except OSError as report_exc:
                logger.error(
                    "production_report_write_failed",
                    extra={"context": {"project_id": str(project.id), "error": redact_secrets(str(report_exc), secret_values)}},
                )

    return project.id
