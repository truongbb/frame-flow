CREATE TABLE IF NOT EXISTS recap_projects(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),name TEXT NOT NULL,language TEXT NOT NULL,status TEXT NOT NULL,settings_json TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,CHECK(json_valid(settings_json)),CHECK(revision>0));
CREATE UNIQUE INDEX IF NOT EXISTS recap_projects_project_name ON recap_projects(project_id,name);
CREATE TABLE IF NOT EXISTS recap_items(id TEXT PRIMARY KEY,recap_project_id TEXT NOT NULL REFERENCES recap_projects(id),ordinal INTEGER NOT NULL,source_kind TEXT NOT NULL,source_url TEXT,source_artifact_id TEXT,duration_ms INTEGER,source_language TEXT,status TEXT NOT NULL,error_code TEXT,error_message TEXT,revision INTEGER NOT NULL DEFAULT 1,CHECK(revision>0));
CREATE INDEX IF NOT EXISTS recap_items_project_ordinal ON recap_items(recap_project_id,ordinal);
CREATE TABLE IF NOT EXISTS recap_understanding(recap_item_id TEXT PRIMARY KEY REFERENCES recap_items(id),transcript_artifact_id TEXT,scene_map_json TEXT NOT NULL,model_id TEXT NOT NULL,config_hash TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,CHECK(json_valid(scene_map_json)),CHECK(revision>0));
CREATE TABLE IF NOT EXISTS recap_scripts(id TEXT PRIMARY KEY,recap_item_id TEXT NOT NULL REFERENCES recap_items(id),version INTEGER NOT NULL,language TEXT NOT NULL,style TEXT NOT NULL,text TEXT NOT NULL,scene_segments_json TEXT NOT NULL,model_id TEXT,prompt_hash TEXT,status TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(recap_item_id,version));
CREATE TABLE IF NOT EXISTS recap_narrations(id TEXT PRIMARY KEY,recap_item_id TEXT NOT NULL REFERENCES recap_items(id),script_id TEXT NOT NULL REFERENCES recap_scripts(id),voice_id TEXT NOT NULL,audio_artifact_id TEXT,speed REAL NOT NULL,pitch REAL NOT NULL,volume REAL NOT NULL,duration_ms INTEGER,status TEXT NOT NULL,config_hash TEXT);
CREATE TABLE IF NOT EXISTS recap_renders(id TEXT PRIMARY KEY,recap_item_id TEXT NOT NULL REFERENCES recap_items(id),narration_id TEXT NOT NULL REFERENCES recap_narrations(id),mix_config_json TEXT NOT NULL,output_artifact_id TEXT,status TEXT NOT NULL,render_snapshot_hash TEXT,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recap_timelines(recap_project_id TEXT NOT NULL REFERENCES recap_projects(id),version INTEGER NOT NULL,item_order_json TEXT NOT NULL,transition_config_json TEXT NOT NULL,output_artifact_id TEXT,status TEXT NOT NULL,PRIMARY KEY(recap_project_id,version));
CREATE TABLE IF NOT EXISTS recap_artifacts(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),recap_project_id TEXT NOT NULL REFERENCES recap_projects(id),item_id TEXT,kind TEXT NOT NULL,rel_path TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,status TEXT NOT NULL,UNIQUE(project_id,rel_path));
CREATE TABLE IF NOT EXISTS recap_jobs(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),recap_project_id TEXT NOT NULL REFERENCES recap_projects(id),item_id TEXT,stage TEXT NOT NULL,input_revision INTEGER NOT NULL,input_hash TEXT,status TEXT NOT NULL,checkpoint_artifact_id TEXT,created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS recap_jobs_queue ON recap_jobs(status,created_at);
CREATE TABLE IF NOT EXISTS recap_job_attempts(id TEXT PRIMARY KEY,job_id TEXT NOT NULL REFERENCES recap_jobs(id),attempt_number INTEGER NOT NULL,status TEXT NOT NULL,provider_request_id TEXT,result_state_json TEXT,started_at TEXT NOT NULL,finished_at TEXT,error_code TEXT,UNIQUE(job_id,attempt_number));

CREATE TRIGGER IF NOT EXISTS recap_script_version_immutable
BEFORE UPDATE ON recap_scripts
BEGIN
    SELECT RAISE(ABORT, 'Recap script versions are immutable');
END;
