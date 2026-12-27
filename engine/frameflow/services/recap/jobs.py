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
