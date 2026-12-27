from __future__ import annotations
import threading
from dataclasses import dataclass
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.db.repositories.recap import claim_next_recap_job
from .recap_handlers import default_handlers, RecapHandlerOutcome
@dataclass
class RecapWorker:
 db: object
 clock: object|None=None
 handlers: dict|None=None
 publisher: object|None=None
 def __post_init__(self): self.handlers=self.handlers or default_handlers(); self.lock=threading.Lock(); self.cancel_tokens={}
 def run_once(self)->bool:
  if not self.lock.acquire(False): return False
  try:
   with self.db.transaction() as tx: job=claim_next_recap_job(tx)
   if not job:return False
   token=CancelToken(); self.cancel_tokens[job.id]=token
   try:
    with self.db.transaction() as tx:
     if job.item_id:
      row=tx.conn.execute('SELECT revision FROM recap_items WHERE id=?',(job.item_id,)).fetchone()
      if row is None or int(row[0])!=job.input_revision: raise RuntimeError('stale_revision')
    result=self.handlers[job.stage](type('RecapContext',(),{'job':job,'cancel':token,'db':self.db})())
    if not isinstance(result,RecapHandlerOutcome): result=RecapHandlerOutcome(checkpoint=result)
    status='completed' if result.state=='completed' else ('needs_review' if result.state=='needs_review' else 'failed')
    with self.db.transaction() as tx: tx.conn.execute('UPDATE recap_jobs SET status=? WHERE id=?',(status,job.id))
    return True
   except JobCancelled:
    with self.db.transaction() as tx: tx.conn.execute("UPDATE recap_jobs SET status='cancelled' WHERE id=?",(job.id,)); return True
   except Exception:
    with self.db.transaction() as tx: tx.conn.execute("UPDATE recap_jobs SET status='failed' WHERE id=?",(job.id,)); return True
   finally:self.cancel_tokens.pop(job.id,None)
  finally:self.lock.release()
 def cancel(self,job_id):
  if job_id in self.cancel_tokens:self.cancel_tokens[job_id].cancel()
