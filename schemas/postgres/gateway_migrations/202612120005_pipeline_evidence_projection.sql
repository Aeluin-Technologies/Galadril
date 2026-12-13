-- Passage retrieval reads authorized text and facts. Historical vectors
-- have no verifiable encoder pair and must never be reused for ranking.
ALTER TABLE pipeline_evidence
    ALTER COLUMN profile_id DROP NOT NULL,
    ALTER COLUMN embedding DROP NOT NULL;

DO $evidence$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'pipeline_evidence'::regclass
          AND conname = 'pipeline_evidence_feature_pair'
    ) THEN
        ALTER TABLE pipeline_evidence ADD CONSTRAINT pipeline_evidence_feature_pair
            CHECK ((profile_id IS NULL) = (embedding IS NULL));
    END IF;
END
$evidence$;
