"""CLI entrypoint: main(argv) is registered by the application's command dispatcher."""

import argparse
import csv
import json
import platform as host_platform
import shutil
import sqlite3
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psutil

from frameflow.domain.enums import JobKind

from .items import ACCEPTANCE_ITEMS
from .metrics import (
    annotate_thresholds,
    batch_metrics,
    dir_size_bytes,
    find_sidecar_pids,
    open_read_only,
    sample_process_tree,
)
from .report import check_report, parse_report, render_report_skeleton
from .stages import job_dump, latest_batch_id, wait_for_stage


def _write(path: Path | None, value: str, *, overwrite: bool = False) -> None:
    if path is None:
        print(value)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w" if overwrite else "x", encoding="utf-8") as file:
            file.write(value + "\n")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _positive_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return value


def _nonnegative_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def _validate_baseline(value: object, *, app_data: Path, project_root: Path) -> Mapping[str, Any]:
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("Baseline must be a schema-version-1 object")
    _positive_int(value.get("recorded_at_ms"), "baseline.recorded_at_ms")
    if value.get("platform") not in {"mac", "windows", "other"}:
        raise ValueError("baseline.platform is invalid")
    _positive_int(value.get("installed_ram_bytes"), "baseline.installed_ram_bytes")
    dirs = value.get("directories")
    if not isinstance(dirs, dict) or set(dirs) != {"app_data", "project", "models"}:
        raise ValueError("baseline.directories must contain app_data, project and models")
    expected = {"app_data": app_data.resolve(), "project": project_root.resolve()}
    for name, record in dirs.items():
        if not isinstance(record, dict):
            raise ValueError(f"baseline.directories.{name} must be an object")  # noqa: TRY004
        raw_path = record.get("path")
        if not isinstance(raw_path, str) or not Path(raw_path).is_absolute():
            raise ValueError(f"baseline.directories.{name}.path must be absolute")
        path = Path(raw_path).resolve()
        if name in expected and path != expected[name]:
            raise ValueError(f"baseline {name} path does not match selected database")
        if not path.is_dir():
            raise ValueError(f"baseline {name} directory is missing")
        _nonnegative_int(record.get("size_bytes"), f"baseline.directories.{name}.size_bytes")
        _nonnegative_int(record.get("free_bytes"), f"baseline.directories.{name}.free_bytes")
    return value


def _validate_summary(
    value: object, *, path: Path, batch_id: str, baseline_recorded_at: int
) -> Mapping[str, Any]:
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != 1
        or value.get("batch_id") != batch_id
    ):
        raise ValueError(f"RSS summary {path} is not a schema-version-1 observation of this batch")
    _positive_int(value.get("root_pid"), f"{path}.root_pid")
    started = _positive_int(value.get("started_at_ms"), f"{path}.started_at_ms")
    finished = _positive_int(value.get("finished_at_ms"), f"{path}.finished_at_ms")
    if (
        finished < started
        or started < baseline_recorded_at
        or finished > time.time_ns() // 1_000_000
    ):
        raise ValueError(f"RSS summary {path} has invalid observation timestamps")
    _positive_int(value.get("sample_count"), f"{path}.sample_count")
    for key in ("peak_tree_rss_bytes", "peak_system_used_bytes", "min_free_disk_bytes"):
        _nonnegative_int(value.get(key), f"{path}.{key}")
    csv_value = value.get("csv_path")
    if not isinstance(csv_value, str):
        raise ValueError(f"RSS summary {path}.csv_path is missing")  # noqa: TRY004
    csv_path = Path(csv_value)
    if not csv_path.is_absolute():
        csv_path = path.parent / csv_path
    if csv_path.resolve().parent != path.resolve().parent or not csv_path.resolve().is_file():
        raise ValueError(f"RSS summary {path}.csv_path must be an existing file beside its summary")
    return value


def baseline(app_data: Path, project_root: Path, models_dir: Path) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "recorded_at_ms": time.time_ns() // 1_000_000,
        "platform": "mac"
        if host_platform.system() == "Darwin"
        else "windows"
        if host_platform.system() == "Windows"
        else "other",
        "installed_ram_bytes": psutil.virtual_memory().total,
        "directories": {
            name: {
                "path": str(path.resolve()),
                "size_bytes": dir_size_bytes(path),
                "free_bytes": shutil.disk_usage(path).free,
            }
            for name, path in (
                ("app_data", app_data),
                ("project", project_root),
                ("models", models_dir),
            )
        },
    }


