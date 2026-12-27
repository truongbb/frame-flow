from __future__ import annotations
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Sequence

@dataclass(frozen=True)
class Scene:
    start_ms:int; end_ms:int; cue_start:int=0; cue_end:int=0; confidence:float=1.0
    def to_dict(self): return asdict(self)
def build_scene_map(video_path: str|Path, cues: Sequence[object]) -> list[Scene]:
    """Build deterministic scenes from timestamp cues. Cue gaps become boundaries."""
    vals=[]
    for c in cues:
        s=getattr(c,'start_ms', c.get('start_ms',0) if isinstance(c,dict) else 0); e=getattr(c,'end_ms', c.get('end_ms',s) if isinstance(c,dict) else s)
        if e>s: vals.append((int(s),int(e)))
    if not vals: return []
    vals.sort(); out=[]; start,end=vals[0]; cs=0
    for i,(s,e) in enumerate(vals[1:],1):
        if s-end>1500:
            out.append(Scene(start,end,cs,i,0.65)); start=s; cs=i
        end=max(end,e)
    out.append(Scene(start,end,cs,len(vals),0.65 if len(out)==0 else 0.8))
    return out

def sample_frames(video_path, ffmpeg, run, duration_ms):
    return []
