from __future__ import annotations
from dataclasses import dataclass, asdict
from hashlib import sha256
from typing import Any, Sequence
from .language import detect_source_language
from .scenes import Scene, build_scene_map
@dataclass(frozen=True)
class TranscriptCue:
    start_ms:int; end_ms:int; text:str; confidence:float|None=None
@dataclass(frozen=True)
class UnderstandingResult:
    transcript:list[TranscriptCue]; language:str; scenes:list[Scene]; status:str='complete'; model_id:str='deterministic'; config_hash:str=''
    def to_dict(self): return {'transcript':[asdict(x) for x in self.transcript],'language':self.language,'scenes':[x.to_dict() for x in self.scenes],'status':self.status,'model_id':self.model_id,'config_hash':self.config_hash}
def understand_item(ctx: Any, item_id: str) -> UnderstandingResult:
    """Deterministic adapter. Context may provide ``transcript_cues`` or ``cues`` for local jobs/tests."""
    raw=getattr(ctx,'transcript_cues',None) or getattr(ctx,'cues',None) or []
    cues=[TranscriptCue(int(getattr(c,'start_ms',c.get('start_ms',0))),int(getattr(c,'end_ms',c.get('end_ms',0))),str(getattr(c,'text',c.get('text',''))),getattr(c,'confidence',c.get('confidence')) if isinstance(c,dict) else getattr(c,'confidence',None)) for c in raw]
    cues=[c for c in cues if c.text.strip()]
    transcript=' '.join(c.text for c in cues)
    lang=detect_source_language(transcript)
    scenes=build_scene_map(getattr(ctx,'video_path',''),cues)
    low=not cues or (scenes and min((s.confidence for s in scenes),default=0)<0.7)
    status='needs_review' if low else 'complete'
    digest=sha256((lang+'|'+transcript).encode()).hexdigest()
    return UnderstandingResult(cues,lang,scenes,status,config_hash=digest)
