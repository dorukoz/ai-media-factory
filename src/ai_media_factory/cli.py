import argparse
import json
import logging
import sqlite3
from collections.abc import Sequence
from functools import partial
from pathlib import Path
from uuid import UUID

from .assets import AssetInput
from .config import Settings, load_channel
from .genai_client import redact_secrets
from .logging_setup import configure_logging
from .lyria import LyriaMusicProvider
from .models import ProjectStatus, ReviewStatus
from .music import SOUNDFONT_NAME, ImportMusicProvider, LocalMIDIMusicProvider, MusicProvider
from .nano_banana import NanoBananaVisualProvider
from .pipeline import ProductionError, produce_project
from .production import produce_video
from .rendering import RENDER_PROFILES, render_video
from .storage import ProjectStore
from .visuals import RESOLUTION_PRESETS, LocalVisualProvider, VisualProvider

logger = logging.getLogger(__name__)
_PACKAGE_CHANNEL = Path(__file__).resolve().parents[2] / "channels" / "bosphorus-sessions.json"
DEFAULT_CHANNEL = _PACKAGE_CHANNEL if _PACKAGE_CHANNEL.is_file() else Path("channels/bosphorus-sessions.json")


def _asset_input(args: argparse.Namespace, name: str) -> AssetInput | None:
    path = getattr(args, name)
    license_note = getattr(args, f"{name}_license")
    source = getattr(args, f"{name}_source")
    credit = getattr(args, f"{name}_credit")
    if path is None and not any((license_note, source, credit)):
        return None
    if path is None or not license_note or not source:
        raise ValueError(f"Provide --{name}, --{name}-license and --{name}-source together.")
    return AssetInput(path=path, license=license_note, source=source, credit=credit or "")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai-media-factory", description="Produce local instrumental music videos.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Initialize SQLite storage")
    produce = commands.add_parser("produce", help="Create and render a mock content project")
    produce.add_argument("--topic", required=True, help="Creative concept for the project")
    produce.add_argument("--duration-seconds", type=int, help="Override the channel's duration")
    produce.add_argument(
        "--channel-config", type=Path, default=DEFAULT_CHANNEL,
        help="Path to the channel configuration JSON",
    )
    status = commands.add_parser("status", help="Show a stored project as JSON")
    status.add_argument("project_id", type=UUID)
    production = commands.add_parser("produce-video", help="Produce and verify a full instrumental video")
    production.add_argument("--topic", default="Rainy evening on the Bosphorus")
    production.add_argument("--duration-seconds", type=int, help="Override the channel's duration")
    production.add_argument("--channel-config", type=Path, default=DEFAULT_CHANNEL)
    production.add_argument("--seed", type=int, default=None, help="Optional seed (MIDI defaults to 42; omitted for Lyria unless set)")
    production.add_argument(
        "--quality-profile", choices=tuple(RENDER_PROFILES),
        help="FFmpeg encoding profile (default: release for nano_banana, draft otherwise)",
    )
    production.add_argument(
        "--audio-provider", choices=("fluidsynth", "lyria", "import"),
        help="Override AMF_AUDIO_PROVIDER (default: fluidsynth, or import when --music is given)",
    )
    production.add_argument(
        "--visual-provider", choices=("placeholder", "nano_banana", "import"),
        help="Override AMF_VISUAL_PROVIDER (default: placeholder, or import when --image is given)",
    )
    production.add_argument(
        "--reference-audio", type=Path,
        help="Optional local WAV/MP3 instrumental guitar or chord reference for Lyria",
    )
    production.add_argument(
        "--resolution", choices=tuple(RESOLUTION_PRESETS),
        help="Output resolution (default: 1440p for nano_banana, 1080p otherwise)",
    )
    production.add_argument(
        "--warm-grade", action="store_true",
        help="Apply a subtle warm color grade (FFmpeg eq filter)",
    )
    production.add_argument(
        "--title-overlay",
        help="Text overlay showing the track/session title",
    )
    production.add_argument(
        "--no-title-overlay", action="store_true",
        help="Disable the automatic title overlay for AI-generated multi-scene videos",
    )
    for name, help_text in (
        ("music", "Rights-cleared WAV or MP3 file"),
        ("image", "Rights-cleared JPEG, PNG, or still WebP file"),
        ("soundfont", "Alternate SoundFont instrument bank"),
    ):
        production.add_argument(f"--{name}", type=Path, help=help_text)
        production.add_argument(f"--{name}-license", help="License identifier or permission terms")
        production.add_argument(f"--{name}-source", help="Origin or source URL")
        production.add_argument(f"--{name}-credit", help="Creator or required credit")
    review = commands.add_parser("review", help="Record manual creative approval or rejection")
    review.add_argument("project_id", type=UUID)
    review.add_argument("decision", choices=(ReviewStatus.APPROVED, ReviewStatus.REJECTED), type=ReviewStatus)
    review.add_argument("--note", help="Optional creative review notes")
    listing = commands.add_parser("list", help="List recent projects as JSON")
    listing.add_argument("--status", choices=tuple(s.value for s in ProjectStatus), help="Filter by project status")
    listing.add_argument("--limit", type=int, default=50, help="Maximum projects to return")
    commands.add_parser("recover", help="Mark leftover running projects as failed after an interrupted run")
    args = parser.parse_args(argv)

    configure_logging("INFO")
    try:
        settings = Settings.from_env()
        configure_logging(settings.log_level)
        store = ProjectStore(settings.database_path)
        store.initialize()

        if args.command == "init":
            print(json.dumps({"database": str(store.path)}))
        elif args.command == "produce":
            project_id = produce_project(
                store,
                settings.artifacts_root,
                load_channel(args.channel_config),
                args.topic,
                args.duration_seconds,
                renderer=partial(render_video, ffmpeg_binary=settings.ffmpeg_binary),
            )
            print(project_id)
        elif args.command == "produce-video":
            channel = load_channel(args.channel_config)
            audio = _asset_input(args, "music")
            image = _asset_input(args, "image")
            has_soundfont_args = any(
                (args.soundfont, args.soundfont_license, args.soundfont_source, args.soundfont_credit)
            )

            audio_provider_name = args.audio_provider or ("import" if audio else settings.audio_provider)
            visual_provider_name = args.visual_provider or ("import" if image else settings.visual_provider)

            if audio and audio_provider_name != "import":
                raise ValueError("--music cannot be combined with --audio-provider other than import.")
            if audio_provider_name == "import" and audio is None:
                raise ValueError("--audio-provider import requires --music, --music-license, and --music-source.")
            if has_soundfont_args and audio_provider_name != "fluidsynth":
                raise ValueError("SoundFont options apply to locally composed MIDI audio.")
            if args.reference_audio is not None and audio_provider_name != "lyria":
                raise ValueError("--reference-audio is only supported with --audio-provider lyria.")

            if image and visual_provider_name != "import":
                raise ValueError("--image cannot be combined with --visual-provider other than import.")
            if visual_provider_name == "import" and image is None:
                raise ValueError("--visual-provider import requires --image, --image-license, and --image-source.")

            resolution_name = args.resolution or ("1440p" if visual_provider_name == "nano_banana" else "1080p")
            video_size = RESOLUTION_PRESETS[resolution_name]

            music_provider: MusicProvider
            if audio_provider_name == "import":
                assert audio is not None
                music_provider = ImportMusicProvider(audio)
            elif audio_provider_name == "lyria":
                api_key = settings.require_gemini_api_key("Lyria music generation")
                music_provider = LyriaMusicProvider(
                    api_key=api_key,
                    model=settings.lyria_model,
                    reference_audio=args.reference_audio,
                    seed=args.seed,
                )
            else:
                soundfont = _asset_input(args, "soundfont")
                music_provider = LocalMIDIMusicProvider(
                    soundfont or settings.database_path.parent / "assets" / SOUNDFONT_NAME,
                    settings.fluidsynth_binary,
                    42 if args.seed is None else args.seed,
                )

            visual_provider: VisualProvider
            if visual_provider_name == "nano_banana":
                api_key = settings.require_gemini_api_key("Nano Banana visual generation")
                visual_provider = NanoBananaVisualProvider(
                    api_key=api_key,
                    model=settings.nano_banana_model,
                    video_size=video_size,
                )
            elif visual_provider_name == "import":
                visual_provider = LocalVisualProvider(image, video_size=video_size)
            else:
                visual_provider = LocalVisualProvider(None, video_size=video_size)

            if args.no_title_overlay:
                title_overlay = None
            elif args.title_overlay is not None:
                title_overlay = args.title_overlay
            elif visual_provider_name == "nano_banana":
                title_overlay = f"{args.topic} — {channel.name}"
            else:
                title_overlay = None

            quality_profile = args.quality_profile or (
                "release" if visual_provider_name == "nano_banana" else "draft"
            )
            project_id = produce_video(
                store,
                settings,
                channel,
                args.topic,
                args.duration_seconds,
                music_provider,
                image,
                visual_provider=visual_provider,
                video_size=video_size,
                title_overlay=title_overlay,
                warm_grade=args.warm_grade or visual_provider_name == "nano_banana",
                quality_profile=quality_profile,
            )
            print(project_id)
        elif args.command == "review":
            store.record_review(args.project_id, args.decision, args.note)
            print(json.dumps(store.get_review(args.project_id), indent=2))
        elif args.command == "list":
            status_filter = ProjectStatus(args.status) if args.status else None
            projects = store.list_projects(status_filter, limit=args.limit)
            print(json.dumps([p.model_dump(mode="json") for p in projects], indent=2, ensure_ascii=False))
        elif args.command == "recover":
            recovered = store.recover_stale_projects()
            print(json.dumps({"recovered": [str(pid) for pid in recovered]}, indent=2))
        else:
            project = store.get(args.project_id)
            if project is None:
                logger.error("project_not_found", extra={"context": {"project_id": str(args.project_id)}})
                return 1
            output = project.model_dump(mode="json")
            creative_review = store.get_review(args.project_id)
            if creative_review is not None:
                output["creative_review"] = creative_review
            provenance_rows = store.get_provenance(args.project_id)
            if provenance_rows:
                output["provenance"] = provenance_rows
            print(json.dumps(output, indent=2, ensure_ascii=False))
    except ProductionError:
        return 1
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        logger.error("command_failed", extra={"context": {"command": args.command, "error": redact_secrets(str(exc))}})
        return 1
    except KeyboardInterrupt:
        logger.warning("command_interrupted", extra={"context": {"command": args.command}})
        return 130
    return 0

