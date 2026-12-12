"""M4 localization fixtures (built on the M1/M2 fixtures in tests/engine/conftest.py)."""

from __future__ import annotations

import pytest
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.extractions import insert_extraction
from frameflow.db.repositories.localization import replace_provider_configs
from frameflow.db.repositories.segments import insert_segments
from frameflow.db.repositories.sources import (
    get_source_video,
    set_active_extraction,
    set_localization_settings,
)
from frameflow.db.repositories.spend_limits import put_spend_limit
from frameflow.domain.artifact import Artifact
from frameflow.domain.extraction import Extraction
from frameflow.domain.hashing import sha256_bytes, sha256_json
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import (
    FittingOptions,
    LocalizationSettings,
    TranslationProfile,
    VoiceSettings,
)
from frameflow.domain.provider import SpendLimit
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.types import new_id

LLM = "llm-test"
TTS = "tts-test"
VOICE = "vi-test-1"


def localization_settings(
    *, fitting: FittingOptions | None = None, glossary: dict[str, str] | None = None
) -> LocalizationSettings:
    return LocalizationSettings(
        voice=VoiceSettings(provider=TTS, model="default", voice_id=VOICE),
        translation_profile=TranslationProfile(
            provider=LLM, model="m1", prompt_revision=1, glossary=dict(glossary or {})
        ),
        fitting=fitting or FittingOptions(),
    )


@pytest.fixture
def localized_source(app_db, project, make_source_video):
    def make(cues, *, duration_ms=60000, fitting=None, glossary=None, project_override=None):
        proj = project_override or project
        src = make_source_video(duration_ms=duration_ms, project_id=proj.id)
        content = b"{}"
        with app_db.transaction() as tx:
            art = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=proj.id,
                    source_video_id=src.id,
                    kind="extraction",
                    path=f"extractions/{src.id}/result.json",
                    sha256=sha256_bytes(content),
                    size_bytes=len(content),
                    producer_step="extract",
                    producer_config_hash=sha256_json({"src": src.id}),
                    created_at=tx.now_iso,
                ),
            )
            ext = Extraction(
                id=new_id(),
                source_video_id=src.id,
                mode="embedded",
                config_revision=1,
                status="complete",
                result_artifact_id=art.id,
                created_at=tx.now_iso,
            )
            insert_extraction(tx, ext)
            set_active_extraction(tx, src.id, ext.id)
            set_localization_settings(
                tx, src.id, localization_settings(fitting=fitting, glossary=glossary)
            )
            segs = [
                Segment(
                    id=new_id(),
                    extraction_id=ext.id,
                    source_video_id=src.id,
                    ordinal=i,
                    start_ms=start,
                    end_ms=end,
                    source_text=text,
                    content_hash=segment_content_hash(text, None, start, end, True),
                    updated_at=tx.now_iso,
                )
                for i, (start, end, text) in enumerate(cues)
            ]
            insert_segments(tx, segs)
        return get_source_video(app_db.connection(), src.id), segs

    return make


def provider_configs(now: str) -> list[ProviderConfig]:
    return [
        ProviderConfig(
            provider_id=LLM, role="translation", adapter="fake_llm", model="m1", updated_at=now
        ),
        ProviderConfig(provider_id=TTS, role="tts", adapter="fake_tts", model=None, updated_at=now),
    ]


@pytest.fixture
def configured_providers(app_db, keystore):
    with app_db.transaction() as tx:
        replace_provider_configs(tx, provider_configs(tx.now_iso))
        for provider, unit in ((LLM, "1k_tokens"), (TTS, "1k_chars")):
            put_spend_limit(
                tx,
                SpendLimit(
                    provider=provider,
                    billing_unit=unit,
                    unit_price=1.0,
                    daily_cap=1000.0,
                    updated_at=tx.now_iso,
                ),
            )
    keystore.set(f"provider:{LLM}", "sk-test-llm-key")
    keystore.set(f"provider:{TTS}", "sk-test-tts-key")
    return {LLM: "fake_llm", TTS: "fake_tts"}


# --- loopback servers for real transport classification (Task 2) --------------------------


def _serve(handler):
    import socket
    import threading

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    sock.settimeout(0.2)
    stop = threading.Event()
    seen: list[bytes] = []

    def loop():
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(2.0)
                try:
                    handler(conn, seen)
                except OSError:
                    pass

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return sock, stop, t, seen


@pytest.fixture
def unused_tcp_port():
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def plaintext_loopback_server():
    def handler(conn, seen):
        seen.append(conn.recv(4096))
        conn.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")

    sock, stop, t, seen = _serve(handler)
    yield sock.getsockname()[1], seen
    stop.set()
    sock.close()
    t.join(2)


@pytest.fixture
def close_after_read_server():
    def handler(conn, seen):
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        seen.append(data)

    sock, stop, t, seen = _serve(handler)
    yield sock.getsockname()[1], seen
    stop.set()
    sock.close()
    t.join(2)


# --- fakes and the process-wide localization runtime (Task 4) ------------------------------


@pytest.fixture
def fake_translator():
    from localization.fakes import FakeTranslator

    return FakeTranslator()


@pytest.fixture
def fake_tts():
    from localization.fakes import FakeTTS

    return FakeTTS(ms_per_syllable=200)


@pytest.fixture
def fake_audio():
    from localization.fakes import FakeAudioOps

    return FakeAudioOps()


@pytest.fixture(autouse=True)
def localization_runtime(keystore, fake_translator, fake_tts, fake_audio):
    from frameflow.providers.registry import ProviderRegistry
    from frameflow.providers.runtime import LocalizationRuntime, configure_localization_runtime

    from localization.fakes import fake_specs

    registry = ProviderRegistry()
    for spec in fake_specs(fake_translator, fake_tts):
        registry.register(spec)
    runtime = LocalizationRuntime(registry=registry, keystore=keystore, audio=fake_audio)
    configure_localization_runtime(runtime)
    try:
        from frameflow.media.localization.jobs import register_localization_handlers
    except ModuleNotFoundError:
        pass
    else:
        register_localization_handlers()
    yield runtime
    configure_localization_runtime(None)
