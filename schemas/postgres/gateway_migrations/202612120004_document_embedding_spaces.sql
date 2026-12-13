-- Unverified historical embeddings retain their original profile metadata.
-- Only a newly admitted indexing execution may populate the new identity.
ALTER TABLE retrieval_features ADD COLUMN IF NOT EXISTS index_execution_id TEXT
    CHECK (index_execution_id ~ '^[0-9a-f]{64}$');

DO $spaces$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'retrieval_features'::regclass
          AND contype = 'p' AND cardinality(conkey) = 5
    ) THEN
        ALTER TABLE retrieval_features DROP CONSTRAINT IF EXISTS retrieval_features_pkey;
        ALTER TABLE retrieval_features ADD PRIMARY KEY
            (tenant_id, unit_id, revision, ordinal, profile_id);
    END IF;
END
$spaces$;

CREATE INDEX IF NOT EXISTS retrieval_features_execution
    ON retrieval_features(tenant_id, profile_id, index_execution_id, dimensions, ordinal)
    WHERE index_execution_id IS NOT NULL;

-- A dimension-wide ANN graph compares vectors from unrelated spaces during
-- insertion and traversal, before SQL filters. Keep the generated pgvector
-- columns for exact ranking within the authorized execution and tenant.
DROP INDEX IF EXISTS retrieval_features_1024_diskann;
DROP INDEX IF EXISTS retrieval_features_2048_diskann;
DROP INDEX IF EXISTS retrieval_features_2560_diskann;
DROP INDEX IF EXISTS retrieval_features_4096_diskann;
