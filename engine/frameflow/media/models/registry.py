"""Which model generation is active, and whether its files are intact.

Layout: ``<models_dir>/<model_id>/generations/<uuid>/<files...>`` plus ``.installed.json``.
The ``model_activations`` row is the only active-generation pointer; generations are
immutable and never renamed or deleted by an install.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from frameflow.api.capabilities import ModelState
from frameflow.db.connection import Database
from frameflow.domain.hashing import sha256_bytes, sha256_file
from frameflow.domain.types import DomainModel, RelPath, Sha256Hex
from frameflow.errors import ModelNotInstalled, NotFound
from frameflow.media.models.catalog import ModelSpec
from frameflow.security.paths import normalize_rel_path

MANIFEST = ".installed.json"


class PinnedModel(DomainModel):
    model_id: str
    backend: str
    version: str
    generation_rel_path: RelPath
    manifest_sha256: Sha256Hex
    weight_hashes: dict[str, Sha256Hex]


def _pointer(conn: sqlite3.Connection, model_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM model_activations WHERE model_id=?", (model_id,)
    ).fetchone()
    return row


def _hash_or_none(path: Path) -> str | None:
    """SHA-256 of a regular file; None when missing or unreadable (treated as corrupt)."""
    try:
        return sha256_file(path) if path.is_file() else None
    except OSError:
        return None


class ModelRegistry:
    def __init__(self, models_dir: Path, catalog: Sequence[ModelSpec], *, db: Database) -> None:
        self.models_dir = Path(models_dir)
        self.catalog = tuple(catalog)
        self.db = db

    def get_spec(self, model_id: str) -> ModelSpec:
        for spec in self.catalog:
            if spec.model_id == model_id:
                return spec
        raise NotFound("Unknown model")

    def default_model_id(self, area: str) -> str | None:
        defaults = [s for s in self.catalog if s.area == area and s.default]
        return defaults[0].model_id if defaults else None

    def generation_dir(self, rel: str) -> Path:
        return self.models_dir.joinpath(*normalize_rel_path(rel).split("/"))

    def _inspect(
        self, spec: ModelSpec, row: sqlite3.Row | None
    ) -> tuple[str, Path | None, str | None]:
        """(status, generation dir, installed_at) checking sizes, not hashes."""
        if row is None:
            return "not_installed", None, None
        directory = self.generation_dir(row["generation_rel_path"])
        try:
            manifest_bytes = (directory / MANIFEST).read_bytes()
            manifest = json.loads(manifest_bytes)
        except (OSError, ValueError):
            return "corrupt", directory, row["installed_at"]
        if (
            sha256_bytes(manifest_bytes) != row["manifest_sha256"]
            or manifest.get("model_id") != spec.model_id
            or manifest.get("version") != spec.version
            or row["version"] != spec.version
        ):
            return "corrupt", directory, row["installed_at"]
        for f in spec.files:
            path = directory.joinpath(*normalize_rel_path(f.rel_path).split("/"))
            try:
                if not path.is_file() or path.stat().st_size != f.size_bytes:
                    return "corrupt", directory, row["installed_at"]
            except OSError:
                return "corrupt", directory, row["installed_at"]
        return "installed", directory, row["installed_at"]

    def state(self, model_id: str) -> ModelState:
        spec = self.get_spec(model_id)
        status, _, installed_at = self._inspect(spec, _pointer(self.db.connection(), model_id))
        return ModelState(
            model_id=spec.model_id,
            area=spec.area,
            backend=spec.backend,
            version=spec.version,
            size_bytes=spec.size_bytes,
            license=spec.license,
            default=spec.default,
            status=status,  # type: ignore[arg-type]
            installed_at=installed_at if status == "installed" else None,
            install_job_id=None,
        )

    def list_states(self) -> list[ModelState]:
        return [self.state(spec.model_id) for spec in self.catalog]

    def require_installed(self, model_id: str) -> Path:
        spec = self.get_spec(model_id)
        status, directory, _ = self._inspect(spec, _pointer(self.db.connection(), model_id))
        if status != "installed" or directory is None:
            raise ModelNotInstalled(model_id=model_id, status=status)
        return directory

    def is_intact(self, model_id: str) -> bool:
        """Full-hash check of the active generation (slow; outside transactions)."""
        try:
            self.pin(model_id)
        except ModelNotInstalled:
            return False
        return True

    def pin(self, model_id: str) -> PinnedModel:
        """Pin the active generation with full weight hashes (computed outside any write tx)."""
        spec = self.get_spec(model_id)
        directory = self.require_installed(model_id)
        row = _pointer(self.db.connection(), model_id)
        assert row is not None
        hashes: dict[str, str] = {}
        for f in spec.files:
            path = directory.joinpath(*normalize_rel_path(f.rel_path).split("/"))
            digest = _hash_or_none(path)
            if digest != f.sha256:
                raise ModelNotInstalled(model_id=model_id, status="corrupt")
            hashes[f.rel_path] = digest
        return PinnedModel(
            model_id=model_id,
            backend=spec.backend,
            version=spec.version,
            generation_rel_path=row["generation_rel_path"],
            manifest_sha256=row["manifest_sha256"],
            weight_hashes=hashes,
        )

    def require_pinned(self, model: PinnedModel) -> Path:
        """The exact pinned generation, even if a newer one is active now."""
        directory = self.generation_dir(model.generation_rel_path)
        try:
            manifest_bytes = (directory / MANIFEST).read_bytes()
        except OSError:
            raise ModelNotInstalled(model_id=model.model_id, status="corrupt") from None
        if sha256_bytes(manifest_bytes) != model.manifest_sha256:
            raise ModelNotInstalled(model_id=model.model_id, status="corrupt")
        for rel, digest in model.weight_hashes.items():
            path = directory.joinpath(*normalize_rel_path(rel).split("/"))
            if _hash_or_none(path) != digest:
                raise ModelNotInstalled(model_id=model.model_id, status="corrupt")
        return directory
