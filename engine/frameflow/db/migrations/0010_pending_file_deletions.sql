-- No project FK: cleanup must survive deletion of its project record.
CREATE TABLE pending_file_deletions (
    id TEXT PRIMARY KEY,
    root_path TEXT NOT NULL,
    files_json TEXT NOT NULL CHECK (json_valid(files_json)),
    created_at TEXT NOT NULL
);
