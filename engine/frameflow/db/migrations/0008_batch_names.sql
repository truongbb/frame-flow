ALTER TABLE batches ADD COLUMN name TEXT NOT NULL DEFAULT '';
UPDATE batches SET name = 'Batch ' || (
    SELECT COUNT(*) FROM batches AS older
    WHERE older.project_id = batches.project_id
      AND (older.created_at, older.id) <= (batches.created_at, batches.id)
);
CREATE INDEX idx_batches_project_created ON batches(project_id, created_at, id);
