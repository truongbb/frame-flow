"""Parent-owned loopback process: token only in inherited environment."""

import json
import os
import socket
import sys
import threading

import uvicorn

from frameflow.api.app import create_app
from frameflow.api.version import API_VERSION
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.errors import ConfigInvalid, SchemaTooNew
from frameflow.logging.redaction import configure_logging, register_secret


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
    try:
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

    def watchdog() -> None:
        try:
            sys.stdin.buffer.read()
        except OSError:
            pass
        server.should_exit = True
        if not finished.wait(10):
            os._exit(0)

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.run(sockets=[sock])
    finally:
        finished.set()
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
