from enum import StrEnum
from types import EllipsisType
from typing import Literal, TypedDict, Unpack


class ErrorCode(StrEnum):
    UNAUTHORIZED = "UNAUTHORIZED"
    ORIGIN_NOT_ALLOWED = "ORIGIN_NOT_ALLOWED"
    PATH_OUTSIDE_PROJECT = "PATH_OUTSIDE_PROJECT"
    NOT_FOUND = "NOT_FOUND"
    ARTIFACT_MISSING = "ARTIFACT_MISSING"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    PROJECT_ROOT_INVALID = "PROJECT_ROOT_INVALID"
    REVISION_CONFLICT = "REVISION_CONFLICT"
    DEPENDENCIES_STALE = "DEPENDENCIES_STALE"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    ACKNOWLEDGEMENT_REQUIRED = "ACKNOWLEDGEMENT_REQUIRED"
    DUPLICATE_SOURCE = "DUPLICATE_SOURCE"
    DUPLICATE_PROJECT_ROOT = "DUPLICATE_PROJECT_ROOT"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    DATABASE_BUSY = "DATABASE_BUSY"
    STALE_RESULT = "STALE_RESULT"
    ATTEMPT_FENCED = "ATTEMPT_FENCED"
    SNAPSHOT_CORRUPT = "SNAPSHOT_CORRUPT"
    PRESET_ASSET_CORRUPT = "PRESET_ASSET_CORRUPT"
    LIBRARY_ITEM_IN_USE = "LIBRARY_ITEM_IN_USE"
    SCHEMA_TOO_NEW = "SCHEMA_TOO_NEW"
    CONFIG_INVALID = "CONFIG_INVALID"
    SIDECAR_BIND_FAILED = "SIDECAR_BIND_FAILED"
    SIDECAR_INTERRUPTED = "SIDECAR_INTERRUPTED"
    SPEND_PRICE_UNKNOWN = "SPEND_PRICE_UNKNOWN"
    SPEND_CAP_REACHED = "SPEND_CAP_REACHED"
    SPEND_LIMIT_UNSET = "SPEND_LIMIT_UNSET"
    PROVIDER_OUTCOME_UNKNOWN = "PROVIDER_OUTCOME_UNKNOWN"
    SOURCE_AUTH_REQUIRED = "SOURCE_AUTH_REQUIRED"
    SOURCE_EXTRACTOR_FAILED = "SOURCE_EXTRACTOR_FAILED"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    SOURCE_RATE_LIMITED = "SOURCE_RATE_LIMITED"
    SOURCE_REFERENCE_INVALID = "SOURCE_REFERENCE_INVALID"
    SOURCE_NETWORK_ERROR = "SOURCE_NETWORK_ERROR"
    MEDIA_PROBE_FAILED = "MEDIA_PROBE_FAILED"
    MEDIA_TRANSCODE_FAILED = "MEDIA_TRANSCODE_FAILED"
    TOOL_NOT_INSTALLED = "TOOL_NOT_INSTALLED"
    TOOL_UPDATE_FAILED = "TOOL_UPDATE_FAILED"
    TOOL_CHECKSUM_MISMATCH = "TOOL_CHECKSUM_MISMATCH"
    TOOL_SMOKE_TEST_FAILED = "TOOL_SMOKE_TEST_FAILED"
    TOOL_UPDATE_IN_PROGRESS = "TOOL_UPDATE_IN_PROGRESS"
    TOOL_ROLLBACK_UNAVAILABLE = "TOOL_ROLLBACK_UNAVAILABLE"
    CREDENTIAL_INVALID = "CREDENTIAL_INVALID"
    CREDENTIAL_UNREADABLE = "CREDENTIAL_UNREADABLE"
    ASSET_INVALID = "ASSET_INVALID"
    MODEL_NOT_INSTALLED = "MODEL_NOT_INSTALLED"
    MODEL_IN_USE = "MODEL_IN_USE"
    AI_CONFIG_MISSING = "AI_CONFIG_MISSING"
    AI_CONNECTION_DISABLED = "AI_CONNECTION_DISABLED"
    MODEL_DOWNLOAD_FAILED = "MODEL_DOWNLOAD_FAILED"
    MODEL_CHECKSUM_MISMATCH = "MODEL_CHECKSUM_MISMATCH"
    MODEL_DISK_SPACE_LOW = "MODEL_DISK_SPACE_LOW"
    BACKEND_UNAVAILABLE = "BACKEND_UNAVAILABLE"
    FFMPEG_UNAVAILABLE = "FFMPEG_UNAVAILABLE"
    NO_AUDIO_STREAM = "NO_AUDIO_STREAM"
    IMAGE_SUBTITLES_UNSUPPORTED = "IMAGE_SUBTITLES_UNSUPPORTED"
    ASR_TIMESTAMPS_INVALID = "ASR_TIMESTAMPS_INVALID"
    EXTRACTION_NO_CONTENT = "EXTRACTION_NO_CONTENT"
    EXTRACTION_REPLACEMENT_PENDING = "EXTRACTION_REPLACEMENT_PENDING"
    EDITS_WOULD_BE_REPLACED = "EDITS_WOULD_BE_REPLACED"
    SOURCE_NOT_READY = "SOURCE_NOT_READY"
    SOURCE_HASH_MISMATCH = "SOURCE_HASH_MISMATCH"
    SEPARATION_OUTPUT_INVALID = "SEPARATION_OUTPUT_INVALID"
    JOB_CANCELLED = "JOB_CANCELLED"
    # M4: localization providers (R12)
    PROVIDER_NOT_CONFIGURED = "PROVIDER_NOT_CONFIGURED"
    PROVIDER_UNREACHABLE = "PROVIDER_UNREACHABLE"
    PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
    PROVIDER_AUTH_FAILED = "PROVIDER_AUTH_FAILED"
    PROVIDER_REQUEST_FAILED = "PROVIDER_REQUEST_FAILED"
    TRANSLATION_RESPONSE_INVALID = "TRANSLATION_RESPONSE_INVALID"
    TTS_AUDIO_INVALID = "TTS_AUDIO_INVALID"
    TTS_OVERFLOW = "TTS_OVERFLOW"
    # M5: render and worker
    RENDER_FAILED = "RENDER_FAILED"
    RENDER_OUTPUT_INVALID = "RENDER_OUTPUT_INVALID"
    ENCODER_UNAVAILABLE = "ENCODER_UNAVAILABLE"
    WORKER_LOCKED = "WORKER_LOCKED"
    PROJECT_BUSY = "PROJECT_BUSY"
    PROJECT_FOLDER_MISSING = "PROJECT_FOLDER_MISSING"
    RECAP_DISABLED = "RECAP_DISABLED"
    # Local providers: Ollama translation, F5-TTS voice
    LOCAL_PROVIDER_UNAVAILABLE = "LOCAL_PROVIDER_UNAVAILABLE"
    LOCAL_MODEL_MISSING = "LOCAL_MODEL_MISSING"
    TTS_LOCAL_OOM = "TTS_LOCAL_OOM"
    TTS_LOCAL_FAILED = "TTS_LOCAL_FAILED"


