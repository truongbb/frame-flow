from dataclasses import dataclass
@dataclass(frozen=True)
class RecapHandlerOutcome:
 state:str='completed'; checkpoint:object=None; error_code:str|None=None; provider_request_id:str|None=None
def _waiting(ctx): return RecapHandlerOutcome(state='needs_review', error_code='not_implemented')
def default_handlers(): return {s:_waiting for s in ('understand','script','narration','clip_render','assemble')}
