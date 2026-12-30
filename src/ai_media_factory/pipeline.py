import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from .genai_client import redact_secrets
from .models import ChannelConfig, ContentPlan, ContentProject
from .providers import mock_image, mock_music, mock_plan
from .storage import ProjectStore

logger = logging.getLogger(__name__)


class ProductionError(RuntimeError):
    """A production run failed and the pipeline logged its error."""


@dataclass
class ProjectRun:
    project: ContentProject
    stage: str = "planning"


@contextmanager
def project_run(
    store: ProjectStore,
    artifacts_root: Path,
    channel: ChannelConfig,
    topic: str,
    duration_seconds: int | None,
    *,
    creative_review: bool = False,
) -> Iterator[ProjectRun]:
    project_id = uuid4()
    project = ContentProject(
        id=project_id,
        channel=channel,
        topic=topic,
        duration_seconds=channel.default_duration_seconds if duration_seconds is None else duration_seconds,
        artifact_dir=artifacts_root.resolve() / str(project_id),
    )
    store.create(project)
    store.start(project_id)
    context = {
        "project_id": str(project_id),
        "channel_id": channel.id,
        "duration_seconds": project.duration_seconds,
        "artifact_dir": str(project.artifact_dir),
    }
    logger.info("project_started", extra={"context": context})

    run = ProjectRun(project)
    try:
        project.artifact_dir.mkdir(parents=True)
        yield run
        run.stage = "completion"
        store.complete(project_id, creative_review=creative_review)
    except (Exception, KeyboardInterrupt) as exc:
        reason = redact_secrets(str(exc) or type(exc).__name__)
        failure_context = {**context, "stage": run.stage, "error": reason}
        logger.error("project_failed", extra={"context": failure_context})
        try:
            store.fail(project_id, reason)
        except Exception as store_exc:
            logger.error(
                "project_fail_record_error",
                extra={"context": {**context, "stage": run.stage, "error": redact_secrets(str(store_exc))}},
            )
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise ProductionError(reason) from exc

    logger.info("project_completed", extra={"context": context})


def produce_project(
    store: ProjectStore,
    artifacts_root: Path,
    channel: ChannelConfig,
    topic: str,
    duration_seconds: int | None,
    *,
    renderer: Callable[[Path, Path, Path, int], None],
    planner: Callable[[ContentProject], ContentPlan] = mock_plan,
    music_provider: Callable[[ContentPlan, Path], None] = mock_music,
    image_provider: Callable[[ContentPlan, Path], None] = mock_image,
) -> UUID:
    with project_run(store, artifacts_root, channel, topic, duration_seconds) as run:
        project = run.project
        plan = planner(project)
        plan_path = project.artifact_dir / "plan.json"
        plan_path.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")

        run.stage = "music"
        audio = project.artifact_dir / "audio.wav"
        music_provider(plan, audio)

        run.stage = "image"
        image = project.artifact_dir / "image.ppm"
        image_provider(plan, image)

        run.stage = "render"
        video = project.artifact_dir / "video.mp4"
        renderer(image, audio, video, project.duration_seconds)
        if video.stat().st_size == 0:
            raise RuntimeError("The renderer produced an empty video.")

    return project.id

