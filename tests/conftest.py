from pathlib import Path

import pytest

from ai_media_factory.config import load_channel
from ai_media_factory.storage import ProjectStore

CHANNEL_PATH = Path(__file__).resolve().parents[1] / "channels" / "bosphorus-sessions.json"


@pytest.fixture
def channel_path():
    return CHANNEL_PATH


@pytest.fixture
def channel():
    return load_channel(CHANNEL_PATH)


@pytest.fixture
def store(tmp_path):
    store = ProjectStore(tmp_path / "data" / "projects.sqlite3")
    store.initialize()
    return store