class FrameFlowError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int,
        retryable: bool = False,
        field_errors: dict[str, list[str]] | None = None,
        details: dict[str, object] | None = None,
        diagnostic: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code, self.message, self.status_code = code, message, status_code
        self.retryable, self.field_errors, self.details, self.diagnostic = (
            retryable,
            field_errors or {},
            details,
            diagnostic,
        )


class NestedTransactionError(RuntimeError):
    pass


class SubscriptionClosed(Exception):
    pass


class ErrorDiagnosticOptions(TypedDict, total=False):
    field_errors: dict[str, list[str]] | None
    details: dict[str, object] | None
    diagnostic: str | None


class ErrorOptions(ErrorDiagnosticOptions, total=False):
    retryable: bool


class Unauthorized(FrameFlowError):
    def __init__(self, message: str = "Unauthorized", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.UNAUTHORIZED, message, status_code=401, **kwargs)


class NotFound(FrameFlowError):
    def __init__(self, message: str = "NotFound", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.NOT_FOUND, message, status_code=404, **kwargs)


class ArtifactMissing(FrameFlowError):
    def __init__(self, message: str = "ArtifactMissing", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.ARTIFACT_MISSING, message, status_code=404, **kwargs)


class PathOutsideProject(FrameFlowError):
    def __init__(self, message: str = "PathOutsideProject", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.PATH_OUTSIDE_PROJECT, message, status_code=403, **kwargs)


