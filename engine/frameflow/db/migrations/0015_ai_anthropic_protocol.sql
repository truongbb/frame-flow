-- frameflow:foreign-keys-off
CREATE TABLE ai_connections_new (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    provider TEXT NOT NULL,
    protocol TEXT NOT NULL CHECK (protocol IN ('gemini_native', 'openai_chat_completions', 'anthropic_messages')),
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    timeout_s REAL NOT NULL CHECK (timeout_s BETWEEN 1 AND 300),
    revision INTEGER NOT NULL CHECK (revision > 0),
    credential_ref TEXT,
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    probe_status TEXT NOT NULL DEFAULT 'untested',
    probe_detail TEXT,
    updated_at TEXT NOT NULL
);
INSERT INTO ai_connections_new
SELECT id, label, provider, protocol, base_url, model, timeout_s, revision,
       credential_ref, capabilities_json, probe_status, probe_detail, updated_at
FROM ai_connections;
DROP TABLE ai_connections;
ALTER TABLE ai_connections_new RENAME TO ai_connections;
