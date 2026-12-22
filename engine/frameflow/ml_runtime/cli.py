"""`frameflow ml-runtime install|status`: the same install transaction as the job, for CI and support."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from frameflow.domain.time import format_utc
from frameflow.errors import FrameFlowError
from frameflow.ml_runtime import loader
from frameflow.ml_runtime.handler import bundled_uv, default_signer, loaded_bundle
from frameflow.ml_runtime.install import install_runtime


def _run(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, env=env, capture_output=True, check=False)


def ml_runtime_command(action: str) -> int:
    if action == "status":
        result = loader.LOAD_RESULT
        print(json.dumps({"state": result.state, "reason": result.reason}))
        return 0 if result.state in ("loaded", "not_needed") else 1
    provided = loaded_bundle()
    if provided is None:
        print(json.dumps({"error": "This build does not need the local processing libraries"}))
        return 1
    bundle, store = provided
    try:
        pointer = install_runtime(
            bundle,
            store,
            python=Path(sys.executable),
            uv=bundled_uv(),
            run=_run,
            progress=lambda fraction, message: print(f"{fraction:.2f} {message}", file=sys.stderr),
            sign=default_signer(),
            clock=lambda: format_utc(datetime.now(UTC)),
        )
    except FrameFlowError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(pointer.model_dump_json())
    return 0
