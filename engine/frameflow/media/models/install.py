"""Explicit, verified model installation into immutable generations.

Files are downloaded and verified in a same-volume staging directory, the manifest is
written last, the directory is moved into a new never-reused generation, and only then
is the SQL activation pointer switched behind the attempt fence. A crash or cancel at
any point leaves the previous active generation usable.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import httpx

from frameflow.api.capabilities import ModelState
from frameflow.db.connection import Transaction
from frameflow.db.repositories.jobs import check_attempt_fence
from frameflow.domain.hashing import sha256_bytes, sha256_file
from frameflow.domain.time import format_utc
from frameflow.domain.types import new_id
from frameflow.errors import ModelChecksumMismatch, ModelDiskSpaceLow, ModelDownloadFailed
from frameflow.jobs.handlers import CancelToken, JobContext
from frameflow.media.models.catalog import ModelSpec
from frameflow.media.models.registry import MANIFEST, ModelRegistry, _pointer
from frameflow.security.paths import normalize_rel_path

CHUNK = 1024 * 1024
GIB = 1024**3

FreeBytes = Callable[[Path], int]


def free_disk_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def _nearest_existing(path: Path) -> Path:
    current = Path(path)
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def check_install_space(
    spec: ModelSpec,
    staging_dir: Path,
    free_bytes: FreeBytes | None = None,
    *,
    include_extra: bool = True,
) -> None:
    """Refuse before any download or library install if the volume cannot hold the model.

    Needs model size + (optionally) `extra_disk_bytes` + 1 GiB free on the nearest existing
    ancestor of `staging_dir`. Creates nothing.
    """
    need = spec.size_bytes + (spec.extra_disk_bytes if include_extra else 0) + GIB
    free = (free_bytes or free_disk_bytes)(_nearest_existing(staging_dir))
    if free < need:
        raise ModelDiskSpaceLow(spec.model_id, need_bytes=need, free_bytes=free)


class Downloader(Protocol):
    def fetch(
        self,
        url: str,
        dest: Path,
        *,
        expected_size: int,
        cancel: CancelToken,
        progress: Callable[[int], None],
    ) -> None: ...


class HttpsDownloader:
    """The only network code in M3; used only by the model_install handler."""

    MAX_REDIRECTS = 5

    def __init__(self, client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(
            follow_redirects=False, timeout=httpx.Timeout(30.0, connect=30.0)
        )

    def fetch(
        self,
        url: str,
        dest: Path,
        *,
        expected_size: int,
        cancel: CancelToken,
        progress: Callable[[int], None],
    ) -> None:
        current = url
        for _ in range(self.MAX_REDIRECTS + 1):
            if urlsplit(current).scheme != "https":
                raise ModelDownloadFailed("Models are downloaded only over HTTPS")
            try:
                response = self.client.send(self.client.build_request("GET", current), stream=True)
            except httpx.HTTPError as exc:
                raise ModelDownloadFailed("The model server could not be reached") from exc
            if response.is_redirect:
                location = response.headers.get("location", "")
                response.close()
                current = urljoin(current, location)
                continue
            try:
                if not 200 <= response.status_code < 300:
                    raise ModelDownloadFailed(
                        f"The model server returned HTTP {response.status_code}"
                    )
                total = 0
                with open(dest, "xb") as out:
                    for chunk in response.iter_bytes(CHUNK):
                        cancel.raise_if_cancelled()
                        total += len(chunk)
                        if total > expected_size:
                            raise ModelDownloadFailed("The model file is larger than expected")
                        out.write(chunk)
                        progress(len(chunk))
            except httpx.HTTPError as exc:
                raise ModelDownloadFailed("The model download was interrupted") from exc
            finally:
                response.close()
            return
        raise ModelDownloadFailed("Too many redirects")


@dataclass(frozen=True)
class PreparedModelInstall:
    model_id: str
    version: str
    generation_rel_path: str
    manifest_sha256: str
    installed_at: str


def _manifest(spec: ModelSpec, installed_at: str) -> bytes:
    return json.dumps(
        {
            "model_id": spec.model_id,
            "version": spec.version,
            "files": [
                {"rel_path": f.rel_path, "sha256": f.sha256, "size_bytes": f.size_bytes}
                for f in spec.files
            ],
            "installed_at": installed_at,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def prepare_model_install(
    registry: ModelRegistry,
    model_id: str,
    *,
    downloader: Downloader,
    staging_dir: Path,
    cancel: CancelToken,
    progress: Callable[[float], None],
    free_bytes: FreeBytes | None = None,
) -> PreparedModelInstall:
    spec = registry.get_spec(model_id)
    # With a runtime, the handler already checked model + extra before the library install;
    # the runtime allowance is now spent, so only the model itself must still fit.
    check_install_space(spec, staging_dir, free_bytes, include_extra=spec.runtime is None)
    stage = Path(staging_dir) / model_id
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    try:
        done = 0
        total = max(1, spec.size_bytes)

        def advance(n: int) -> None:
            nonlocal done
            done += n
            progress(min(1.0, done / total))

        for f in spec.files:
            target = stage.joinpath(*normalize_rel_path(f.rel_path).split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            downloader.fetch(
                f.url, target, expected_size=f.size_bytes, cancel=cancel, progress=advance
            )
            if target.stat().st_size != f.size_bytes or sha256_file(target) != f.sha256:
                raise ModelChecksumMismatch()
        installed_at = format_utc(registry.db.clock.now())
        manifest = _manifest(spec, installed_at)
        with open(stage / MANIFEST, "xb") as out:
            out.write(manifest)
            out.flush()
            os.fsync(out.fileno())
        cancel.raise_if_cancelled()
        rel = f"{model_id}/generations/{new_id()}"
        generation = registry.generation_dir(rel)
        generation.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage, generation)  # new, never-reused directory on the same volume
        progress(1.0)
        return PreparedModelInstall(
            model_id, spec.version, rel, sha256_bytes(manifest), installed_at
        )
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def activate_model_install(
    tx: Transaction,
    prepared: PreparedModelInstall,
    *,
    job_id: str,
    attempt_id: str,
    input_snapshot_hash: str,
) -> None:
    """SQL only: fence, then switch the active-generation pointer."""
    check_attempt_fence(
        tx.conn, job_id=job_id, attempt_id=attempt_id, input_snapshot_hash=input_snapshot_hash
    )
    tx.conn.execute(
        "INSERT INTO model_activations(model_id,version,generation_rel_path,manifest_sha256,"
        "installed_at,activated_by_attempt_id) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(model_id) DO UPDATE SET version=excluded.version,"
        "generation_rel_path=excluded.generation_rel_path,"
        "manifest_sha256=excluded.manifest_sha256,installed_at=excluded.installed_at,"
        "activated_by_attempt_id=excluded.activated_by_attempt_id",
        (
            prepared.model_id,
            prepared.version,
            prepared.generation_rel_path,
            prepared.manifest_sha256,
            prepared.installed_at,
            attempt_id,
        ),
    )


def install_model(
    registry: ModelRegistry,
    model_id: str,
    *,
    ctx: JobContext,
    downloader: Downloader,
    staging_dir: Path,
    cancel: CancelToken,
    progress: Callable[[float], None],
    free_bytes: FreeBytes | None = None,
) -> ModelState:
    # Crash after activation: the pointer already names this attempt -> idempotent success.
    row = _pointer(registry.db.connection(), model_id)
    if (
        row is not None
        and row["activated_by_attempt_id"] == ctx.attempt.id
        and registry.state(model_id).status == "installed"
    ):
        return registry.state(model_id)
    prepared = prepare_model_install(
        registry,
        model_id,
        downloader=downloader,
        staging_dir=staging_dir,
        cancel=cancel,
        progress=progress,
        free_bytes=free_bytes,
    )
    cancel.raise_if_cancelled()
    with ctx.db.transaction() as tx:
        activate_model_install(
            tx,
            prepared,
            job_id=ctx.job.id,
            attempt_id=ctx.attempt.id,
            input_snapshot_hash=ctx.job.input_snapshot_hash,
        )
    return registry.state(model_id)
