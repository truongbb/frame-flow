from typing import Any
from frameflow.db.rows import decode, insert, select
from frameflow.domain.recap import RecapArtifact, RecapItem, RecapJob, RecapJobAttempt, RecapNarration, RecapProject, RecapRender, RecapScript, RecapUnderstanding

def create_recap_project(tx: Any, project: RecapProject) -> RecapProject: return insert(tx, "recap_projects", project)
def get_recap_project_for_project(conn: Any, project_id: str) -> RecapProject | None: return decode(RecapProject, conn.execute("SELECT * FROM recap_projects WHERE project_id=? ORDER BY created_at LIMIT 1", (project_id,)).fetchone())
def list_recap_items(conn: Any, recap_project_id: str) -> list[RecapItem]: return select(conn, "recap_items", RecapItem, "recap_project_id=?", (recap_project_id,), "ordinal")
def insert_recap_item(tx: Any, item: RecapItem) -> RecapItem: return insert(tx, "recap_items", item)
def update_recap_item_status(tx: Any, item_id: str, status: Any) -> RecapItem | None: return decode(RecapItem, tx.conn.execute("UPDATE recap_items SET status=?, revision=revision+1 WHERE id=? RETURNING *", (getattr(status, "value", status), item_id)).fetchone())
def insert_understanding(tx: Any, understanding: RecapUnderstanding) -> RecapUnderstanding: return insert(tx, "recap_understanding", understanding)
def insert_script_version(tx: Any, script: RecapScript) -> RecapScript: return insert(tx, "recap_scripts", script)
def insert_narration(tx: Any, narration: RecapNarration) -> RecapNarration: return insert(tx, "recap_narrations", narration)
def insert_recap_render(tx: Any, render: RecapRender) -> RecapRender: return insert(tx, "recap_renders", render)
def insert_recap_job(tx: Any, job: RecapJob) -> RecapJob: return insert(tx, "recap_jobs", job)
def claim_next_recap_job(tx: Any) -> RecapJob | None: return decode(RecapJob, tx.conn.execute("UPDATE recap_jobs SET status='running' WHERE id=(SELECT id FROM recap_jobs WHERE status='queued' ORDER BY created_at LIMIT 1) RETURNING *").fetchone())
def record_recap_attempt(tx: Any, attempt: RecapJobAttempt) -> RecapJobAttempt: return insert(tx, "recap_job_attempts", attempt)
