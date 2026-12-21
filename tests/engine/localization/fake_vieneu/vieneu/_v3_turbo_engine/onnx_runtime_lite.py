"""Fake ONNX engine: only the artifact fetcher the worker patches."""

from __future__ import annotations


class OnnxV3LiteEngine:
    @staticmethod
    def _fetch(repo, files, subfolder):
        raise AssertionError(f"unpatched fetch would download {repo!r}")
