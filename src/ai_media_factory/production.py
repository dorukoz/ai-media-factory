from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from uuid import UUID

from .assets import AssetInput, write_json
from .config import Settings
from .media_qa import verify_media
from .media_tools import MediaTools, executable, run_tool
from .models import ChannelConfig
from .music import MusicProvider
from .pipeline import project_run
from .rendering import render_production_video
from .storage import ProjectStore
from .visuals import prepare_visual


def produce_video(
    store: ProjectStore,
    settings: Settings,
    channel: ChannelConfig,
    topic: str,
    duration_seconds: int | None,
    music_provider: MusicProvider,
    image: AssetInput | None = None,
) -> UUID:
    started = perf_counter()
    with project_run(store, settings.artifacts_root, channel, topic, duration_seconds, creative_review=True) as run:
        project = run.project
        directory = project.artifact_dir
        candidate = directory / ".candidate.mp4"
        versions = {}
        details = {}
        timings = {}
        errors = []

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
                    versions[name] = run_tool(command, "-version").stdout.splitlines()[0]

            with stage("music"):
                music = music_provider.create(project, directory, tools)
                details.update(music.details)
                timings.update(music.timings_seconds)
                write_json(directory / "asset_provenance.json", {
                    "assets": [record.model_dump() for record in music.provenance],
                })

            with stage("image"):
                visual = prepare_visual(directory, image)
                details["placeholder_artwork"] = visual.placeholder
                write_json(directory / "asset_provenance.json", {
                    "assets": [record.model_dump() for record in [*music.provenance, visual]],
                })

            with stage("metadata"):
                write_json(directory / "metadata.json", {
                    "title": f"{project.topic} | {channel.name}",
                    "description": f"Local instrumental video for {channel.name}. "
                                   + ("The background is placeholder artwork." if visual.placeholder else ""),
                    "channel_id": channel.id,
                    "channel_name": channel.name,
                    "target_audience": channel.target_audience,
                    "metadata_language": channel.metadata_language,
                    "upload_privacy": channel.default_upload_privacy,
                    "duration_seconds": project.duration_seconds,
                    "music": music.details,
                    "placeholder_artwork": visual.placeholder,
                })

            with stage("video_render"):
                render_production_video(directory / "background.jpg", music.audio, candidate, project.duration_seconds, tools)

            with stage("media_qa"):
                report = verify_media(candidate, music.audio, project.duration_seconds, tools)
                write_json(directory / "qa_report.json", report)
                if not report["passed"]:
                    failures = [name for name, check in report["checks"].items() if not check["passed"]]
                    raise RuntimeError(f"Technical media QA failed ({', '.join(failures)}). See qa_report.json.")
                candidate.replace(directory / "final_video.mp4")
        except (Exception, KeyboardInterrupt) as exc:
            errors.append({"stage": run.stage, "message": str(exc) or type(exc).__name__})
            raise
        finally:
            candidate.unlink(missing_ok=True)
            write_json(directory / "production_report.json", {
                "project_id": str(project.id),
                "result": "failed" if errors else "completed",
                "duration_seconds": project.duration_seconds,
                "elapsed_seconds": round(perf_counter() - started, 6),
                "stage_seconds": {key: round(value, 6) for key, value in timings.items()},
                "artifacts_bytes": {path.name: path.stat().st_size for path in sorted(directory.iterdir()) if path.is_file()},
                "tools": versions,
                "details": details,
                "errors": errors,
                "costs_usd": {"api": 0, "hosting": 0},
            })

    return project.id
