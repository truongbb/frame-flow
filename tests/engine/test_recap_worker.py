from frameflow.jobs.recap_worker import RecapWorker
from frameflow.jobs.recap_handlers import RecapHandlerOutcome

class Tx:
    def __init__(self): self.conn=self
    def execute(self,*a): return self
    def fetchone(self): return None
class DB:
    def transaction(self):
        class C:
            def __enter__(s): return Tx()
            def __exit__(s,*a): pass
        return C()

def test_worker_has_frozen_stages_and_runs_empty_queue():
    w=RecapWorker(DB())
    assert set(w.handlers)=={'import','understand','script','narration','clip_render','assemble'}
    assert w.run_once() is False

def test_handler_outcome_contract():
    assert RecapHandlerOutcome().state == 'completed'
