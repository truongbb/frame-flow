-- A connection the user turned off is never picked for a new AI run; runs already using it go on.
ALTER TABLE ai_connections ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1));
