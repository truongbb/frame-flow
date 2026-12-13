"""Translation request planning, prompt revisions and response validation."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Literal

from frameflow.domain.localization import ProviderConfig, effective_model
from frameflow.domain.preset import TranslationProfile
from frameflow.domain.segment import Segment
from frameflow.errors import ConfigInvalid, ErrorCode
from frameflow.media.localization.budget import target_syllables
from frameflow.providers.base import (
    ContextLine,
    GlossaryEntry,
    TranslatedItem,
    TranslationItem,
    TranslationRequest,
)
from frameflow.providers.errors import ProviderResponseInvalid

CONTEXT_WINDOW_N = 2
MAX_SEGMENTS_PER_REQUEST = 30
MAX_SOURCE_CHARS_PER_REQUEST = 4000

_PROMPT_V1 = """You translate Chinese video subtitles into natural spoken Vietnamese for dubbing.

The user message is JSON with: mode, source_language, target_language, glossary, \
context_before, items and context_after.

Rules:
- Translate each entry of "items" from Chinese to natural, spoken Vietnamese.
- Use "context_before" and "context_after" only to understand meaning. Never translate them \
and never include them in the answer.
- Apply every glossary entry exactly: when the source term appears, use its target term.
- Aim for about "target_syllables" Vietnamese syllables per item so the line can be spoken in \
its time slot. Keep the meaning, names and numbers.
- When mode is "shorten", write a shorter paraphrase of "current_translation" at or under \
"target_syllables" syllables, keeping meaning, names and numbers.
- Answer only with JSON of the form {"translations": [{"id": "<item segment_id>", "text": \
"<Vietnamese>"}]} containing every item ID exactly once, in the input order, and nothing else.
"""

SUPPORTED_PROMPT_REVISIONS: Mapping[int, str] = {1: _PROMPT_V1}


def relevant_glossary(glossary: Mapping[str, str], texts: Iterable[str]) -> list[GlossaryEntry]:
    joined = list(texts)
    return [
        GlossaryEntry(source=term, target=glossary[term])
        for term in sorted(glossary)
        if term and any(term in t for t in joined)
    ]


def _check_revision(profile: TranslationProfile) -> None:
    if profile.prompt_revision not in SUPPORTED_PROMPT_REVISIONS:
        raise ConfigInvalid(
            "Unsupported translation prompt revision",
            details={"prompt_revision": profile.prompt_revision},
        )


def _request(
    active: Sequence[Segment],
    first: int,
    last: int,
    items: list[TranslationItem],
    *,
    mode: Literal["translate", "shorten"],
    config: ProviderConfig,
    profile: TranslationProfile,
    model_digest: str | None = None,
) -> TranslationRequest:
    before = [
        ContextLine(source_text=s.source_text)
        for s in active[max(0, first - CONTEXT_WINDOW_N) : first]
    ]
    after = [
        ContextLine(source_text=s.source_text)
        for s in active[last + 1 : last + 1 + CONTEXT_WINDOW_N]
    ]
    texts = [i.source_text for i in items] + [c.source_text for c in before + after]
    return TranslationRequest(
        provider_id=config.provider_id,
        adapter=config.adapter,
        model=effective_model(profile.model, config.model),
        options=dict(config.options),
        prompt_revision=profile.prompt_revision,
        mode=mode,
        glossary=relevant_glossary(profile.glossary, texts),
        context_before=before,
        items=items,
        context_after=after,
        model_digest=model_digest,
    )


def _item(seg: Segment, profile: TranslationProfile) -> TranslationItem:
    return TranslationItem(
        segment_id=seg.id,
        source_text=seg.source_text,
        target_syllables=target_syllables(seg.end_ms - seg.start_ms, profile.speaking_rate_sps),
    )


def plan_translation_requests(
    active: Sequence[Segment],
    target_ids: Collection[str],
    *,
    config: ProviderConfig,
    profile: TranslationProfile,
    max_segments: int | None,
    model_digest: str | None = None,
) -> list[TranslationRequest]:
    """Deterministic chunks of consecutive targets with two context lines on each side."""
    _check_revision(profile)
    limit = min(max_segments or MAX_SEGMENTS_PER_REQUEST, MAX_SEGMENTS_PER_REQUEST)
    positions = [i for i, s in enumerate(active) if s.id in target_ids]
    runs: list[list[int]] = []
    for p in positions:
        if runs and runs[-1][-1] == p - 1:
            runs[-1].append(p)
        else:
            runs.append([p])
    chunks: list[list[int]] = []
    for run in runs:
        current: list[int] = []
        chars = 0
        for p in run:
            n = len(active[p].source_text)
            if current and (len(current) >= limit or chars + n > MAX_SOURCE_CHARS_PER_REQUEST):
                chunks.append(current)
                current, chars = [], 0
            current.append(p)
            chars += n
        if current:
            chunks.append(current)
    return [
        _request(
            active,
            chunk[0],
            chunk[-1],
            [_item(active[p], profile) for p in chunk],
            mode="translate",
            config=config,
            profile=profile,
            model_digest=model_digest,
        )
        for chunk in chunks
    ]


def build_translate_request(
    active: Sequence[Segment],
    ordered_ids: Sequence[str],
    *,
    config: ProviderConfig,
    profile: TranslationProfile,
    model_digest: str | None = None,
) -> TranslationRequest | None:
    """Rebuild one chunk from current state; None unless the IDs are consecutive and active."""
    _check_revision(profile)
    index = {s.id: i for i, s in enumerate(active)}
    if not ordered_ids or any(i not in index for i in ordered_ids):
        return None
    positions = [index[i] for i in ordered_ids]
    if positions != list(range(positions[0], positions[0] + len(positions))):
        return None
    return _request(
        active,
        positions[0],
        positions[-1],
        [_item(active[p], profile) for p in positions],
        mode="translate",
        config=config,
        profile=profile,
        model_digest=model_digest,
    )


def build_shorten_request(
    active: Sequence[Segment],
    segment: Segment,
    *,
    current_translation: str,
    target: int,
    config: ProviderConfig,
    profile: TranslationProfile,
    model_digest: str | None = None,
) -> TranslationRequest:
    _check_revision(profile)
    position = next(i for i, s in enumerate(active) if s.id == segment.id)
    item = TranslationItem(
        segment_id=segment.id,
        source_text=segment.source_text,
        target_syllables=max(1, target),
        current_translation=current_translation,
    )
    return _request(
        active,
        position,
        position,
        [item],
        mode="shorten",
        config=config,
        profile=profile,
        model_digest=model_digest,
    )


def validate_translation_response(
    request: TranslationRequest, items: Sequence[TranslatedItem]
) -> dict[str, str]:
    """Exact ID match in input order, non-empty text; otherwise the whole chunk is invalid."""

    def invalid(reason: str) -> ProviderResponseInvalid:
        return ProviderResponseInvalid(ErrorCode.TRANSLATION_RESPONSE_INVALID, reason=reason)

    expected = [i.segment_id for i in request.items]
    got = [i.segment_id for i in items]
    if len(set(got)) != len(got):
        raise invalid("duplicate")
    if set(got) - set(expected):
        raise invalid("unexpected")
    if set(expected) - set(got):
        raise invalid("missing")
    if got != expected:
        raise invalid("reordered")
    if len(got) != len(expected):
        raise invalid("count")
    result: dict[str, str] = {}
    for item in items:
        text = item.text.strip()
        if not text:
            raise invalid("empty_text")
        result[item.segment_id] = text
    return result
