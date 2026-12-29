from enum import StrEnum
from typing import Annotated

from pydantic import Field


class Platform(StrEnum):
    bilibili = "bilibili"
    douyin = "douyin"
    rednote = "rednote"
    tiktok = "tiktok"
    facebook = "facebook"
    youtube = "youtube"
    local = "local"


PlatformField = Annotated[Platform, Field(strict=False)]


class SourceStatus(StrEnum):
    queued = "queued"
    downloading = "downloading"
    downloaded = "downloaded"
    failed = "failed"


SourceStatusField = Annotated[SourceStatus, Field(strict=False)]


class BatchStatus(StrEnum):
    created = "created"
    running = "running"
    needs_review = "needs_review"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


BatchStatusField = Annotated[BatchStatus, Field(strict=False)]


class ExtractionMode(StrEnum):
    embedded = "embedded"
    ocr = "ocr"
    asr = "asr"
    hybrid = "hybrid"


ExtractionModeField = Annotated[ExtractionMode, Field(strict=False)]


class ExtractionStatus(StrEnum):
    queued = "queued"
    running = "running"
    complete = "complete"
    no_content = "no_content"
    unsupported = "unsupported"
    failed = "failed"


ExtractionStatusField = Annotated[ExtractionStatus, Field(strict=False)]


class TranslationStatus(StrEnum):
    pending = "pending"
    complete = "complete"
    stale = "stale"
    context_stale = "context_stale"
    failed = "failed"


TranslationStatusField = Annotated[TranslationStatus, Field(strict=False)]


class ReviewStatus(StrEnum):
    untouched = "untouched"
    edited = "edited"
    needs_review = "needs_review"
    approved = "approved"


ReviewStatusField = Annotated[ReviewStatus, Field(strict=False)]


class VoiceArtifactStatus(StrEnum):
    ready = "ready"
    failed = "failed"
    stale = "stale"


VoiceArtifactStatusField = Annotated[VoiceArtifactStatus, Field(strict=False)]


class ArtifactKind(StrEnum):
    source = "source"
    proxy = "proxy"
    thumbnail = "thumbnail"
    vocals = "vocals"
    background = "background"
    extraction = "extraction"
    translation = "translation"
    voice = "voice"
    voice_track = "voice_track"
    subtitle = "subtitle"
    watermark = "watermark"
    font = "font"
    music = "music"
    snapshot = "snapshot"
    render = "render"
    manifest = "manifest"
    voice_reference = "voice_reference"


ArtifactKindField = Annotated[ArtifactKind, Field(strict=False)]


class ArtifactStatus(StrEnum):
    ready = "ready"
    stale = "stale"


ArtifactStatusField = Annotated[ArtifactStatus, Field(strict=False)]


class JobKind(StrEnum):
    download = "download"
    proxy = "proxy"
    separate = "separate"
    extract = "extract"
    translate = "translate"  # type: ignore[assignment]  # Enum member intentionally shadows str.translate.
    tts = "tts"
    render = "render"
    preview_render = "preview_render"
    model_install = "model_install"
    tool_update = "tool_update"
    cleanup = "cleanup"


JobKindField = Annotated[JobKind, Field(strict=False)]


class JobState(StrEnum):
    created = "created"
    queued = "queued"
    running = "running"
    waiting_review = "waiting_review"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


JobStateField = Annotated[JobState, Field(strict=False)]


class JobAttemptState(StrEnum):
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"
    outcome_unknown = "outcome_unknown"


JobAttemptStateField = Annotated[JobAttemptState, Field(strict=False)]


class ProviderRequestStatus(StrEnum):
    prepared = "prepared"
    not_sent = "not_sent"
    sent = "sent"
    succeeded = "succeeded"
    failed = "failed"
    outcome_unknown = "outcome_unknown"


ProviderRequestStatusField = Annotated[ProviderRequestStatus, Field(strict=False)]


class CredentialStatus(StrEnum):
    unverified = "unverified"
    working = "working"
    failing = "failing"


CredentialStatusField = Annotated[CredentialStatus, Field(strict=False)]


class CredentialKind(StrEnum):
    cookies_txt = "cookies_txt"


CredentialKindField = Annotated[CredentialKind, Field(strict=False)]


class SeparationPolicy(StrEnum):
    off = "off"
    auto = "auto"
    required = "required"


SeparationPolicyField = Annotated[SeparationPolicy, Field(strict=False)]


class AutoRunUntil(StrEnum):
    none = "none"
    extracted = "extracted"
    voiced = "voiced"
    preview_rendered = "preview_rendered"


AutoRunUntilField = Annotated[AutoRunUntil, Field(strict=False)]


class MaskMode(StrEnum):
    blur = "blur"
    solid = "solid"


MaskModeField = Annotated[MaskMode, Field(strict=False)]


class WatermarkKind(StrEnum):
    text = "text"
    image = "image"


WatermarkKindField = Annotated[WatermarkKind, Field(strict=False)]


class MusicMode(StrEnum):
    original = "original"
    background_only = "background_only"
    background_plus_vocals = "background_plus_vocals"


MusicModeField = Annotated[MusicMode, Field(strict=False)]


class CropPreset(StrEnum):
    original = "original"
    ratio_9_16 = "9:16"
    ratio_16_9 = "16:9"
    ratio_1_1 = "1:1"
    ratio_4_5 = "4:5"
    custom = "custom"


CropPresetField = Annotated[CropPreset, Field(strict=False)]


class PresetAssetKind(StrEnum):
    watermark = "watermark"
    font = "font"
    voice_reference = "voice_reference"


PresetAssetKindField = Annotated[PresetAssetKind, Field(strict=False)]


class RecapProjectStatus(StrEnum):
    draft = "draft"
    active = "active"
    archived = "archived"


class RecapItemStatus(StrEnum):
    queued = "queued"
    understanding = "understanding"
    understood = "understood"
    needs_review = "needs_review"
    scripted = "scripted"
    narrated = "narrated"
    rendered = "rendered"
    failed = "failed"


class RecapScriptStatus(StrEnum):
    needs_review = 'needs_review'
    draft = "draft"
    approved = "approved"
    stale = "stale"


class RecapNarrationStatus(StrEnum):
    pending = "pending"
    ready = "ready"
    stale = "stale"
    failed = "failed"


class RecapRenderStatus(StrEnum):
    pending = "pending"
    ready = "ready"
    stale = "stale"
    failed = "failed"


class RecapJobStatus(StrEnum):
    paused = "paused"
    needs_review = "needs_review"
    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class RecapArtifactStatus(StrEnum):
    ready = "ready"
    stale = "stale"


class RecapJobAttemptStatus(StrEnum):
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"
