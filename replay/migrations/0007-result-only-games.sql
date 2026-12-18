ALTER TABLE games ADD COLUMN result_only INTEGER NOT NULL DEFAULT 0
    CHECK (result_only IN (0, 1) AND (result_only = 0 OR rulebook IS NULL));
