-- frameflow:foreign-keys-off
-- M2 sources: title/error/duplicate columns, RedNote platform, paging indexes.
-- SQLite cannot alter a CHECK constraint, so source_videos and source_credentials are
-- rebuilt with the documented 12-step procedure (foreign keys off, then foreign_key_check).
CREATE TABLE source_videos_m2(id TEXT PRIMARY KEY,batch_id TEXT,project_id TEXT NOT NULL,platform TEXT NOT NULL,source_ref TEXT NOT NULL,platform_source_id TEXT,source_hash TEXT,source_path TEXT,proxy_path TEXT,thumbnail_path TEXT,duration_ms INTEGER,width INTEGER,height INTEGER,frame_rate REAL,source_status TEXT NOT NULL,preset_id TEXT,preset_revision INTEGER,localization_settings_json TEXT,active_extraction_id TEXT,editor_revision INTEGER NOT NULL,separation_artifact_ids_json TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,title TEXT,error_code TEXT,duplicate_of_source_id TEXT,FOREIGN KEY(project_id) REFERENCES projects(id),
CHECK (platform IN ('bilibili','douyin','rednote','local')),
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
INSERT INTO source_videos_m2(id,batch_id,project_id,platform,source_ref,platform_source_id,source_hash,source_path,proxy_path,thumbnail_path,duration_ms,width,height,frame_rate,source_status,preset_id,preset_revision,localization_settings_json,active_extraction_id,editor_revision,separation_artifact_ids_json,created_at,updated_at)
SELECT id,batch_id,project_id,platform,source_ref,platform_source_id,source_hash,source_path,proxy_path,thumbnail_path,duration_ms,width,height,frame_rate,source_status,preset_id,preset_revision,localization_settings_json,active_extraction_id,editor_revision,separation_artifact_ids_json,created_at,updated_at FROM source_videos;
DROP TABLE source_videos;
ALTER TABLE source_videos_m2 RENAME TO source_videos;
CREATE UNIQUE INDEX source_identity ON source_videos(project_id,platform,platform_source_id) WHERE platform_source_id IS NOT NULL;
CREATE UNIQUE INDEX source_hash_identity ON source_videos(project_id,source_hash) WHERE source_hash IS NOT NULL;
CREATE INDEX source_videos_project_created ON source_videos(project_id,created_at DESC,id DESC);
CREATE INDEX source_videos_project_ref ON source_videos(project_id,platform,source_ref);
CREATE INDEX source_videos_batch ON source_videos(batch_id);
CREATE TABLE source_credentials_m2(platform TEXT PRIMARY KEY,kind TEXT NOT NULL,encrypted_path TEXT NOT NULL,imported_at TEXT NOT NULL,last_success_at TEXT,last_failure_at TEXT,last_failure_code TEXT,status TEXT NOT NULL,
CHECK (platform IN ('bilibili','douyin','rednote')),
CHECK (kind IN ('cookies_txt')),
CHECK (imported_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (last_success_at IS NULL OR last_success_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (last_failure_at IS NULL OR last_failure_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (status IN ('unverified','working','failing')));
INSERT INTO source_credentials_m2 SELECT * FROM source_credentials WHERE platform IN ('bilibili','douyin');
DROP TABLE source_credentials;
ALTER TABLE source_credentials_m2 RENAME TO source_credentials;
CREATE INDEX IF NOT EXISTS jobs_source ON jobs(source_video_id,created_at);
-- One record per tool version; a different build of a recorded version is a conflict.
CREATE UNIQUE INDEX tool_install_version ON tool_installs(tool,version);
