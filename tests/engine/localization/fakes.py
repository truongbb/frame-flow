"""Scriptable fake translation/TTS adapters and audio operations for M4 tests.

They never touch the network: transport-level failures are produced by running a request
through ``make_http_client`` over an ``httpx.MockTransport`` that raises the scripted error,
so the ledger sees exactly the exception chain a real adapter would produce.
"""

from __future__ import annotations

import io
import shutil
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from frameflow.domain.hashing import sha256_bytes
from frameflow.providers.base import (
    AdapterCapabilities,
    TranslatedItem,
    TranslationRequest,
    TranslationResponse,
    TTSAudio,
    TTSRequest,
    VoiceOption,
)
from frameflow.providers.http import make_http_client
from frameflow.providers.registry import AdapterSpec

FRAMES_PER_MS = 48


def syllables(text: str) -> int:
    return sum(1 for t in text.split() if any(c.isalnum() for c in t))


def canonical_wav(ms: int, value: int = 1000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * (ms * FRAMES_PER_MS))
    return buf.getvalue()


def raise_through_transport(exc: BaseException) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    client = make_http_client(timeout=httpx.Timeout(2.0), transport=httpx.MockTransport(handler))
    client.post("https://provider.test/fake", content=b"{}")


@dataclass
class RecordedCall:
    request: TranslationRequest | TTSRequest
    idempotency_key: str | None

    def request_hash(self) -> str:
        assert isinstance(self.request, TranslationRequest)
        return self.request.request_hash()


@dataclass
class _Script:
    side_effect: Callable[[], object] | None = None
    side_effect_once: bool = False
    raise_once: BaseException | None = None
    raise_always: BaseException | None = None
    fail_on_call: int | None = None  # 1-based call number that raises raise_always
    reorder: bool = False


class FakeTranslator:
    def __init__(self, *, supports_idempotency_key: bool = False) -> None:
        self.supports_idempotency_key = supports_idempotency_key
        self.calls: list[RecordedCall] = []
        self.secrets: list[str] = []
        self.shorten_text: str | None = None
        self._script = _Script()

    @property
    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            role="translation",
            billing_unit="1k_tokens",
            supports_idempotency_key=self.supports_idempotency_key,
            option_keys=["effort"],
            default_model="fake-model",
            voices=[],
            max_segments_per_request=30,
        )

    def script(
        self,
        *,
        side_effect: Callable[[], object] | None = None,
        side_effect_once: bool = False,
        raise_once: BaseException | None = None,
        raise_always: BaseException | None = None,
        fail_on_call: int | None = None,
        reorder: bool = False,
        shorten_text: str | None = None,
    ) -> None:
        self._script = _Script(
            side_effect, side_effect_once, raise_once, raise_always, fail_on_call, reorder
        )
        self.shorten_text = shorten_text

    def billing_units(self, request: TranslationRequest) -> float:
        return 1.0 + sum(len(i.source_text) for i in request.items) / 1000

    def translate(
        self, request: TranslationRequest, *, idempotency_key: str | None
    ) -> TranslationResponse:
        self.calls.append(RecordedCall(request, idempotency_key))
        s = self._script
        if s.side_effect is not None:
            effect = s.side_effect
            if s.side_effect_once:
                s.side_effect = None
            effect()
        if s.raise_once is not None:
            exc, s.raise_once = s.raise_once, None
            _raise(exc)
        if s.raise_always is not None and (
            s.fail_on_call is None or s.fail_on_call == len(self.calls)
        ):
            _raise(s.raise_always)
        if request.mode == "shorten":
            text = self.shorten_text
            items = [
                TranslatedItem(
                    segment_id=i.segment_id,
                    text=text if text is not None else _drop_last_word(i.current_translation),
                )
                for i in request.items
            ]
        else:
            items = [
                TranslatedItem(segment_id=i.segment_id, text="VI:" + i.source_text)
                for i in request.items
            ]
        if s.reorder:
            items = list(reversed(items))
        body = repr([(i.segment_id, i.text) for i in items]).encode()
        return TranslationResponse(
            items=items, body_sha256=sha256_bytes(body), model_reported="fake"
        )


