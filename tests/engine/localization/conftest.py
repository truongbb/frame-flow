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
