-- frameflow:foreign-keys-off
-- TikTok, Facebook and YouTube sources, and added music as a project asset.
-- SQLite cannot alter a CHECK constraint, so the three tables are rebuilt with the documented
-- 12-step procedure (foreign keys off, then foreign_key_check).
CREATE TABLE source_videos_v20(id TEXT PRIMARY KEY,batch_id TEXT,project_id TEXT NOT NULL,platform TEXT NOT NULL,source_ref TEXT NOT NULL,platform_source_id TEXT,source_hash TEXT,source_path TEXT,proxy_path TEXT,thumbnail_path TEXT,duration_ms INTEGER,width INTEGER,height INTEGER,frame_rate REAL,source_status TEXT NOT NULL,preset_id TEXT,preset_revision INTEGER,localization_settings_json TEXT,active_extraction_id TEXT,editor_revision INTEGER NOT NULL,separation_artifact_ids_json TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,title TEXT,error_code TEXT,duplicate_of_source_id TEXT, workflow_mode TEXT
    CHECK (workflow_mode IS NULL OR workflow_mode IN ('manual', 'ai_review', 'ai_auto')), workflow_note TEXT, workflow_blocked TEXT, voice_engine TEXT
    CHECK (voice_engine IS NULL OR voice_engine IN ('f5', 'vizip', 'vieneu')),FOREIGN KEY(project_id) REFERENCES projects(id),
CHECK (platform IN ('bilibili','douyin','rednote','tiktok','facebook','youtube','local')),
CHECK (duration_ms IS NULL OR duration_ms>=0),
CHECK (width IS NULL OR width>0),
CHECK (height IS NULL OR height>0),
CHECK (frame_rate IS NULL OR frame_rate>0),
CHECK (source_status IN ('queued','downloading','downloaded','failed')),
CHECK (preset_revision IS NULL OR preset_revision>0),
CHECK (localization_settings_json IS NULL OR json_valid(localization_settings_json)),
CHECK (editor_revision>0),
CHECK (separation_artifact_ids_json IS NULL OR json_valid(separation_artifact_ids_json)),
CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
FOREIGN KEY(batch_id) REFERENCES batches(id),
FOREIGN KEY(duplicate_of_source_id) REFERENCES source_videos(id));
INSERT INTO source_videos_v20(id,batch_id,project_id,platform,source_ref,platform_source_id,source_hash,source_path,proxy_path,thumbnail_path,duration_ms,width,height,frame_rate,source_status,preset_id,preset_revision,localization_settings_json,active_extraction_id,editor_revision,separation_artifact_ids_json,created_at,updated_at,title,error_code,duplicate_of_source_id,workflow_mode,workflow_note,workflow_blocked,voice_engine)
SELECT id,batch_id,project_id,platform,source_ref,platform_source_id,source_hash,source_path,proxy_path,thumbnail_path,duration_ms,width,height,frame_rate,source_status,preset_id,preset_revision,localization_settings_json,active_extraction_id,editor_revision,separation_artifact_ids_json,created_at,updated_at,title,error_code,duplicate_of_source_id,workflow_mode,workflow_note,workflow_blocked,voice_engine FROM source_videos;
DROP TABLE source_videos;
ALTER TABLE source_videos_v20 RENAME TO source_videos;
CREATE UNIQUE INDEX source_identity ON source_videos(project_id,platform,platform_source_id) WHERE platform_source_id IS NOT NULL;
CREATE UNIQUE INDEX source_hash_identity ON source_videos(project_id,source_hash) WHERE source_hash IS NOT NULL;
CREATE INDEX source_videos_project_created ON source_videos(project_id,created_at DESC,id DESC);
CREATE INDEX source_videos_project_ref ON source_videos(project_id,platform,source_ref);
CREATE INDEX source_videos_batch ON source_videos(batch_id);
CREATE TABLE source_credentials_v20(platform TEXT PRIMARY KEY,kind TEXT NOT NULL,encrypted_path TEXT NOT NULL,imported_at TEXT NOT NULL,last_success_at TEXT,last_failure_at TEXT,last_failure_code TEXT,status TEXT NOT NULL,
CHECK (platform IN ('bilibili','douyin','rednote','tiktok','facebook','youtube')),
CHECK (kind IN ('cookies_txt')),
CHECK (imported_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (last_success_at IS NULL OR last_success_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (last_failure_at IS NULL OR last_failure_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (status IN ('unverified','working','failing')));
INSERT INTO source_credentials_v20(platform,kind,encrypted_path,imported_at,last_success_at,last_failure_at,last_failure_code,status)
SELECT platform,kind,encrypted_path,imported_at,last_success_at,last_failure_at,last_failure_code,status FROM source_credentials;
DROP TABLE source_credentials;
ALTER TABLE source_credentials_v20 RENAME TO source_credentials;
CREATE TABLE artifacts_v20(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,source_video_id TEXT,kind TEXT NOT NULL,path TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,producer_step TEXT NOT NULL,producer_config_hash TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ready',created_at TEXT NOT NULL,UNIQUE(project_id,path),FOREIGN KEY(project_id) REFERENCES projects(id),
CHECK (kind IN ('source','proxy','thumbnail','vocals','background','extraction','translation','voice','voice_track','subtitle','watermark','font','music','snapshot','render','manifest','voice_reference')),
CHECK (size_bytes>=0),
CHECK (status IN ('ready','stale')),
CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
FOREIGN KEY(source_video_id) REFERENCES source_videos(id));
INSERT INTO artifacts_v20(id,project_id,source_video_id,kind,path,sha256,size_bytes,producer_step,producer_config_hash,status,created_at)
SELECT id,project_id,source_video_id,kind,path,sha256,size_bytes,producer_step,producer_config_hash,status,created_at FROM artifacts;
DROP TABLE artifacts;
ALTER TABLE artifacts_v20 RENAME TO artifacts;
CREATE INDEX artifacts_producer ON artifacts(project_id, producer_step, producer_config_hash, status);
