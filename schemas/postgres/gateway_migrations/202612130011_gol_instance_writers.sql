-- Historical personal rows already identify their writer in owner_id.
-- Keep immutable payloads intact. Shared projects record the actual writer
-- separately so that the stable namespace cannot mask cross-writer retries.
ALTER TABLE gol_instance_revisions ADD COLUMN IF NOT EXISTS writer_id TEXT
    CHECK (writer_id IS NULL OR btrim(writer_id) <> '');
