"""A scriptable fake Ollama daemon on a loopback port (never the real daemon)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def _canonical(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


@dataclass
class FakeOllama:
    models: dict[str, str] = field(default_factory=lambda: {"qwen3:8b": "d" * 64})
    loaded: list[str] = field(default_factory=list)
    requests: list[tuple[str, str, Any]] = field(default_factory=list)
    translate: Callable[[dict[str, Any]], str] | None = None  # item -> Vietnamese text
    on_chat: Callable[[dict[str, Any]], None] | None = None
    chat_status: int = 200
    server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def chats(self) -> list[dict[str, Any]]:
        return [body for method, path, body in self.requests if path == "/api/chat"]

    def paths(self) -> list[str]:
        return [path for _, path, _ in self.requests]

    # -- endpoint behaviour -------------------------------------------------------------

    def handle(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        self.requests.append((method, path, body))
        if path == "/api/version":
            return 200, {"version": "0.40.22"}
        if path == "/api/tags":
            return 200, {
                "models": [{"name": n, "model": n, "digest": d} for n, d in self.models.items()]
            }
        if path == "/api/ps":
            return 200, {"models": [{"name": n, "model": n} for n in self.loaded]}
        if path == "/api/generate":
            if body.get("keep_alive") == 0 and body["model"] in self.loaded:
                self.loaded.remove(body["model"])
            return 200, {"done": True}
        if path == "/api/copy":
            source = _canonical(body["source"])
            if source not in self.models:
                return 404, {"error": "model not found"}
            self.models[_canonical(body["destination"])] = self.models[source]
            return 200, None
        if path == "/api/delete":
            name = _canonical(body["model"])
            if name not in self.models:
                return 404, {"error": "model not found"}
            del self.models[name]
            return 200, None
        if path == "/api/chat":
            if self.on_chat is not None:
                self.on_chat(body)
            if self.chat_status != 200:
                return self.chat_status, {"error": "scripted"}
            if _canonical(body["model"]) not in self.models:
                return 404, {"error": "model not found"}
            payload = json.loads(body["messages"][1]["content"])
            translate = self.translate or (lambda item: f"Bản dịch {item['segment_id'][:4]}")
            if payload["mode"] == "shorten":
                rows = [{"id": i["segment_id"], "text": "Ngắn"} for i in payload["items"]]
            else:
                rows = [{"id": i["segment_id"], "text": translate(i)} for i in payload["items"]]
            if body["model"] not in self.loaded:
                self.loaded.append(body["model"])
            return 200, {
                "model": body["model"],
                "message": {"role": "assistant", "content": json.dumps({"translations": rows})},
                "done": True,
            }
        return 404, {"error": "unknown"}

    # -- lifecycle ----------------------------------------------------------------------

    def start(self) -> FakeOllama:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self, method: str) -> None:
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                status, data = fake.handle(method, self.path, body)
                out = b"" if data is None else json.dumps(data).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_GET(self) -> None:
                self._serve("GET")

            def do_POST(self) -> None:
                self._serve("POST")

            def do_DELETE(self) -> None:
                self._serve("DELETE")

            def log_message(self, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
