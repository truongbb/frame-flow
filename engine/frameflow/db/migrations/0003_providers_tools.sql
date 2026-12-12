CREATE TABLE IF NOT EXISTS provider_requests(id TEXT PRIMARY KEY,job_attempt_id TEXT NOT NULL,segment_id TEXT,provider TEXT NOT NULL,operation TEXT NOT NULL,request_hash TEXT NOT NULL,idempotency_key TEXT,status TEXT NOT NULL,reserved_cost REAL NOT NULL,response_artifact_id TEXT,response_hash TEXT,created_at TEXT NOT NULL,resolved_at TEXT,acknowledged_at TEXT,
CHECK (status IN ('prepared','not_sent','sent','succeeded','failed','outcome_unknown')),
CHECK (reserved_cost>=0),
CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (resolved_at IS NULL OR resolved_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (acknowledged_at IS NULL OR acknowledged_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
FOREIGN KEY(job_attempt_id) REFERENCES job_attempts(id),
FOREIGN KEY(segment_id) REFERENCES segments(id),
FOREIGN KEY(response_artifact_id) REFERENCES artifacts(id));
CREATE INDEX IF NOT EXISTS provider_requests_idx ON provider_requests(provider,created_at);
CREATE TABLE IF NOT EXISTS spend_limits(provider TEXT PRIMARY KEY,billing_unit TEXT NOT NULL,unit_price REAL,daily_cap REAL NOT NULL,updated_at TEXT NOT NULL,
CHECK (unit_price IS NULL OR unit_price>=0),
CHECK (daily_cap>=0),
CHECK (updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'));
CREATE TABLE IF NOT EXISTS source_credentials(platform TEXT PRIMARY KEY,kind TEXT NOT NULL,encrypted_path TEXT NOT NULL,imported_at TEXT NOT NULL,last_success_at TEXT,last_failure_at TEXT,last_failure_code TEXT,status TEXT NOT NULL,
CHECK (platform IN ('bilibili','douyin','local')),
CHECK (kind IN ('cookies_txt')),
CHECK (imported_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (last_success_at IS NULL OR last_success_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (last_failure_at IS NULL OR last_failure_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (status IN ('unverified','working','failing')));
CREATE TABLE IF NOT EXISTS tool_installs(id TEXT PRIMARY KEY,tool TEXT NOT NULL,version TEXT NOT NULL,sha256 TEXT NOT NULL,path TEXT NOT NULL,installed_at TEXT NOT NULL,is_active INTEGER NOT NULL,
CHECK (installed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (is_active IN (0,1)));
CREATE UNIQUE INDEX IF NOT EXISTS active_tool ON tool_installs(tool) WHERE is_active=1;
