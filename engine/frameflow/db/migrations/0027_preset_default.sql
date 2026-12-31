ALTER TABLE presets ADD COLUMN is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0,1));
CREATE UNIQUE INDEX presets_one_default ON presets(is_default) WHERE is_default=1;