def sample_batch(
    *,
    app_data: Path,
    batch_id: str,
    out: Path,
    interval: float = 1,
    pid: int | None = None,
    overwrite: bool = False,
    idle_s: float = 60,
) -> dict[str, Any]:
    if interval <= 0 or idle_s < 0:
        raise ValueError("Sampling interval must be positive and idle period non-negative")
    summary_path = out.with_name(out.stem + "-summary.json")
    if not overwrite and (out.exists() or summary_path.exists()):
        raise FileExistsError("Evidence already exists; choose a new output or --overwrite")
    pids = [pid] if pid is not None else find_sidecar_pids()
    if len(pids) != 1:
        raise ValueError("Expected exactly one sidecar; supply --pid to select it")
    conn = open_read_only(app_data)
    try:
        batch = conn.execute("SELECT project_id FROM batches WHERE id=?", (batch_id,)).fetchone()
        if batch is None:
            raise ValueError("Batch not found")
        project = conn.execute("SELECT root_path FROM projects WHERE id=?", (batch[0],)).fetchone()
        assert project is not None
        disk_paths = (app_data, Path(project[0]))
        summary: dict[str, Any] = {
            "schema_version": 1,
            "batch_id": batch_id,
            "root_pid": pids[0],
            "csv_path": str(out.resolve()),
            "started_at_ms": time.time_ns() // 1_000_000,
            "finished_at_ms": None,
            "peak_tree_rss_bytes": 0,
            "peak_system_used_bytes": 0,
            "min_free_disk_bytes": None,
            "sample_count": 0,
            "idle_s": idle_s,
        }
        idle_since: float | None = None
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w" if overwrite else "x", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(
                ("t_ms", "pids", "tree_rss_bytes", "system_used_bytes", "min_free_disk_bytes")
            )
            while True:
                sample = sample_process_tree(pids[0])
                free = min(shutil.disk_usage(path).free for path in disk_paths)
                writer.writerow(
                    (
                        sample.t_ms,
                        ";".join(map(str, sample.pids)),
                        sample.tree_rss_bytes,
                        sample.system_used_bytes,
                        free,
                    )
                )
                file.flush()
                summary["peak_tree_rss_bytes"] = max(
                    summary["peak_tree_rss_bytes"], sample.tree_rss_bytes
                )
                summary["peak_system_used_bytes"] = max(
                    summary["peak_system_used_bytes"], sample.system_used_bytes
                )
                summary["min_free_disk_bytes"] = (
                    free
                    if summary["min_free_disk_bytes"] is None
                    else min(summary["min_free_disk_bytes"], free)
                )
                summary["sample_count"] += 1
                active = conn.execute(
                    "SELECT 1 FROM jobs j JOIN source_videos s ON s.id=j.source_video_id WHERE s.batch_id=? AND j.state IN ('queued','running') LIMIT 1",
                    (batch_id,),
                ).fetchone()
                now = time.monotonic()
                idle_since = None if active else now if idle_since is None else idle_since
                if idle_since is not None and now - idle_since >= idle_s:
                    break
                time.sleep(interval)
        summary["finished_at_ms"] = time.time_ns() // 1_000_000
        _write(summary_path, _json(summary), overwrite=overwrite)
        return summary
    finally:
        conn.close()


