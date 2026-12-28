-- AI auto is the only workflow: the manual and AI-review modes are gone.
-- Per-video modes and the Settings default fall back to ai_auto; old AI runs keep their rows
-- (they now read as AI auto runs).
UPDATE source_videos SET workflow_mode='ai_auto' WHERE workflow_mode IN ('manual', 'ai_review');
UPDATE workflow_settings SET value_json=json_remove(value_json, '$.default_mode')
WHERE json_extract(value_json, '$.default_mode') IS NOT NULL;
UPDATE ai_runs SET mode='ai_auto' WHERE mode IN ('manual_tab', 'ai_review');
