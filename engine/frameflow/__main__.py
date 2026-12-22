import argparse
import json
import os
import secrets
import sqlite3
import sys
from pathlib import Path

from frameflow.api.capabilities import CapabilityProbes
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.errors import FrameFlowError


def _default_app_data() -> Path:
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "FrameFlow"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming"))) / "FrameFlow"
    return Path(os.environ.get("XDG_DATA_HOME", str(home / ".local" / "share"))) / "FrameFlow"


def doctor() -> int:
    """Print capabilities with diagnostics issues; exit 1 when any issue is an error."""
    from frameflow.api.context import AppContext
    from frameflow.config import SidecarSettings
    from frameflow.diagnostics import collect_issues, gather_diagnostic_inputs
    from frameflow.domain.time import SystemClock
    from frameflow.jobs.events import EventPublisher
    from frameflow.media.setup import install_media_services

    # Doctor never serves HTTP; the throwaway token only satisfies the settings contract.
    os.environ.setdefault("FRAMEFLOW_APP_DATA", str(_default_app_data()))
    os.environ["FRAMEFLOW_API_TOKEN"] = secrets.token_urlsafe(32)
    settings = SidecarSettings.from_env()
    settings.app_data_dir.mkdir(parents=True, exist_ok=True)
    clock = SystemClock()
    publisher = EventPublisher(clock)
    db = Database(settings.db_path, publisher=publisher, clock=clock)
    try:
        migrate(db)  # the same non-destructive step the sidecar runs at startup
        ctx = AppContext(settings, db, publisher, clock, CapabilityProbes())
        install_media_services(ctx)  # registers backend probes and the live model list
        ctx.probes.run(settings)
        inputs = gather_diagnostic_inputs(ctx)
        issues = collect_issues(inputs)
        base = ctx.probes.capabilities
        assert base is not None  # run() always sets it
        report = base.model_copy(
            update={
                "models": ctx.probes.live_models(),
                "models_dir": str(settings.models_path),
                "free_disk_bytes": inputs.free_disk_bytes,
                "issues": issues,
            }
        )
    finally:
        db.close()
    print(report.model_dump_json(indent=2))
    return 1 if any(i.severity == "error" for i in issues) else 0


def _validate_relocation_database(app_data: Path) -> Path:
    """Validate an existing, current app database without creating or migrating it."""
    db_path = app_data / "frameflow.db"
    if not db_path.is_file():
        raise ValueError("App data database is missing")
    uri = f"{db_path.resolve(strict=True).as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        try:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version != SCHEMA_VERSION:
                raise ValueError(
                    f"App data database schema version {version} is not supported (expected {SCHEMA_VERSION})"
                )
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("App data database is corrupt")
            # Validate the tables/columns consumed by relocation even if a foreign
            # SQLite file happens to carry the same user_version.
            conn.execute(
                "SELECT id, name, root_path, created_at, updated_at, schema_version FROM projects LIMIT 0"
            )
            conn.execute(
                "SELECT id, project_id, status, path, sha256, size_bytes FROM artifacts LIMIT 0"
            )
            conn.execute("SELECT id, project_id, state FROM jobs LIMIT 0")
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        raise ValueError("App data database is unreadable or corrupt") from exc
    return db_path


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    from frameflow.bundle_env import configure_bundle_environment

    def option_path(name: str) -> Path | None:
        for index, value in enumerate(raw):
            if value == name and index + 1 < len(raw):
                return Path(raw[index + 1])
            if value.startswith(name + "="):
                return Path(value.split("=", 1)[1])
        return None

    try:
        configure_bundle_environment(
            app_data=option_path("--app-data"), models_dir=option_path("--models-dir")
        )
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    if raw and raw[0] == "acceptance":
        from frameflow.acceptance.cli import main as acceptance_main

        return acceptance_main(raw[1:])
    if raw and raw[0] in ("run", "cleanup"):
        from frameflow.cli import cleanup_command, run_command

        return (run_command if raw[0] == "run" else cleanup_command)(raw[1:])
    parser = argparse.ArgumentParser(prog="frameflow")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor")
    sub.add_parser("acceptance", help="Read-only acceptance evidence and metrics tools")
    run_parser = sub.add_parser("run")
    run_parser.add_argument("args", nargs=argparse.REMAINDER)
    cleanup_parser = sub.add_parser("cleanup")
    cleanup_parser.add_argument("args", nargs=argparse.REMAINDER)
    relocation = sub.add_parser("relocate-project")
    relocation.add_argument("--app-data", type=Path, required=True)
    relocation.add_argument("--project-id", required=True)
    relocation.add_argument("--new-root", type=Path, required=True)
    relocation.add_argument("--no-verify-hashes", action="store_true")
    ml_runtime = sub.add_parser("ml-runtime", help="Install or check the local processing libraries")
    ml_runtime.add_argument("action", choices=("install", "status"))
    ml_runtime.add_argument("--app-data", type=Path)  # consumed by configure_bundle_environment
    migration = sub.add_parser("migrate")
    migration.add_argument("--app-data", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return doctor()
    if args.command == "ml-runtime":
        from frameflow.ml_runtime.cli import ml_runtime_command

        return ml_runtime_command(args.action)
    if args.command == "run":
        from frameflow.cli import run_command

        return run_command(args.args)
    if args.command == "cleanup":
        from frameflow.cli import cleanup_command

        return cleanup_command(args.args)
    if args.command == "relocate-project":
        from frameflow.services.relocate import relocate_project

        try:
            db_path = _validate_relocation_database(args.app_data)
        except (OSError, ValueError, sqlite3.Error) as exc:
            print(json.dumps({"error": str(exc)}))
            return 2
        db = Database(db_path)
        try:
            report = relocate_project(
                db,
                project_id=args.project_id,
                new_root=args.new_root,
                app_data_dir=args.app_data,
                verify_hashes=not args.no_verify_hashes,
            )
            print(json.dumps(report.__dict__))
            return 0 if report.updated else 1
        except (FrameFlowError, OSError, sqlite3.Error, ValueError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 2
        finally:
            db.close()
    db = Database(args.app_data / "frameflow.db")
    try:
        print(json.dumps({"schema_version": migrate(db)}))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