class ValidationFailed(FrameFlowError):
    def __init__(self, message: str = "ValidationFailed", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.VALIDATION_FAILED, message, status_code=422, **kwargs)


class ProjectRootInvalid(FrameFlowError):
    def __init__(self, message: str = "ProjectRootInvalid", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.PROJECT_ROOT_INVALID, message, status_code=422, **kwargs)


class DependenciesStale(FrameFlowError):
    def __init__(self, message: str = "DependenciesStale", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.DEPENDENCIES_STALE, message, status_code=409, **kwargs)


class InvalidStateTransition(FrameFlowError):
    def __init__(
        self, message: str = "InvalidStateTransition", **kwargs: Unpack[ErrorOptions]
    ) -> None:
        super().__init__(ErrorCode.INVALID_STATE_TRANSITION, message, status_code=409, **kwargs)


class AcknowledgementRequired(FrameFlowError):
    def __init__(
        self, message: str = "AcknowledgementRequired", **kwargs: Unpack[ErrorOptions]
    ) -> None:
        super().__init__(ErrorCode.ACKNOWLEDGEMENT_REQUIRED, message, status_code=409, **kwargs)


class ProjectBusy(FrameFlowError):
    def __init__(
        self, message: str = "Project has active jobs", **kwargs: Unpack[ErrorOptions]
    ) -> None:
        super().__init__(ErrorCode.PROJECT_BUSY, message, status_code=409, **kwargs)


class ProjectFolderMissing(FrameFlowError):
    def __init__(
        self, message: str = "The project folder was not found", **kwargs: Unpack[ErrorOptions]
    ) -> None:
        super().__init__(ErrorCode.PROJECT_FOLDER_MISSING, message, status_code=409, **kwargs)


class RecapDisabled(FrameFlowError):
    def __init__(self, message: str = "AI Recap Studio is disabled", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.RECAP_DISABLED, message, status_code=404, **kwargs)


class DuplicateProjectRoot(FrameFlowError):
    def __init__(
        self, message: str = "DuplicateProjectRoot", **kwargs: Unpack[ErrorOptions]
    ) -> None:
        super().__init__(ErrorCode.DUPLICATE_PROJECT_ROOT, message, status_code=409, **kwargs)


class AttemptFenceRejected(FrameFlowError):
    def __init__(
        self, message: str = "AttemptFenceRejected", **kwargs: Unpack[ErrorOptions]
    ) -> None:
        super().__init__(ErrorCode.ATTEMPT_FENCED, message, status_code=409, **kwargs)


class StaleResult(FrameFlowError):
    def __init__(self, message: str = "StaleResult", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.STALE_RESULT, message, status_code=409, **kwargs)


class SnapshotCorrupt(FrameFlowError):
    def __init__(self, message: str = "SnapshotCorrupt", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.SNAPSHOT_CORRUPT, message, status_code=500, **kwargs)


class PresetAssetCorrupt(FrameFlowError):
    def __init__(self, message: str = "PresetAssetCorrupt", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.PRESET_ASSET_CORRUPT, message, status_code=422, **kwargs)


class LibraryItemInUse(FrameFlowError):
    """A watermark or subtitle style library item cannot be deleted while presets use it."""

    def __init__(
        self, message: str = "The library item is used by presets", *, presets: list[str]
    ) -> None:
        super().__init__(
            ErrorCode.LIBRARY_ITEM_IN_USE, message, status_code=409, details={"presets": presets}
        )


class SchemaTooNew(FrameFlowError):
    def __init__(self, message: str = "SchemaTooNew", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.SCHEMA_TOO_NEW, message, status_code=500, **kwargs)


class ConfigInvalid(FrameFlowError):
    def __init__(self, message: str = "ConfigInvalid", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.CONFIG_INVALID, message, status_code=500, **kwargs)


class DatabaseBusy(FrameFlowError):
    def __init__(
        self, message: str = "DatabaseBusy", **kwargs: Unpack[ErrorDiagnosticOptions]
    ) -> None:
        super().__init__(
            ErrorCode.DATABASE_BUSY, message, status_code=503, retryable=True, **kwargs
        )