def batch_report(
    *, app_data: Path, batch_id: str, baseline_path: Path, rss_paths: list[Path]
) -> str:
    conn = open_read_only(app_data)
    try:
        batch_row = conn.execute(
            "SELECT project_id FROM batches WHERE id=?", (batch_id,)
        ).fetchone()
        if batch_row is None:
            raise ValueError("Batch not found")
        project_row = conn.execute(
            "SELECT root_path FROM projects WHERE id=?", (batch_row[0],)
        ).fetchone()
        if project_row is None:
            raise ValueError("Batch project not found")
        base = _validate_baseline(
            json.loads(baseline_path.read_text(encoding="utf-8")),
            app_data=app_data,
            project_root=Path(project_row[0]),
        )
        if not rss_paths:
            raise ValueError("At least one RSS summary is required")
        summaries = [
            _validate_summary(
                json.loads(path.read_text(encoding="utf-8")),
                path=path,
                batch_id=batch_id,
                baseline_recorded_at=int(base["recorded_at_ms"]),
            )
            for path in rss_paths
        ]
        metrics = batch_metrics(conn, batch_id)
        duration = (
            conn.execute(
                "SELECT SUM(duration_ms) FROM source_videos WHERE batch_id=?", (batch_id,)
            ).fetchone()[0]
            or 0
        )
        modes = {
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT e.mode FROM source_videos s JOIN extractions e ON e.id=s.active_extraction_id WHERE s.batch_id=?",
                (batch_id,),
            )
        }
    finally:
        conn.close()
    times = dict(metrics.per_kind_ms)
    if len(modes) == 1 and next(iter(modes)) in {"asr", "ocr"} and "extract" in times:
        times[next(iter(modes))] = times["extract"]
    peak = max(s["peak_tree_rss_bytes"] for s in summaries)
    peak_system = max(s["peak_system_used_bytes"] for s in summaries)
    free = min(s["min_free_disk_bytes"] for s in summaries)
    annotations = annotate_thresholds(
        platform=base["platform"],
        peak_tree_rss_bytes=peak,
        installed_ram_bytes=base["installed_ram_bytes"],
        min_free_disk_bytes=free,
        source_duration_ms=duration,
        per_kind_ms=times,
    )
    lines = [
        f"# Measured batch {batch_id}",
        "",
        "These are measurements and threshold annotations, not quality or release approval.",
        "",
        f"Baseline: `{baseline_path}`",
        "RSS provenance:",
        *[
            f"- `{path}` ({s['started_at_ms']}–{s['finished_at_ms']})"
            for path, s in zip(rss_paths, summaries, strict=True)
        ],
        "",
        "| Source | Classification | Furthest completed | Stopped at | Review cues | Reasons |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for outcome in metrics.outcomes:
        lines.append(
            f"| {outcome.source_id} | {outcome.classification} | {outcome.furthest_completed_kind or '-'} | {outcome.stopped_at or '-'} | {outcome.needs_review_segments} | {', '.join(outcome.reasons) or '-'} |"
        )
    lines.extend(
        [
            "",
            f"Wall time ms: {metrics.wall_time_ms if metrics.wall_time_ms is not None else 'not measured (incomplete or no timestamps)'}",
            f"Per-kind ms: `{json.dumps(metrics.per_kind_ms)}`",
            f"Peak process-tree RSS bytes: {peak}",
            f"Peak system-used bytes: {peak_system}",
            f"Minimum free disk bytes: {free}",
            "",
            "| Directory | Baseline bytes | Current bytes | Growth bytes |",
            "| --- | --- | --- | --- |",
        ]
    )
    for name, record in base["directories"].items():
        current = dir_size_bytes(Path(record["path"]))
        lines.append(
            f"| {name} | {record['size_bytes']} | {current} | {current - record['size_bytes']} |"
        )
    lines.extend(
        [
            "",
            "| Threshold | Annotation |",
            "| --- | --- |",
            *[f"| {name} | {value} |" for name, value in annotations.items()],
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frameflow acceptance")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("items")
    skeleton = commands.add_parser("skeleton")
    skeleton.add_argument("--out", type=Path)
    check = commands.add_parser("check")
    check.add_argument("report", type=Path)
    check.add_argument("--evidence-root", type=Path)
    for name in ("baseline", "latest-batch", "sample", "batch-report", "wait-stage", "job-dump"):
        command = commands.add_parser(name)
        command.add_argument("--app-data", type=Path, required=True)
        if name == "baseline":
            command.add_argument("--project-root", type=Path, required=True)
            command.add_argument("--models-dir", type=Path, required=True)
        if name in {"sample", "batch-report"}:
            command.add_argument("--batch-id", required=True)
        if name == "sample":
            command.add_argument("--interval", type=float, default=1)
            command.add_argument("--pid", type=int)
        if name == "batch-report":
            command.add_argument("--baseline", type=Path, required=True)
            command.add_argument("--rss", type=Path, required=True, action="append")
        if name in {"wait-stage", "job-dump"}:
            command.add_argument("--source-id", required=name == "job-dump")
        if name == "wait-stage":
            command.add_argument("--kind", choices=[kind.value for kind in JobKind], required=True)
            command.add_argument("--settle", type=float, default=10)
            command.add_argument("--timeout", type=float, default=1800)
        if name in {"baseline", "sample", "batch-report"}:
            command.add_argument("--out", type=Path, required=True)
            command.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "items":
            print(
                _json(
                    [
                        {
                            "id": item.id,
                            "title": item.title,
                            "canonical_ref": item.canonical_ref,
                            "platforms": item.platforms,
                            "performer": {str(k): str(v) for k, v in item.performer.items()},
                        }
                        for item in ACCEPTANCE_ITEMS
                    ]
                )
            )
        elif args.command == "skeleton":
            _write(args.out, render_report_skeleton(ACCEPTANCE_ITEMS))
        elif args.command == "check":
            problems = check_report(
                parse_report(args.report.read_text()),
                ACCEPTANCE_ITEMS,
                evidence_root=args.evidence_root,
            )
            print("\n".join(problems) if problems else "0 problems")
            return int(bool(problems))
        elif args.command == "baseline":
            _write(
                args.out,
                _json(baseline(args.app_data, args.project_root, args.models_dir)),
                overwrite=args.overwrite,
            )
        elif args.command == "sample":
            print(
                _json(
                    sample_batch(
                        app_data=args.app_data,
                        batch_id=args.batch_id,
                        out=args.out,
                        interval=args.interval,
                        pid=args.pid,
                        overwrite=args.overwrite,
                    )
                )
            )
        elif args.command == "batch-report":
            _write(
                args.out,
                batch_report(
                    app_data=args.app_data,
                    batch_id=args.batch_id,
                    baseline_path=args.baseline,
                    rss_paths=args.rss,
                ),
                overwrite=args.overwrite,
            )
        elif args.command == "wait-stage":
            print(
                _json(
                    wait_for_stage(
                        args.app_data,
                        kind=JobKind(args.kind),
                        source_id=args.source_id,
                        settle_s=args.settle,
                        timeout_s=args.timeout,
                    ).model_dump(mode="json")
                )
            )
        else:
            conn = open_read_only(args.app_data)
            try:
                if args.command == "latest-batch":
                    print(latest_batch_id(conn) or "")
                else:
                    print(_json(job_dump(conn, args.source_id)))
            finally:
                conn.close()
        return 0
    except TimeoutError as exc:
        print(_json({"error": str(exc)}))
        return 2
    except (ValueError, OSError, sqlite3.Error, psutil.Error) as exc:
        print(_json({"error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
