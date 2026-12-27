from __future__ import annotations
import json, hashlib
from dataclasses import dataclass
from typing import Any
from frameflow.ai.recap_prompts import build_script_prompt, build_regeneration_prompt
from frameflow.ai.runtime import generate_turn
from frameflow.db.repositories.recap import insert_script_version
from frameflow.domain.recap import RecapScript
from frameflow.domain.enums import RecapScriptStatus
from frameflow.domain.types import new_id
from frameflow.domain.time import format_utc
from frameflow.errors import NotFound, ValidationFailed

@dataclass(frozen=True)
class ScriptValidation:
    valid: bool
    needs_review: bool
    blocking: bool
    errors: list[str]
    speed_factor: float = 1.0

def _segments(value: Any) -> list[dict]:
    if not isinstance(value, dict): raise ValidationFailed('Provider response must be an object')
    value=value.get('segments')
    if not isinstance(value,list) or not value: raise ValidationFailed('Provider response must contain non-empty segments JSON')
    out=[]
    for s in value:
        if not isinstance(s,dict) or set(s) != {'scene_id','start_ms','end_ms','text'} or not s['text'].strip() or not isinstance(s.get('scene_id'),str) or not isinstance(s.get('text'),str): raise ValidationFailed('Malformed script segment')
        if type(s.get('start_ms')) is not int or type(s.get('end_ms')) is not int or s['end_ms']<=s['start_ms']: raise ValidationFailed('Malformed segment timestamps')
        out.append(s)
    return out

def parse_provider_script(raw: str) -> list[dict]:
    try: return _segments(json.loads(raw))
    except (json.JSONDecodeError, TypeError): raise ValidationFailed('Provider returned malformed JSON') from None

def validate_script_segments(script: Any, scene_map: Any, duration_ms: int) -> ScriptValidation:
    segs = script.scene_segments if hasattr(script,'scene_segments') else script
    try: segs=_segments(segs)
    except ValidationFailed as e: return ScriptValidation(False,True,True,[str(e)])
    scenes = scene_map.get('scenes',scene_map) if isinstance(scene_map,dict) else scene_map
    allowed={str(s.get('id',s.get('scene_id'))) for s in scenes if isinstance(s,dict)}
    errors=[]
    if allowed:
        missing=allowed-{str(s['scene_id']) for s in segs}
        if missing: errors.append('Missing scene coverage: '+','.join(sorted(missing)))
    if any(s['end_ms']>duration_ms for s in segs): errors.append('Segment exceeds item duration')
    # Vietnamese narration budget: ~14 chars/sec, bounded 0.8..1.2 speed.
    speed=max(.8,min(1.2,sum(len(s['text']) for s in segs)/14))
    blocking=any(s['end_ms']>duration_ms for s in segs)
    return ScriptValidation(not errors, bool(errors), blocking, errors, speed)

def _turn_text(turn) -> str:
    msg=turn.assistant_message
    return msg.get('content','') if isinstance(msg,dict) else str(msg)

def _next_version(conn, item_id):
    row=conn.execute('SELECT COALESCE(MAX(version),0)+1 AS v FROM recap_scripts WHERE recap_item_id=?',(item_id,)).fetchone(); return row['v']

def draft_script(ctx, item_id: str, style: str, connection_id: str) -> RecapScript:
    row=ctx.db.connection().execute('SELECT * FROM recap_items WHERE id=?',(item_id,)).fetchone()
    if row is None: raise NotFound('Recap item not found')
    u=ctx.db.connection().execute('SELECT * FROM recap_understanding WHERE recap_item_id=?',(item_id,)).fetchone()
    if u is None: raise ValidationFailed('Understanding is required before script generation')
    scene_map=json.loads(u['scene_map_json']); scenes=scene_map.get('scenes',[]) if isinstance(scene_map,dict) else scene_map
    prompt=build_script_prompt(source_language=row['source_language'] or 'unknown', scenes=scenes, transcript={}, style=style)
    turn=generate_turn(ctx,connection_id,prompt,[],expected_revision=1); segments=_segments(json.loads(_turn_text(turn)))
    script=RecapScript(id=new_id(),recap_item_id=item_id,version=_next_version(ctx.db.connection(),item_id),language='vi',style=style,text=' '.join(s['text'] for s in segments),scene_segments={'segments': segments, 'raw_provider_text': _turn_text(turn)},model_id=connection_id,prompt_hash=hashlib.sha256(json.dumps(prompt,ensure_ascii=False).encode()).hexdigest(),created_at=format_utc(ctx.clock.now()))
    project_row=ctx.db.connection().execute('SELECT project_id FROM recap_projects WHERE id=?',(row['recap_project_id'],)).fetchone()
    with ctx.db.transaction() as tx: return insert_script_version(tx,project_row['project_id'], row['recap_project_id'],script)

def regenerate_script(ctx, script_id: str, instructions: str) -> RecapScript:
    from frameflow.db.repositories.recap import get_recap_script
    old=get_recap_script(ctx.db.connection(),script_id)
    if old is None: raise NotFound('Recap script not found')
    prompt=build_regeneration_prompt(old.scene_segments, instructions)
    connection_id=old.model_id
    if not connection_id: raise ValidationFailed('Script has no AI connection')
    turn=generate_turn(ctx,connection_id,prompt,[],expected_revision=1)
    segments=_segments(json.loads(_turn_text(turn)))
    row=ctx.db.connection().execute('SELECT recap_project_id FROM recap_items WHERE id=?',(old.recap_item_id,)).fetchone()
    script=RecapScript(id=new_id(),recap_item_id=old.recap_item_id,version=_next_version(ctx.db.connection(),old.recap_item_id),language='vi',style=old.style,text=' '.join(s['text'] for s in segments),scene_segments={'segments': segments, 'raw_provider_text': _turn_text(turn)},model_id=old.model_id,prompt_hash=hashlib.sha256(json.dumps(prompt,ensure_ascii=False).encode()).hexdigest(),created_at=format_utc(ctx.clock.now()))
    project_row=ctx.db.connection().execute('SELECT project_id FROM recap_projects WHERE id=?',(row['recap_project_id'],)).fetchone()
    with ctx.db.transaction() as tx: return insert_script_version(tx,project_row['project_id'],row['recap_project_id'],script)

def require_approved_script(ctx, item_id: str, script_id: str) -> RecapScript:
    from frameflow.db.repositories.recap import get_recap_script
    script=get_recap_script(ctx.db.connection(),script_id)
    if script is None or script.recap_item_id != item_id: raise NotFound('Recap script not found')
    if script.status != RecapScriptStatus.approved: raise ValidationFailed('Script approval is required before narration')
    return script
