import sqlite3
from frameflow.db.connection import Transaction
from frameflow.db.rows import get, insert, select, decode
from frameflow.domain.recap import *

def create_recap_project(tx, project): return insert(tx,'recap_projects',project)
def get_recap_project_for_project(conn, project_id): return decode(RecapProject, conn.execute('SELECT * FROM recap_projects WHERE project_id=? ORDER BY created_at LIMIT 1',(project_id,)).fetchone())
def list_recap_items(conn, recap_project_id): return select(conn,'recap_items',RecapItem,'recap_project_id=?',(recap_project_id,),'ordinal')
def insert_recap_item(tx,item): return insert(tx,'recap_items',item)
def update_recap_item_status(tx,item_id,status):
 row=tx.conn.execute('UPDATE recap_items SET status=?, revision=revision+1 WHERE id=? RETURNING *',(status.value if hasattr(status,'value') else status,item_id)).fetchone(); return decode(RecapItem,row)
def insert_script_version(tx,script): return insert(tx,'recap_scripts',script)
def insert_narration(tx,narration): return insert(tx,'recap_narrations',narration)
def insert_recap_render(tx,render): return insert(tx,'recap_renders',render)
def insert_recap_job(tx,job): return insert(tx,'recap_jobs',job)
def claim_next_recap_job(tx):
 row=tx.conn.execute("UPDATE recap_jobs SET status='running' WHERE id=(SELECT id FROM recap_jobs WHERE status='queued' ORDER BY created_at LIMIT 1) RETURNING *").fetchone(); return decode(RecapJob,row)
def record_recap_attempt(tx,attempt): return insert(tx,'recap_job_attempts',attempt)