def _drop_last_word(text: str | None) -> str:
    words = (text or "").split()
    return " ".join(words[:-1]) if len(words) > 1 else (text or "x")


def _raise(exc: BaseException) -> None:
    if isinstance(exc, httpx.HTTPError):
        raise_through_transport(exc)
    raise exc


class FakeTTS:
    def __init__(self, *, ms_per_syllable: int = 200, supports_idempotency_key: bool = False):
        self.ms_per_syllable = ms_per_syllable
        self.supports_idempotency_key = supports_idempotency_key
        self.calls: list[RecordedCall] = []
        self.garbage = False
        self.cancels: list[object] = []
        self._script = _Script()

    @property
    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            role="tts",
            billing_unit="1k_chars",
            supports_idempotency_key=self.supports_idempotency_key,
            option_keys=["region"],
            default_model=None,
            voices=[
                VoiceOption(voice_id="vi-test-1", label="Test 1", gender="female"),
                VoiceOption(voice_id="vi-test-2", label="Test 2", gender="male"),
            ],
            max_segments_per_request=None,
        )

    def script(
        self,
        *,
        side_effect: Callable[[], object] | None = None,
        side_effect_once: bool = False,
        raise_once: BaseException | None = None,
        raise_always: BaseException | None = None,
        fail_on_call: int | None = None,
        garbage: bool = False,
    ) -> None:
        self._script = _Script(
            side_effect, side_effect_once, raise_once, raise_always, fail_on_call
        )
        self.garbage = garbage

    def billing_units(self, request: TTSRequest) -> float:
        return max(0.001, len(request.text) / 1000)

    def synthesize(
        self, request: TTSRequest, *, idempotency_key: str | None, cancel=None
    ) -> TTSAudio:
        self.calls.append(RecordedCall(request, idempotency_key))
        self.cancels.append(cancel)
        s = self._script
        if s.side_effect is not None:
            effect = s.side_effect
            if s.side_effect_once:
                s.side_effect = None
            effect()
        if s.raise_once is not None:
            exc, s.raise_once = s.raise_once, None
            _raise(exc)
        if s.raise_always is not None and (
            s.fail_on_call is None or s.fail_on_call == len(self.calls)
        ):
            _raise(s.raise_always)
        data = (
            b"garbage"
            if self.garbage
            else canonical_wav(max(1, syllables(request.text)) * self.ms_per_syllable)
        )
        return TTSAudio(data=data, container="wav", body_sha256=sha256_bytes(data))


@dataclass
class FakeAudioOps:
    normalize_calls: list[Path] = field(default_factory=list)
    stretch_calls: list[float] = field(default_factory=list)

    def ensure_available(self) -> None:
        return None

    def normalize(self, src: Path, dst: Path, *, run: object) -> None:
        self.normalize_calls.append(src)
        shutil.copyfile(src, dst)

    def time_stretch(self, src: Path, dst: Path, speed: float, *, run: object) -> None:
        self.stretch_calls.append(speed)
        with wave.open(str(src), "rb") as r:
            params = r.getparams()
            data = r.readframes(r.getnframes())
        width = params.sampwidth * params.nchannels
        frames = len(data) // width
        out_frames = round(frames / speed)
        out = bytearray()
        for i in range(out_frames):
            j = min(frames - 1, int(i * speed))
            out += data[j * width : (j + 1) * width]
        with wave.open(str(dst), "wb") as w:
            w.setnchannels(params.nchannels)
            w.setsampwidth(params.sampwidth)
            w.setframerate(params.framerate)
            w.writeframes(bytes(out))


def fake_specs(translator: FakeTranslator, tts: FakeTTS) -> list[AdapterSpec]:
    def build_translator(config, secret, timeout):
        translator.secrets.append(secret)
        return translator

    def build_tts(config, secret, timeout):
        return tts

    return [
        AdapterSpec(
            adapter="fake_llm", capabilities=translator.capabilities, build=build_translator
        ),
        AdapterSpec(adapter="fake_tts", capabilities=tts.capabilities, build=build_tts),
    ]
