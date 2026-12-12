import json
import sys
import tempfile
from pathlib import Path

from frameflow.api.app import create_app
from frameflow.config import SidecarSettings


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m frameflow.api.export_openapi OUTPUT.json")
    with tempfile.TemporaryDirectory(prefix="frameflow-openapi-") as directory:
        app = create_app(SidecarSettings(Path(directory), "openapi-export-" + "x" * 32, ()))
        path = Path(sys.argv[1])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(app.openapi(), ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
