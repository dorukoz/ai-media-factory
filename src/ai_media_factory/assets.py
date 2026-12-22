import hashlib
import json
from pathlib import Path

from pydantic import BaseModel

from .models import NonEmptyText


class AssetInput(BaseModel):
    path: Path
    license: NonEmptyText
    source: NonEmptyText
    credit: str = ""


class AssetProvenance(BaseModel):
    role: str
    source: str
    license: str
    credit: str
    sha256: str
    file: str
    placeholder: bool = False
    provider: str | None = None
    model: str | None = None
    prompt: str | None = None
    seed: int | None = None
    reference_file: str | None = None
    reference_sha256: str | None = None
    interaction_id: str | None = None
    disclosure_note: str | None = None


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def provenance(
    path: Path,
    role: str,
    *,
    source: str,
    license: str,
    credit: str,
    placeholder: bool = False,
    provider: str | None = None,
    model: str | None = None,
    prompt: str | None = None,
    seed: int | None = None,
    reference_file: str | None = None,
    reference_sha256: str | None = None,
    interaction_id: str | None = None,
    disclosure_note: str | None = None,
) -> AssetProvenance:
    return AssetProvenance(
        role=role,
        source=source,
        license=license,
        credit=credit,
        sha256=file_digest(path),
        file=path.name,
        placeholder=placeholder,
        provider=provider,
        model=model,
        prompt=prompt,
        seed=seed,
        reference_file=reference_file,
        reference_sha256=reference_sha256,
        interaction_id=interaction_id,
        disclosure_note=disclosure_note,
    )


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".partial.json")
    try:
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

