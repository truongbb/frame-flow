import argparse
import json
from pathlib import Path

from frameflow.api.capabilities import probe_capabilities
from frameflow.db.connection import Database
from frameflow.db.migrate import migrate


def main() -> int:
    parser = argparse.ArgumentParser(prog="frameflow")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor")
    migration = sub.add_parser("migrate")
    migration.add_argument("--app-data", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "doctor":
        print(probe_capabilities()[0].model_dump_json(indent=2))
        return 0
    db = Database(args.app_data / "frameflow.db")
    try:
        print(json.dumps({"schema_version": migrate(db)}))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
