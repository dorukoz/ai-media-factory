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
from .logging_setup import configure_logging
from .models import ReviewStatus
from .music import SOUNDFONT_NAME, ImportMusicProvider, LocalMIDIMusicProvider
from .pipeline import ProductionError, produce_project
from .production import produce_video
from .rendering import render_video
from .storage import ProjectStore

logger = logging.getLogger(__name__)
DEFAULT_CHANNEL = Path("channels/bosphorus-sessions.json")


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
    production = commands.add_parser("produce-video", help="Produce and verify a full local instrumental video")
    production.add_argument("--topic", default="Rainy evening on the Bosphorus")
    production.add_argument("--duration-seconds", type=int, help="Override the channel's duration")
    production.add_argument("--channel-config", type=Path, default=DEFAULT_CHANNEL)
    production.add_argument("--seed", type=int, default=42, help="Seed for the MIDI arrangement")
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
            audio = _asset_input(args, "music")
            image = _asset_input(args, "image")
            if audio:
                if any((args.soundfont, args.soundfont_license, args.soundfont_source, args.soundfont_credit)):
                    raise ValueError("SoundFont options apply to locally composed MIDI audio.")
                provider = ImportMusicProvider(audio)
            else:
                soundfont = _asset_input(args, "soundfont")
                provider = LocalMIDIMusicProvider(
                    soundfont or settings.database_path.parent / "assets" / SOUNDFONT_NAME,
                    settings.fluidsynth_binary, args.seed,
                )
            project_id = produce_video(
                store, settings, load_channel(args.channel_config), args.topic, args.duration_seconds, provider, image,
            )
            print(project_id)
        elif args.command == "review":
            store.record_review(args.project_id, args.decision, args.note)
            print(json.dumps(store.get_review(args.project_id), indent=2))
        else:
            project = store.get(args.project_id)
            if project is None:
                logger.error("project_not_found", extra={"context": {"project_id": str(args.project_id)}})
                return 1
            output = project.model_dump(mode="json")
            creative_review = store.get_review(args.project_id)
            if creative_review is not None:
                output["creative_review"] = creative_review
            print(json.dumps(output, indent=2, ensure_ascii=False))
    except ProductionError:
        return 1
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        logger.error("command_failed", extra={"context": {"command": args.command, "error": str(exc)}})
        return 1
    except KeyboardInterrupt:
        logger.warning("command_interrupted", extra={"context": {"command": args.command}})
        return 130
    return 0

