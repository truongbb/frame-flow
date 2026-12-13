import argparse
import json
import os
import secrets
import sys
from pathlib import Path

from frameflow.api.capabilities import CapabilityProbes
from frameflow.db.connection import Database
from frameflow.db.migrate import migrate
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frameflow")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor")
    relocation = sub.add_parser("relocate-project")
    relocation.add_argument("--app-data", type=Path, required=True)
    relocation.add_argument("--project-id", required=True)
    relocation.add_argument("--new-root", type=Path, required=True)
    relocation.add_argument("--no-verify-hashes", action="store_true")
    migration = sub.add_parser("migrate")
    migration.add_argument("--app-data", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return doctor()
    if args.command == "relocate-project":
        from frameflow.services.relocate import relocate_project

        db = Database(args.app_data / "frameflow.db")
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
        except (FrameFlowError, OSError) as exc:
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
