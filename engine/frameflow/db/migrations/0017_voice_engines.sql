ALTER TABLE source_videos ADD COLUMN voice_engine TEXT
    CHECK (voice_engine IS NULL OR voice_engine IN ('f5', 'vizip', 'vieneu'));
UPDATE source_videos SET voice_engine = 'f5';
ALTER TABLE source_voice_tracks ADD COLUMN voice_engine TEXT;
UPDATE source_voice_tracks SET voice_engine = 'f5';
ALTER TABLE ai_voice_tracks ADD COLUMN voice_engine TEXT;
UPDATE ai_voice_tracks SET voice_engine = 'f5';
ALTER TABLE ai_runs ADD COLUMN voice_engine TEXT;
