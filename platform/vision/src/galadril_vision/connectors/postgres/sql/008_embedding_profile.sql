-- No model identity can be inferred from legacy metadata or vector length.
ALTER TABLE public.entity_embeddings
    ADD COLUMN IF NOT EXISTS embedding_profile VARCHAR(64);

DO $profile$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
        WHERE conrelid = 'public.entity_embeddings'::regclass
          AND conname = 'ck_entity_embeddings_profile'
    ) THEN
        ALTER TABLE public.entity_embeddings
            ADD CONSTRAINT ck_entity_embeddings_profile
            CHECK (embedding_profile IS NULL OR (
                embedding_profile ~ '^[0-9a-f]{64}$'
                AND (metadata->'gol_value'->>'embedding_profile')
                    IS NOT DISTINCT FROM embedding_profile
            ));
    END IF;
END
$profile$;

-- A changed timestamp must never turn a conflicting replay into a new row.
CREATE UNIQUE INDEX IF NOT EXISTS ux_entity_embeddings_profile_identity
    ON public.entity_embeddings (tenant_id, id)
    WHERE embedding_profile IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_entity_embeddings_profile
    ON public.entity_embeddings (tenant_id, embedding_profile, modality)
    WHERE embedding_profile IS NOT NULL;

-- HNSW insertions also compare neighbors. A global graph cannot partition
-- execution spaces, even when every query filters rows before scoring.
DROP INDEX IF EXISTS public.idx_entity_embeddings;
DROP INDEX IF EXISTS public.idx_identity_prototypes_vector;
