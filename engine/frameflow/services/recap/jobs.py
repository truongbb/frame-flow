from frameflow.db.repositories.recap import insert_recap_job
from frameflow.domain.recap import RecapJob
from frameflow.domain.types import new_id
def enqueue_recap_stage(tx,project_id,recap_id,item_id,stage,input_hash):
 if stage not in {'import','understand','script','narration','clip_render','assemble'}: raise ValueError(stage)
 rev=1
 if item_id:
  row=tx.conn.execute('SELECT revision FROM recap_items WHERE id=? AND recap_project_id=?',(item_id,recap_id)).fetchone()
  if not row: raise ValueError('recap item not found')
  rev=row[0]
 return insert_recap_job(tx,RecapJob(id=new_id(),project_id=project_id,recap_project_id=recap_id,item_id=item_id,stage=stage,input_revision=rev,input_hash=input_hash,created_at=tx.now_iso))

def cancel_recap_job(ctx, recap_id: str, job_id: str):
    worker=getattr(ctx,'recap_worker',None)
    if worker: worker.cancel(job_id)
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE recap_jobs SET status='cancelled' WHERE id=? AND recap_project_id=? AND status IN ('queued','running')",(job_id,recap_id))

def retry_recap_job(ctx, recap_id: str, job_id: str):
    with ctx.db.transaction() as tx:
        row=tx.conn.execute("SELECT * FROM recap_jobs WHERE id=? AND recap_project_id=?",(job_id,recap_id)).fetchone()
        if not row: return None
        tx.conn.execute("UPDATE recap_jobs SET status='queued' WHERE id=?",(job_id,))
        return job_id

def resume_recap_item(ctx, item_id: str):
    with ctx.db.transaction() as tx:
        row=tx.conn.execute("SELECT id FROM recap_jobs WHERE item_id=? AND status IN ('failed','cancelled') ORDER BY created_at DESC LIMIT 1",(item_id,)).fetchone()
        if row: tx.conn.execute("UPDATE recap_jobs SET status='queued' WHERE id=?",(row[0],))
        return row[0] if row else None
