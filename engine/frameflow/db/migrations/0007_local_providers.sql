-- frameflow:foreign-keys-off
-- Local providers: reference voices. Preset assets and project artifacts gain the kind
-- 'voice_reference'; preset assets gain a transcript (required for that kind, null otherwise).
-- SQLite cannot alter a CHECK constraint, so both tables are rebuilt with the documented
-- 12-step procedure (foreign keys off, then foreign_key_check before commit).
CREATE TABLE preset_assets_v7(id TEXT PRIMARY KEY,owner_preset_id TEXT,kind TEXT NOT NULL,rel_path TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,created_at TEXT NOT NULL,transcript TEXT,FOREIGN KEY(owner_preset_id) REFERENCES presets(id) ON DELETE SET NULL,
CHECK (kind IN ('watermark','font','voice_reference')),
CHECK (size_bytes>=0),
CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK ((kind='voice_reference' AND transcript IS NOT NULL AND length(transcript) BETWEEN 1 AND 500) OR (kind<>'voice_reference' AND transcript IS NULL)));
INSERT INTO preset_assets_v7(id,owner_preset_id,kind,rel_path,sha256,size_bytes,created_at,transcript)
SELECT id,owner_preset_id,kind,rel_path,sha256,size_bytes,created_at,NULL FROM preset_assets;
DROP TABLE preset_assets;
ALTER TABLE preset_assets_v7 RENAME TO preset_assets;
CREATE TABLE artifacts_v7(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,source_video_id TEXT,kind TEXT NOT NULL,path TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,producer_step TEXT NOT NULL,producer_config_hash TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ready',created_at TEXT NOT NULL,UNIQUE(project_id,path),FOREIGN KEY(project_id) REFERENCES projects(id),
CHECK (kind IN ('source','proxy','thumbnail','vocals','background','extraction','translation','voice','voice_track','subtitle','watermark','font','snapshot','render','manifest','voice_reference')),
CHECK (size_bytes>=0),
CHECK (status IN ('ready','stale')),
CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
FOREIGN KEY(source_video_id) REFERENCES source_videos(id));
INSERT INTO artifacts_v7(id,project_id,source_video_id,kind,path,sha256,size_bytes,producer_step,producer_config_hash,status,created_at)
SELECT id,project_id,source_video_id,kind,path,sha256,size_bytes,producer_step,producer_config_hash,status,created_at FROM artifacts;
DROP TABLE artifacts;
ALTER TABLE artifacts_v7 RENAME TO artifacts;
CREATE INDEX artifacts_producer ON artifacts(project_id, producer_step, producer_config_hash, status);
