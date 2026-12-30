import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from .assets import AssetProvenance
from .models import ChannelConfig, ContentProject, ProjectStatus, ReviewStatus


class ProjectStore:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY NOT NULL,
                    channel TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL CHECK (duration_seconds BETWEEN 1 AND 7200),
                    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    artifact_dir TEXT NOT NULL,
                    error TEXT
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS creative_reviews (
                    project_id TEXT PRIMARY KEY NOT NULL REFERENCES projects(id),
                    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
                    reviewed_at TEXT,
                    note TEXT
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS asset_provenance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL REFERENCES projects(id),
                    role TEXT NOT NULL,
                    file TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    provider TEXT,
                    model TEXT,
                    source TEXT NOT NULL,
                    license TEXT NOT NULL,
                    credit TEXT NOT NULL,
                    prompt TEXT,
                    seed INTEGER,
                    reference_file TEXT,
                    reference_sha256 TEXT,
                    interaction_id TEXT,
                    disclosure_note TEXT,
                    placeholder INTEGER NOT NULL DEFAULT 0,
                    recorded_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_asset_provenance_project
                ON asset_provenance(project_id)
                """
            )

    def create(self, project: ContentProject) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO projects (
                    id, channel, topic, duration_seconds, status, created_at, updated_at,
                    artifact_dir, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(project.id),
                    project.channel.model_dump_json(),
                    project.topic,
                    project.duration_seconds,
                    project.status,
                    project.created_at.isoformat(),
                    project.updated_at.isoformat(),
                    str(project.artifact_dir),
                    project.error,
                ),
            )

    def get(self, project_id: UUID) -> ContentProject | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (str(project_id),)
            ).fetchone()
        if row is None:
            return None
        values = dict(row)
        values["channel"] = ChannelConfig.model_validate_json(values["channel"])
        return ContentProject.model_validate(values)

    def start(self, project_id: UUID) -> None:
        self._transition(project_id, ProjectStatus.PENDING, ProjectStatus.RUNNING)

    def complete(self, project_id: UUID, *, creative_review: bool = False) -> None:
        self._transition(project_id, ProjectStatus.RUNNING, ProjectStatus.COMPLETED, creative_review=creative_review)

    def fail(self, project_id: UUID, error: str) -> None:
        self._transition(project_id, ProjectStatus.RUNNING, ProjectStatus.FAILED, error)

    def get_review(self, project_id: UUID) -> dict | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT status, reviewed_at, note FROM creative_reviews WHERE project_id = ?",
                (str(project_id),),
            ).fetchone()
        return dict(row) if row else None

    def record_review(self, project_id: UUID, status: ReviewStatus, note: str | None) -> None:
        if status not in (ReviewStatus.APPROVED, ReviewStatus.REJECTED):
            raise ValueError("A review decision must be approved or rejected.")
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "UPDATE creative_reviews SET status = ?, reviewed_at = ?, note = ? WHERE project_id = ?",
                (status, datetime.now(UTC).isoformat(), note, str(project_id)),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Project {project_id} has no production review record.")

    def list_projects(self, status: ProjectStatus | None = None, *, limit: int = 50) -> list[ContentProject]:
        with closing(self._connect()) as connection:
            if status is None:
                rows = connection.execute(
                    "SELECT * FROM projects ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM projects WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
        projects = []
        for row in rows:
            values = dict(row)
            values["channel"] = ChannelConfig.model_validate_json(values["channel"])
            projects.append(ContentProject.model_validate(values))
        return projects

    def recover_stale_projects(self, reason: str = "Recovered after interrupted run.") -> list[UUID]:
        """Mark leftover ``running`` projects as ``failed`` so operators can inspect or rerun."""
        now = datetime.now(UTC).isoformat()
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT id FROM projects WHERE status = ?", (ProjectStatus.RUNNING,)
            ).fetchall()
            recovered = [UUID(row["id"]) for row in rows]
            if recovered:
                connection.execute(
                    """
                    UPDATE projects SET status = ?, updated_at = ?, error = ?
                    WHERE status = ?
                    """,
                    (ProjectStatus.FAILED, now, reason, ProjectStatus.RUNNING),
                )
        return recovered

    def record_provenance(self, project_id: UUID, records: Sequence[AssetProvenance]) -> None:
        recorded_at = datetime.now(UTC).isoformat()
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM asset_provenance WHERE project_id = ?", (str(project_id),))
            connection.executemany(
                """
                INSERT INTO asset_provenance (
                    project_id, role, file, sha256, provider, model, source, license, credit,
                    prompt, seed, reference_file, reference_sha256, interaction_id,
                    disclosure_note, placeholder, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(project_id),
                        record.role,
                        record.file,
                        record.sha256,
                        record.provider,
                        record.model,
                        record.source,
                        record.license,
                        record.credit,
                        record.prompt,
                        record.seed,
                        record.reference_file,
                        record.reference_sha256,
                        record.interaction_id,
                        record.disclosure_note,
                        int(record.placeholder),
                        recorded_at,
                    )
                    for record in records
                ],
            )

    def get_provenance(self, project_id: UUID) -> list[dict]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT role, file, sha256, provider, model, source, license, credit,
                       prompt, seed, reference_file, reference_sha256, interaction_id,
                       disclosure_note, placeholder, recorded_at
                FROM asset_provenance
                WHERE project_id = ?
                ORDER BY id ASC
                """,
                (str(project_id),),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["placeholder"] = bool(item["placeholder"])
            results.append(item)
        return results

    def _transition(
        self,
        project_id: UUID,
        expected: ProjectStatus,
        status: ProjectStatus,
        error: str | None = None,
        *,
        creative_review: bool = False,
    ) -> None:
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """
                UPDATE projects SET status = ?, updated_at = ?, error = ?
                WHERE id = ? AND status = ?
                """,
                (status, datetime.now(UTC).isoformat(), error, str(project_id), expected),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Project {project_id} is missing or no longer {expected}.")
            if creative_review:
                connection.execute(
                    "INSERT INTO creative_reviews (project_id, status) VALUES (?, ?)",
                    (str(project_id), ReviewStatus.PENDING),
                )

