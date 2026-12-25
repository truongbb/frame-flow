CREATE TABLE voices(id TEXT PRIMARY KEY,name TEXT NOT NULL,rel_path TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,transcript TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
CHECK (length(name) BETWEEN 1 AND 120),
CHECK (size_bytes>=0),
CHECK (length(transcript) BETWEEN 1 AND 500),
CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'));
INSERT INTO voices(id,name,rel_path,sha256,size_bytes,transcript,created_at,updated_at)
SELECT pa.id,
COALESCE(NULLIF(substr((SELECT MIN(NULLIF(trim(p.name),'')) FROM presets p WHERE json_extract(p.voice_json,'$.reference_asset_id')=pa.id),1,120),''),'Giọng mẫu'),
pa.rel_path,pa.sha256,pa.size_bytes,pa.transcript,pa.created_at,pa.created_at
FROM preset_assets pa
WHERE pa.kind='voice_reference'
AND length(pa.transcript) BETWEEN 1 AND 500
AND EXISTS (SELECT 1 FROM presets p WHERE json_extract(p.voice_json,'$.reference_asset_id')=pa.id);
DELETE FROM preset_assets WHERE id IN (SELECT id FROM voices);
