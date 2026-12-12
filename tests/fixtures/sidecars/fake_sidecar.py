"""Loopback-only stdlib sidecar fixture for native process lifecycle tests."""

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def run(default_mode="graceful"):
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default=default_mode)
    parser.add_argument("--api-version", type=int, default=1)
    parser.add_argument("--health-version", type=int)
    parser.add_argument("--grandchild-pid-file")
    args = parser.parse_args()
    token = os.environ.pop("FRAMEFLOW_API_TOKEN")
    marker = os.environ.get("FRAMEFLOW_TEST_ATTEMPTS")
    if marker:
        with open(marker, "a") as file:
            file.write("spawn\n")
    if args.mode == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if args.grandchild_pid_file:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        Path(args.grandchild_pid_file).write_text(str(child.pid))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def authorized(self):
            if self.headers.get("Authorization") != "Bearer " + token:
                self.send_response(401)
                self.end_headers()
                return False
            return True

        def do_GET(self):
            if not self.authorized():
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps({"api_version": args.health_version or args.api_version}).encode()
            )

        def do_POST(self):
            if not self.authorized():
                return
            self.send_response(200)
            self.end_headers()
            if args.mode != "stubborn":
                threading.Thread(target=server.shutdown, daemon=True).start()

    try:
        server = ThreadingHTTPServer(
            ("127.0.0.1", int(os.environ.get("FRAMEFLOW_SIDECAR_PORT", "0"))), Handler
        )
    except OSError:
        print('FRAMEFLOW_ERROR {"code":"SIDECAR_BIND_FAILED","message":"busy port"}', flush=True)
        raise SystemExit(2)
    print(
        "FRAMEFLOW_READY "
        + json.dumps(
            {
                "port": server.server_port,
                "pid": os.getpid(),
                "api_version": args.api_version,
                "schema_version": 1,
            }
        ),
        flush=True,
    )
    if args.mode == "crashing":

        def crash():
            time.sleep(0.5)
            print("boom", file=sys.stderr, flush=True)
            os._exit(7)

        threading.Thread(target=crash, daemon=True).start()
    if args.mode == "leaky":
        print("fixture secret " + token, file=sys.stderr, flush=True)
    if args.mode != "stubborn":

        def eof():
            sys.stdin.buffer.read()
            server.shutdown()

        threading.Thread(target=eof, daemon=True).start()
    server.serve_forever(poll_interval=0.05)
    server.server_close()


if __name__ == "__main__":
    run()