class SpendPriceUnknown(FrameFlowError):
    def __init__(self, message: str = "SpendPriceUnknown", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.SPEND_PRICE_UNKNOWN, message, status_code=409, **kwargs)


class SpendCapReached(FrameFlowError):
    def __init__(self, message: str = "SpendCapReached", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.SPEND_CAP_REACHED, message, status_code=409, **kwargs)


class SpendLimitUnset(FrameFlowError):
    def __init__(self, message: str = "SpendLimitUnset", **kwargs: Unpack[ErrorOptions]) -> None:
        super().__init__(ErrorCode.SPEND_LIMIT_UNSET, message, status_code=409, **kwargs)


class RevisionConflict(FrameFlowError):
    def __init__(
        self,
        message: str = "Revision conflict",
        *,
        current_revision: int,
        current_active_extraction_id: str | None | EllipsisType = ...,
        current_extraction_config_revision: int | None | EllipsisType = ...,
    ) -> None:
        details: dict[str, object] = {"current_revision": current_revision}
        if current_active_extraction_id is not ...:
            details["current_active_extraction_id"] = current_active_extraction_id
        if current_extraction_config_revision is not ...:
            details["current_extraction_config_revision"] = current_extraction_config_revision
        super().__init__(ErrorCode.REVISION_CONFLICT, message, status_code=409, details=details)


class DuplicateSource(FrameFlowError):
    def __init__(self, message: str = "Duplicate source", *, existing_source_id: str) -> None:
        super().__init__(
            ErrorCode.DUPLICATE_SOURCE,
            message,
            status_code=409,
            details={"existing_source_id": existing_source_id},
        )


class SourceReferenceInvalid(FrameFlowError):
    def __init__(self, message: str = "Invalid source reference", *, field: str = "value") -> None:
        super().__init__(
            ErrorCode.SOURCE_REFERENCE_INVALID,
            message,
            status_code=422,
            field_errors={field: [message]},
        )


SOURCE_FAILURE_CODES = frozenset(
    {
        ErrorCode.SOURCE_AUTH_REQUIRED,
        ErrorCode.SOURCE_EXTRACTOR_FAILED,
        ErrorCode.SOURCE_UNAVAILABLE,
        ErrorCode.SOURCE_RATE_LIMITED,
        ErrorCode.SOURCE_NETWORK_ERROR,
        ErrorCode.DUPLICATE_SOURCE,
    }
)


class SourceFailureError(FrameFlowError):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        suggestion: str | None = None,
        existing_source_id: str | None = None,
    ) -> None:
        if code not in SOURCE_FAILURE_CODES:
            raise ValueError(f"{code} is not a source failure code")
        details: dict[str, object] = {}
        if suggestion is not None:
            details["suggestion"] = suggestion
        if existing_source_id is not None:
            details["existing_source_id"] = existing_source_id
        super().__init__(
            code,
            message,
            status_code=502,
            retryable=code in (ErrorCode.SOURCE_RATE_LIMITED, ErrorCode.SOURCE_NETWORK_ERROR),
            details=details or None,
        )
        self.suggestion = suggestion
        self.existing_source_id = existing_source_id


class MediaProbeFailed(FrameFlowError):
    def __init__(self, message: str = "Media could not be read") -> None:
        super().__init__(ErrorCode.MEDIA_PROBE_FAILED, message, status_code=422)


class MediaTranscodeFailed(FrameFlowError):
    def __init__(self, message: str = "Media transcoding failed") -> None:
        super().__init__(ErrorCode.MEDIA_TRANSCODE_FAILED, message, status_code=500)


class ToolNotInstalled(FrameFlowError):
    def __init__(self, message: str = "Tool is not installed") -> None:
        super().__init__(ErrorCode.TOOL_NOT_INSTALLED, message, status_code=503)


class ToolUpdateFailed(FrameFlowError):
    def __init__(self, message: str = "Tool update failed") -> None:
        super().__init__(ErrorCode.TOOL_UPDATE_FAILED, message, status_code=502, retryable=True)


class ToolChecksumMismatch(FrameFlowError):
    def __init__(self, message: str = "Downloaded tool failed checksum verification") -> None:
        super().__init__(ErrorCode.TOOL_CHECKSUM_MISMATCH, message, status_code=502)


