from __future__ import annotations

"""Validated source/narration mix snapshots and a two-input FFmpeg graph."""

import json
from sqlite3 import Connection
from typing import TYPE_CHECKING, Annotated

from pydantic import Field, ValidationError

from frameflow.api.schemas.common import ApiModel
from frameflow.errors import NotFound, ValidationFailed
from frameflow.services.recap.jobs import require_enabled

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

Gain = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class MixOptions(ApiModel):
    original_volume: Gain = 1.0
    narration_volume: Gain = 1.0
    original_muted: bool = False
    ducking: bool = True


class MixSpec(MixOptions):
    item_id: str

    def as_dict(self) -> dict[str, object]:
        return self.model_dump(mode="json")

    def ffmpeg_filter(self, *, has_original: bool = True) -> str:
        """Input 0 is always the video. Input 1 is the voice WAV, even for silent video."""
        narration = f"[1:a]volume={self.narration_volume:.6f}"
        if not has_original:
            return narration + "[aout]"
        source = 0 if self.original_muted else self.original_volume
        graph = f"[0:a]volume={source:.6f}[orig];"
        if self.ducking and source and self.narration_volume:
            graph += (
                f"{narration},asplit=2[narr][key];"
                "[orig][key]sidechaincompress=threshold=0.02:ratio=6:attack=10:release=250[bed];"
                "[bed]"
            )
        else:
            graph += f"{narration}[narr];[orig]"
        return graph + "[narr]amix=inputs=2:duration=longest:normalize=0[aout]"


def build_mix_spec(
    item_id: str,
    original_volume: float = 1.0,
    narration_volume: float = 1.0,
    muted: bool = False,
    ducking: bool = True,
) -> MixSpec:
    try:
        spec = MixSpec(
            item_id=item_id,
            original_volume=original_volume,
            narration_volume=narration_volume,
            original_muted=muted,
            ducking=ducking,
        )
    except ValidationError:
        raise ValidationFailed("Use volumes between 0 and 1 and boolean mix switches") from None
    return spec.model_copy(update={"original_volume": 0.0}) if muted else spec


def mix_for_item(conn: Connection, recap_id: str, item_id: str) -> MixSpec:
    row = conn.execute(
        """SELECT p.settings_json FROM recap_projects p JOIN recap_items i
        ON i.recap_project_id=p.id WHERE p.id=? AND i.id=?""",
        (recap_id, item_id),
    ).fetchone()
    if not row:
        raise NotFound("Recap item not found")
    saved = json.loads(row[0]).get("mix", {}).get(item_id, {})
    return MixSpec.model_validate({**saved, "item_id": item_id})


def save_mix(ctx: AppContext, recap_id: str, item_id: str, body: MixOptions) -> MixSpec:
    require_enabled(ctx)
    spec = build_mix_spec(
        item_id, body.original_volume, body.narration_volume, body.original_muted, body.ducking
    )
    with ctx.db.transaction() as tx:
        if mix_for_item(tx.conn, recap_id, item_id) != spec:
            tx.conn.execute(
                """UPDATE recap_projects SET settings_json=json_set(settings_json,?,json(?)),
                revision=revision+1,updated_at=? WHERE id=?""",
                (f"$.mix.{item_id}", spec.model_dump_json(), tx.now_iso, recap_id),
            )
            tx.conn.execute(
                "UPDATE recap_renders SET status='stale' WHERE recap_item_id=?", (item_id,)
            )
            tx.conn.execute(
                "UPDATE recap_timelines SET status='stale' WHERE recap_project_id=?", (recap_id,)
            )
            tx.conn.execute(
                """UPDATE recap_items SET revision=revision+1,
                status=CASE WHEN status='rendered' THEN 'narrated' ELSE status END WHERE id=?""",
                (item_id,),
            )
    return spec
