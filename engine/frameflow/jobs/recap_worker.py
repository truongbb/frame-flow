from __future__ import annotations
import threading,json
from dataclasses import dataclass
from frameflow.db.repositories.recap import claim_next_recap_job
from frameflow.jobs.handlers import CancelToken,JobCancelled
from .recap_handlers import default_handlers,RecapHandlerOutcome
@dataclass
class RecapWorker:
 db:object; clock:object|None=None; handlers:dict|None=None; publisher:object|None=None; app:object|None=None; work_dir:object|None=None
 def __post_init__(self): self.handlers=self.handlers or default_handlers(); self.lock=threading.Lock(); self.cancel_tokens={}
 def run_once(self):
  if not self.lock.acquire(False):return False
  try:
   with self.db.transaction() as tx: job=claim_next_recap_job(tx)
   if not job:return False
   token=CancelToken();self.cancel_tokens[job.id]=token
   started=job.created_at
   try:
    with self.db.transaction() as tx:
     if job.item_id:
      r=tx.conn.execute('SELECT revision FROM recap_items WHERE id=?',(job.item_id,)).fetchone()
      if not r or int(r[0])!=job.input_revision: raise RuntimeError('stale_revision')
     elif tx.conn.execute('SELECT revision FROM recap_projects WHERE id=?',(job.recap_project_id,)).fetchone()[0] != job.input_revision: raise RuntimeError('stale_revision')
    result=self.handlers[job.stage](type('C',(),{'job':job,'cancel':token,'db':self.db,'app':getattr(self,'app',None),'work_dir':getattr(self,'work_dir',None),'run_subprocess':getattr(self,'run_subprocess',None)})())
    if not isinstance(result,RecapHandlerOutcome):result=RecapHandlerOutcome(checkpoint=result)
    status={'completed':'completed','needs_review':'needs_review'}.get(result.state,'failed')
    with self.db.transaction() as tx:
     current=tx.conn.execute('SELECT status FROM recap_jobs WHERE id=?',(job.id,)).fetchone()
     if current and current[0]=='cancelled': status='cancelled'
     if result.publish and status=='completed': result.publish(tx)
     tx.conn.execute('UPDATE recap_jobs SET status=?, checkpoint_artifact_id=COALESCE(?,checkpoint_artifact_id) WHERE id=?',(status, (result.checkpoint or {}).get('artifact_id') if isinstance(result.checkpoint,dict) else None, job.id))
     attempt=(tx.conn.execute('SELECT COALESCE(MAX(attempt_number),0)+1 FROM recap_job_attempts WHERE job_id=?',(job.id,)).fetchone()[0])
     tx.conn.execute("INSERT INTO recap_job_attempts(id,job_id,attempt_number,status,provider_request_id,result_state_json,started_at,finished_at,error_code) VALUES(?,?,?,?,?,?,?,?,?)",(job.id+'-'+str(attempt),job.id,attempt,status,result.provider_request_id,json.dumps({'checkpoint':result.checkpoint}),started,tx.now_iso,result.error_code))
    return True
   except JobCancelled:
    with self.db.transaction() as tx:tx.conn.execute("UPDATE recap_jobs SET status='cancelled' WHERE id=?",(job.id,));return True
   except Exception as exc:
    with self.db.transaction() as tx:
     tx.conn.execute("UPDATE recap_jobs SET status='failed' WHERE id=?",(job.id,))
     tx.conn.execute("INSERT OR IGNORE INTO recap_job_attempts(id,job_id,attempt_number,status,error_code,started_at,finished_at,result_state_json) VALUES(?,?,?,?,?,?,?,?)",(job.id+'-'+str(attempt),job.id,attempt,'failed',str(exc),started,tx.now_iso,'{}'))
    return True
   finally:self.cancel_tokens.pop(job.id,None)
  finally:self.lock.release()
 def cancel(self,jid):
  if jid in self.cancel_tokens:self.cancel_tokens[jid].cancel()
