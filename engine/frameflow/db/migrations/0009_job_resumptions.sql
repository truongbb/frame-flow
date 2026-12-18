CREATE TABLE job_resumptions (
    failed_job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    replacement_job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
    created_at TEXT NOT NULL
);
