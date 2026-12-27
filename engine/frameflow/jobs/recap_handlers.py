from dataclasses import dataclass
@dataclass(frozen=True)
class RecapHandlerOutcome:
 state:str='completed'; checkpoint:object=None; error_code:str|None=None; provider_request_id:str|None=None
def default_handlers(): return {s:(lambda ctx: RecapHandlerOutcome()) for s in ('import','understand','script','narration','clip_render','assemble')}
