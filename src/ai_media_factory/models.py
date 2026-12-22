from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
DurationSeconds = Annotated[int, Field(strict=True, ge=1, le=7200)]


class ChannelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
    name: NonEmptyText
    genres: Annotated[tuple[NonEmptyText, ...], Field(min_length=1)]
    visual_style: Annotated[tuple[NonEmptyText, ...], Field(min_length=1)]
    target_audience: NonEmptyText
    metadata_language: NonEmptyText = "en"
    default_duration_seconds: DurationSeconds = 300
    default_upload_privacy: Literal["private"] = "private"


class ProjectStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ReviewStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ContentProject(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    channel: ChannelConfig
    topic: NonEmptyText
    duration_seconds: DurationSeconds
    status: ProjectStatus = ProjectStatus.PENDING
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    artifact_dir: Path
    error: str | None = None


class ContentPlan(BaseModel):
    title: str
    description: str
    music_brief: str
    visual_brief: str
    metadata_language: str
    upload_privacy: Literal["private"] = "private"

