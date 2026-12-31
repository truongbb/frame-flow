"""The AI workflow's assembled voice track, when it still matches the editor state (DB only)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.render_specs import is_voiced, name_region_ids
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.voice_tracks import get_voice_track
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactStatus
from frameflow.domain.source import SourceVideo
from frameflow.media.localization.voice_deps import check_voice_dependencies


@dataclass(frozen=True)
class CurrentAIVoice:
    track: Artifact
    candidates: list[Artifact]
    segment_ids: frozenset[str]
    segment_artifacts: dict[str, Artifact]


def _ready(conn: sqlite3.Connection, artifact_id: str | None, project_id: str) -> Artifact | None:
    if not artifact_id:
        return None
    artifact = get_artifact_for_project(conn, artifact_id, project_id)
    return artifact if artifact is not None and artifact.status == ArtifactStatus.ready else None


def current_ai_voice(
    conn: sqlite3.Connection, *, source: SourceVideo, project_id: str
) -> CurrentAIVoice | None:
    """The newest AI voice track built for the latest speech plan at the current editor revision.

    Any later subtitle edit (editor revision) or speech-plan revision makes it non-current,
    so an old track is never presented as the voice for changed content.
    """
    plan = conn.execute(
        "SELECT revision, editor_revision, utterances FROM ai_speech_plans "
        "WHERE source_id=? ORDER BY revision DESC LIMIT 1",
        (source.id,),
    ).fetchone()
    if plan is None or plan[1] != source.editor_revision:
        return None
    row = conn.execute(
        "SELECT run_id, artifact_id, candidates_json, voice_engine FROM ai_voice_tracks "
        "WHERE source_id=? AND editor_revision=? AND speech_revision=? "
        "ORDER BY rowid DESC LIMIT 1",
        (source.id, source.editor_revision, plan[0]),
    ).fetchone()
    if row is None:
        return None
    from frameflow.db.repositories.workflow import effective_voice_engine
    from frameflow.domain.voice_engine import is_clone_provider

    if (
        source.localization_settings
        and is_clone_provider(source.localization_settings.voice.provider)
        and row[3] is not None
        and row[3] != effective_voice_engine(conn, source.id).value
    ):
        return None
    track = _ready(conn, row[1], project_id)
    if track is None:
        return None
    candidates: list[Artifact] = []
    candidate_by_utterance: dict[str, Artifact] = {}
    for cid in json.loads(row[2]):
        cand = conn.execute(
            "SELECT utterance_id, fitted_artifact_id, status FROM ai_audio_candidates WHERE id=? AND run_id=?",
            (cid, row[0]),
        ).fetchone()
        artifact = _ready(conn, cand[1], project_id) if cand and cand[2] == "ready" else None
        if artifact is None:
            return None
        candidates.append(artifact)
        candidate_by_utterance[cand[0]] = artifact
    segment_artifacts: dict[str, Artifact] = {}
    for u in json.loads(plan[2]):
        if u.get("voice_enabled", True):
            candidate = candidate_by_utterance.get(u.get("id"))
            if candidate is None:
                continue
            for sid in u.get("segment_ids", []):
                segment_artifacts[sid] = candidate
    return CurrentAIVoice(track, candidates, frozenset(segment_artifacts), segment_artifacts)


def carry_ai_voice_forward(
    conn: sqlite3.Connection,
    source_id: str,
    *,
    old_revision: int,
    new_revision: int,
    merged: Mapping[str, Sequence[str]] | None = None,
) -> None:
    """Keep the latest AI speech plan and its voice tracks current across an editor save
    that changed nothing that is said (layout, masks, style, or repeats merged into one line).

    `merged` maps each new line to the repeats it replaces. The voice stays only when it says
    them once: repeats voiced one by one would still be heard more than once."""
    plan = conn.execute(
        "SELECT revision, utterances FROM ai_speech_plans WHERE source_id=? AND editor_revision=? "
        "ORDER BY revision DESC LIMIT 1",
        (source_id, old_revision),
    ).fetchone()
    if plan is None:
        return
    utterances = json.loads(plan[1])
    for line_id, repeats in (merged or {}).items():
        old = set(repeats)
        saying = [u for u in utterances if old.intersection(u["segment_ids"])]
        if len(saying) != 1 or not old.issubset(saying[0]["segment_ids"]):
            return
        ids = saying[0]["segment_ids"]
        first = min(ids.index(i) for i in old)
        saying[0]["segment_ids"] = [
            *ids[:first],
            line_id,
            *(i for i in ids[first:] if i not in old),
        ]
    conn.execute(
        "UPDATE ai_speech_plans SET editor_revision=?, utterances=? "
        "WHERE source_id=? AND revision=?",
        (new_revision, json.dumps(utterances) if merged else plan[1], source_id, plan[0]),
    )
    conn.execute(
        "UPDATE ai_voice_tracks SET editor_revision=? "
        "WHERE source_id=? AND editor_revision=? AND speech_revision=?",
        (new_revision, source_id, old_revision, plan[0]),
    )


def final_voice_ready(conn: sqlite3.Connection, source: SourceVideo) -> bool:
    """Whether a final render would find a voice for the current subtitles: every voiced line
    has its own current voice in a current track, or the AI's current voice says it."""
    if source.active_extraction_id is None:
        return False
    names = name_region_ids(conn, source.id)
    voiced = {
        s.id for s in list_active_segments(conn, source.active_extraction_id) if is_voiced(s, names)
    }
    if not voiced:
        return True
    ai = current_ai_voice(conn, source=source, project_id=source.project_id)
    if ai is not None and voiced <= ai.segment_ids:
        return True
    # Without a saved track the check below cannot pass, and it reads every line's voice.
    if get_voice_track(conn, source.id) is None:
        return False
    return check_voice_dependencies(conn, source.id).ready
