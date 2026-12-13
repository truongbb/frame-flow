"""Read-only batch and process observations, with no quality/pass inference."""

import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

import psutil

from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.rows import decode
from frameflow.domain.source import SourceVideo
from frameflow.services.source_view import compute_source_review


def open_read_only(app_data_dir: Path) -> sqlite3.Connection:
    path = (app_data_dir / "frameflow.db").resolve(strict=True)
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def find_sidecar_pids() -> list[int]:
    result: list[int] = []
    for process in psutil.process_iter(["pid", "exe", "cmdline"]):
        try:
            exe = Path(process.exe()).stem
            if exe == "frameflow-sidecar" or "frameflow.sidecar" in process.cmdline():
                result.append(process.pid)
        except (psutil.Error, OSError):
            continue
    return sorted(result)


@dataclass(frozen=True)
class RssSample:
    t_ms: int
    pids: tuple[int, ...]
    tree_rss_bytes: int
    system_used_bytes: int


def sample_process_tree(root_pid: int) -> RssSample:
    root = psutil.Process(root_pid)
    processes = [root, *root.children(recursive=True)]
    pids: list[int] = []
    rss = 0
    for process in processes:
        try:
            rss += process.memory_info().rss
            pids.append(process.pid)
        except psutil.NoSuchProcess:
            continue
    return RssSample(time.time_ns() // 1_000_000, tuple(sorted(set(pids))), rss, psutil.virtual_memory().used)


def dir_size_bytes(path: Path) -> int:
    if not path.is_dir():
        raise ValueError(f"Directory does not exist: {path}")
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


@dataclass(frozen=True)
class SourceOutcome:
    source_id: str
    classification: Literal["ready", "needs_attention", "failed", "incomplete"]
    furthest_completed_kind: str | None
    stopped_at: tuple[str, str, str | None] | None
    needs_review_segments: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class BatchMetrics:
    batch_id: str
    source_count: int
    wall_time_ms: int | None
    per_kind_ms: Mapping[str, int]
    outcomes: tuple[SourceOutcome, ...]
    incomplete: bool


def _ms(timestamp: str) -> int:
    return int(datetime.fromisoformat(timestamp).timestamp() * 1000)


def batch_metrics(conn: sqlite3.Connection, batch_id: str) -> BatchMetrics:
    batch = conn.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Batch not found")
    # One SQLite snapshot prevents a mixed frontier/reason/duration observation.
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN")
    try:
        sources = [decode(SourceVideo, row) for row in conn.execute("SELECT * FROM source_videos WHERE batch_id=? ORDER BY rowid", (batch_id,))]
        outcomes: list[SourceOutcome] = []
        times: dict[str, int] = {}
        end_times: list[int] = []
        for source in sources:
            assert source is not None
            review = compute_source_review(conn, source)
            jobs = list_jobs(conn, source_video_id=source.id)
            frontier = next((job for job in jobs if job.id == review.job_id), None)
            # Walk backwards from the helper's selected frontier, never independently
            # choose an old chain or derive review reasons a second time.
            chain = []
            seen: set[str] = set()
            cursor = frontier
            while cursor is not None and cursor.id not in seen:
                seen.add(cursor.id)
                chain.append(cursor)
                cursor = next((job for job in jobs if job.next_job_id == cursor.id), None)
            completed = next((job.kind for job in chain if job.state == "completed"), None)
            count = conn.execute("SELECT COUNT(*) FROM segments WHERE extraction_id=? AND deleted_at IS NULL AND review_status='needs_review'", (source.active_extraction_id,)).fetchone()[0]
            classification = "incomplete" if review.state in {"pending", "processing"} else review.state
            outcomes.append(SourceOutcome(source.id, cast(Literal["ready", "needs_attention", "failed", "incomplete"], classification), str(completed) if completed else None, (str(frontier.kind), str(frontier.state), frontier.error_code) if frontier else None, count, tuple(review.reasons)))
            for job in jobs:
                if job.started_at and job.finished_at:
                    times[str(job.kind)] = times.get(str(job.kind), 0) + max(0, _ms(job.finished_at) - _ms(job.started_at))
                end = job.finished_at or (job.updated_at if job.state == "waiting_review" else None)
                if end:
                    end_times.append(_ms(end))
        incomplete = any(outcome.classification == "incomplete" for outcome in outcomes) or not outcomes
        wall_time = max(0, max(end_times) - _ms(batch["started_at"])) if not incomplete and end_times and batch["started_at"] else None
        return BatchMetrics(batch_id, len(outcomes), wall_time, times, tuple(outcomes), incomplete)
    finally:
        if own_transaction:
            conn.execute("ROLLBACK")


def annotate_thresholds(*, platform: str, peak_tree_rss_bytes: int, installed_ram_bytes: int, min_free_disk_bytes: int, source_duration_ms: int, per_kind_ms: Mapping[str, int]) -> dict[str, Literal["within", "exceeds", "not measured"]]:
    def compare(value: int | None, limit: float) -> Literal["within", "exceeds", "not measured"]:
        return "not measured" if value is None or value < 0 or limit <= 0 else "within" if value <= limit else "exceeds"

    memory_limit = 8 * 1024**3 if platform == "mac" else installed_ram_bytes * 0.6 if platform == "windows" else 0
    render_values = [per_kind_ms[key] for key in ("render", "preview_render") if key in per_kind_ms]
    asr_ms = per_kind_ms.get("asr", per_kind_ms.get("extract"))
    return {"peak_memory": compare(peak_tree_rss_bytes, memory_limit), "free_disk": "not measured" if min_free_disk_bytes < 0 else "within" if min_free_disk_bytes >= 20 * 1024**3 else "exceeds", "asr_speed": compare(asr_ms, source_duration_ms * 2), "ocr_speed": compare(per_kind_ms.get("ocr"), source_duration_ms * 3), "render_speed": compare(sum(render_values) if render_values else None, source_duration_ms * 2)}