class ToolSmokeTestFailed(FrameFlowError):
    def __init__(self, message: str = "Tool failed its smoke test") -> None:
        super().__init__(ErrorCode.TOOL_SMOKE_TEST_FAILED, message, status_code=502)


class ToolUpdateInProgress(FrameFlowError):
    def __init__(
        self, message: str = "A tool update is in progress", *, job_id: str | None
    ) -> None:
        super().__init__(
            ErrorCode.TOOL_UPDATE_IN_PROGRESS,
            message,
            status_code=409,
            details={"job_id": job_id},
        )


class ToolRollbackUnavailable(FrameFlowError):
    def __init__(self, message: str = "No previous version is available") -> None:
        super().__init__(ErrorCode.TOOL_ROLLBACK_UNAVAILABLE, message, status_code=409)


class CredentialInvalid(FrameFlowError):
    def __init__(self, message: str = "Invalid cookies file") -> None:
        super().__init__(
            ErrorCode.CREDENTIAL_INVALID, message, status_code=422, field_errors={"file": [message]}
        )


class CredentialUnreadable(FrameFlowError):
    def __init__(self, message: str = "Stored cookies cannot be read; import them again") -> None:
        super().__init__(ErrorCode.CREDENTIAL_UNREADABLE, message, status_code=409)


class AssetInvalid(FrameFlowError):
    def __init__(self, message: str = "Invalid asset file") -> None:
        super().__init__(
            ErrorCode.ASSET_INVALID, message, status_code=422, field_errors={"file": [message]}
        )


# --- M3: models, backends, extraction and separation ---


class ModelNotInstalled(FrameFlowError):
    def __init__(
        self, message: str = "The model is not installed", *, model_id: str, status: str
    ) -> None:
        super().__init__(
            ErrorCode.MODEL_NOT_INSTALLED,
            message,
            status_code=409,
            details={"model_id": model_id, "status": status},
        )


class ModelInUse(FrameFlowError):
    def __init__(
        self,
        message: str = "The model is in use",
        *,
        model_id: str,
        reason: Literal["installing", "job", "ai_run", "loaded"],
        job_id: str | None = None,
    ) -> None:
        super().__init__(
            ErrorCode.MODEL_IN_USE,
            message,
            status_code=409,
            details={"model_id": model_id, "reason": reason, "job_id": job_id},
        )


class AIConfigMissing(FrameFlowError):
    def __init__(
        self, message: str = "The AI connection is missing", **kwargs: Unpack[ErrorOptions]
    ) -> None:
        super().__init__(ErrorCode.AI_CONFIG_MISSING, message, status_code=409, **kwargs)


class AIConnectionDisabled(AIConfigMissing):
    """The chosen AI connection is turned off; caught wherever a missing configuration is."""

    def __init__(self, label: str) -> None:
        FrameFlowError.__init__(
            self,
            ErrorCode.AI_CONNECTION_DISABLED,
            f'The AI connection "{label}" is turned off. '
            "Turn it on in Settings > AI connections, or choose another one",
            status_code=409,
            details={"label": label},
        )


class ModelDownloadFailed(FrameFlowError):
    def __init__(self, message: str = "The model download failed") -> None:
        super().__init__(ErrorCode.MODEL_DOWNLOAD_FAILED, message, status_code=502, retryable=True)


class ModelChecksumMismatch(FrameFlowError):
    def __init__(self, message: str = "The downloaded model failed checksum verification") -> None:
        super().__init__(ErrorCode.MODEL_CHECKSUM_MISMATCH, message, status_code=502)


class ModelDiskSpaceLow(FrameFlowError):
    def __init__(self, model_id: str, *, need_bytes: int, free_bytes: int) -> None:
        gib = 1024**3
        super().__init__(
            ErrorCode.MODEL_DISK_SPACE_LOW,
            f"Not enough free disk space to install {model_id}: needs {need_bytes / gib:.1f} GB "
            f"free, {free_bytes / gib:.1f} GB available.",
            status_code=409,
            details={"model_id": model_id, "need_bytes": need_bytes, "free_bytes": free_bytes},
        )


