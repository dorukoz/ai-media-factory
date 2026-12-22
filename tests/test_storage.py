from uuid import uuid4

import pytest

from ai_media_factory.models import ContentProject, ProjectStatus
from ai_media_factory.storage import ProjectStore


def test_initialize_is_idempotent_and_preserves_project(store, channel, tmp_path):
    project = ContentProject(
        id=uuid4(), channel=channel, topic="Rain on the Bosphorus",
        duration_seconds=300, artifact_dir=tmp_path,
    )
    store.create(project)
    reopened = ProjectStore(store.path)
    reopened.initialize()
    assert reopened.get(project.id) == project
    assert reopened.get(uuid4()) is None


def test_transitions_require_the_expected_status(store, channel, tmp_path):
    project = ContentProject(
        id=uuid4(), channel=channel, topic="Rain on the Bosphorus",
        duration_seconds=300, artifact_dir=tmp_path,
    )
    store.create(project)

    with pytest.raises(ValueError, match="running"):
        store.complete(project.id)
    store.start(project.id)
    assert store.get(project.id).status == ProjectStatus.RUNNING
    with pytest.raises(ValueError, match="pending"):
        store.start(project.id)
    store.complete(project.id)
    with pytest.raises(ValueError, match="running"):
        store.fail(project.id, "late failure")

    completed = store.get(project.id)
    assert completed.status == ProjectStatus.COMPLETED
    assert completed.error is None
    assert completed.updated_at >= project.created_at

