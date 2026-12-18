CREATE TABLE ai_connections (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    provider TEXT NOT NULL,
    protocol TEXT NOT NULL CHECK (protocol IN ('gemini_native', 'openai_chat_completions')),
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    timeout_s REAL NOT NULL CHECK (timeout_s BETWEEN 1 AND 300),
    revision INTEGER NOT NULL CHECK (revision > 0),
    credential_ref TEXT,
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    probe_status TEXT NOT NULL DEFAULT 'untested',
    updated_at TEXT NOT NULL
);
