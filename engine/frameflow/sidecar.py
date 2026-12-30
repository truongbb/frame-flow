"""Parent-owned loopback process: token only in inherited environment."""

import json
import logging
import os
import socket
import threading
from collections.abc import Callable
from typing import IO, Protocol

import uvicorn

from frameflow.api.app import create_app
from frameflow.api.version import API_VERSION
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.errors import ConfigInvalid, SchemaTooNew
from frameflow.logging.redaction import configure_logging, register_secret
from frameflow.process_tree import terminate_descendants

# The Rust parent force-kills the sidecar EOF + 5 s at the earliest; the descendant sweep
# starts EOF + 0.5 s and needs about 3 s, so children are gone first (M8).
SWEEP_DELAY_S = 0.5
SWEEP_GRACE_S = 3.0
HARD_EXIT_AFTER_S = 10.0


class _ExitFlag(Protocol):
    should_exit: bool


def _sweep_descendants() -> None:
    terminate_descendants(grace_s=SWEEP_GRACE_S)


def detach_parent_stdin() -> IO[bytes]:
    """Move the parent's pipe to a private descriptor and leave the null device as stdin.

    The watchdog blocks in ``read()`` on that pipe for the whole session. On Windows any child
    that inherits it hangs at startup, because operations on a synchronous pipe are serialised
    (CPython bpo-34780). Engine code passes its own stdin, but libraries (pydub, torch) may not.
    """
    private = os.dup(0)  # not inheritable (PEP 446)
    null = os.open(os.devnull, os.O_RDONLY)
    try:
        os.dup2(null, 0)  # also updates the Windows standard handle that children receive
    finally:
        os.close(null)
    return os.fdopen(private, "rb")


def run_stdin_watchdog(
    stdin: IO[bytes],
    server: _ExitFlag,
    finished: threading.Event,
    *,
    sweep: Callable[[], None] = _sweep_descendants,
    sweep_delay_s: float = SWEEP_DELAY_S,
    exit_after_s: float = HARD_EXIT_AFTER_S,
    hard_exit: Callable[[int], None] = os._exit,
) -> None:
    """Parent closed stdin: stop the server and sweep children without waiting for lifespan."""
    try:
        stdin.read()
    except OSError:
        pass
    try:
        from frameflow.media.gpu_runtime import directml_engine_stopping

        directml_engine_stopping()  # a forced stop of an OCR call is not a DirectML crash
    except Exception:  # shutting down must not fail on this
        logging.getLogger(__name__).debug("DirectML guard cleanup failed", exc_info=True)
    server.should_exit = True
    sweeper = threading.Timer(sweep_delay_s, sweep)
    sweeper.daemon = True
    sweeper.start()
    if not finished.wait(exit_after_s):
        hard_exit(0)


def bind_loopback_socket(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen(128)
        sock.setblocking(False)
        return sock
    except OSError:
        sock.close()
        raise


def main() -> int:
    # Before anything can start a child: the bundled runtime installs libraries in the background.
    parent_stdin = detach_parent_stdin()
    try:
        from frameflow.bundle_env import configure_bundle_environment

        try:
            configure_bundle_environment()
        except ValueError as exc:
            raise ConfigInvalid("Invalid bundled runtime resources") from exc
        settings = SidecarSettings.from_env()
        register_secret(settings.api_token)
        configure_logging(settings.app_data_dir, settings.log_level)
        db = Database(settings.db_path)
        try:
            migrate(db)
        finally:
            db.close()
        sock = bind_loopback_socket(settings.port)
    except (ConfigInvalid, SchemaTooNew, OSError) as exc:
        code = (
            "CONFIG_INVALID"
            if isinstance(exc, ConfigInvalid)
            else "SCHEMA_TOO_NEW"
            if isinstance(exc, SchemaTooNew)
            else "SIDECAR_BIND_FAILED"
        )
        print(
            "FRAMEFLOW_ERROR "
            + json.dumps(
                {"code": code, "message": "Sidecar startup failed; check local diagnostics"}
            ),
            flush=True,
        )
        return {"CONFIG_INVALID": 5, "SCHEMA_TOO_NEW": 4, "SIDECAR_BIND_FAILED": 3}[code]
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, lifespan="on", access_log=False))
    app.state.server = server
    app.state.ready_callback = lambda: print(
        "FRAMEFLOW_READY "
        + json.dumps(
            {
                "port": sock.getsockname()[1],
                "pid": os.getpid(),
                "api_version": API_VERSION,
                "schema_version": SCHEMA_VERSION,
            }
        ),
        flush=True,
    )
    finished = threading.Event()

    threading.Thread(
        target=run_stdin_watchdog, args=(parent_stdin, server, finished), daemon=True
    ).start()
    try:
        server.run(sockets=[sock])
    finally:
        finished.set()
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