class BackendUnavailable(FrameFlowError):
    def __init__(self, message: str = "The processing backend is unavailable") -> None:
        super().__init__(ErrorCode.BACKEND_UNAVAILABLE, message, status_code=503)


class FfmpegUnavailable(FrameFlowError):
    def __init__(self, message: str = "FFmpeg is not installed") -> None:
        super().__init__(ErrorCode.FFMPEG_UNAVAILABLE, message, status_code=503)


class NoAudioStream(FrameFlowError):
    def __init__(self, message: str = "The source has no audio") -> None:
        super().__init__(ErrorCode.NO_AUDIO_STREAM, message, status_code=422)


class ImageSubtitlesUnsupported(FrameFlowError):
    def __init__(self, message: str = "Only image subtitles are embedded; use OCR") -> None:
        super().__init__(ErrorCode.IMAGE_SUBTITLES_UNSUPPORTED, message, status_code=422)


class AsrTimestampsInvalid(FrameFlowError):
    def __init__(self, message: str = "Speech recognition returned invalid timestamps") -> None:
        super().__init__(ErrorCode.ASR_TIMESTAMPS_INVALID, message, status_code=500)


class EditsWouldBeReplaced(FrameFlowError):
    def __init__(
        self,
        message: str = "Activating would replace edited segments",
        *,
        edited_segment_ids: list[str],
    ) -> None:
        super().__init__(
            ErrorCode.EDITS_WOULD_BE_REPLACED,
            message,
            status_code=409,
            details={"edited_segment_ids": edited_segment_ids},
        )


class SourceNotReady(FrameFlowError):
    def __init__(self, message: str = "The source has not been downloaded") -> None:
        super().__init__(ErrorCode.SOURCE_NOT_READY, message, status_code=409)


class SourceHashMismatch(FrameFlowError):
    def __init__(self, message: str = "The source changed since the request was made") -> None:
        super().__init__(ErrorCode.SOURCE_HASH_MISMATCH, message, status_code=409)


class SeparationOutputInvalid(FrameFlowError):
    def __init__(self, message: str = "Separation produced invalid stems") -> None:
        super().__init__(ErrorCode.SEPARATION_OUTPUT_INVALID, message, status_code=500)


# --- M5: render and worker ---


class RenderFailed(FrameFlowError):
    def __init__(self, message: str = "Rendering failed") -> None:
        super().__init__(ErrorCode.RENDER_FAILED, message, status_code=500)


class RenderOutputInvalid(FrameFlowError):
    def __init__(self, message: str = "The rendered output failed validation") -> None:
        super().__init__(ErrorCode.RENDER_OUTPUT_INVALID, message, status_code=500)


class EncoderUnavailable(FrameFlowError):
    def __init__(self, message: str = "No working video encoder is available") -> None:
        super().__init__(ErrorCode.ENCODER_UNAVAILABLE, message, status_code=503)


class WorkerLocked(FrameFlowError):
    def __init__(self, message: str = "Another FrameFlow worker is using this app data") -> None:
        super().__init__(ErrorCode.WORKER_LOCKED, message, status_code=409)


# --- Local providers ---


class LocalProviderUnavailable(FrameFlowError):
    def __init__(
        self,
        message: str = "The local provider is not available",
        **kwargs: Unpack[ErrorDiagnosticOptions],
    ) -> None:
        super().__init__(ErrorCode.LOCAL_PROVIDER_UNAVAILABLE, message, status_code=503, **kwargs)


class LocalModelMissing(FrameFlowError):
    def __init__(
        self,
        message: str = "The local model is not installed",
        **kwargs: Unpack[ErrorDiagnosticOptions],
    ) -> None:
        super().__init__(ErrorCode.LOCAL_MODEL_MISSING, message, status_code=409, **kwargs)


class TtsLocalOom(FrameFlowError):
    def __init__(
        self,
        message: str = "Local voice generation ran out of memory; close other apps and retry",
    ) -> None:
        super().__init__(ErrorCode.TTS_LOCAL_OOM, message, status_code=503)


class TtsLocalFailed(FrameFlowError):
    def __init__(self, message: str = "Local voice generation failed") -> None:
        super().__init__(ErrorCode.TTS_LOCAL_FAILED, message, status_code=500)
