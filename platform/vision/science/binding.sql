-- Optional, operator-owned upgrade after Vision execution fence 005.
-- The worker's closed result remains unchanged. This private anchor binds
-- the successful effect to its exact journal command and receipt.
BEGIN;
ALTER TABLE public.pipeline_executions
    ADD COLUMN study_domain TEXT,
    ADD COLUMN study_anchor BYTEA,
    ADD CONSTRAINT study_binding_complete CHECK (
        (study_domain IS NULL AND study_anchor IS NULL) OR (
            study_domain IS NOT NULL AND octet_length(study_domain) BETWEEN 1 AND 256
            AND study_anchor IS NOT NULL
            AND status = 'running' AND NOT retry_pending
            AND result IS NULL AND prepared_result_wire IS NULL
            AND octet_length(study_anchor) = 32
            AND sink_effect_committed
            AND effect_marker_xid IS NOT NULL
            AND effect_result IS NOT NULL
            AND effect_result->>'status' IS NOT DISTINCT FROM 'success'
            AND sink_admission_sha256 IS NOT NULL
            AND sink_payload_sha256 IS NOT NULL
        )
    );

-- Ordinary ledger readers bind only the tenant. Keep these records private
-- to the scoped journal transaction, including during pending corrections.
-- The owner must use dedicated connections without inherited session scope.
CREATE POLICY study_execution_scope ON public.pipeline_executions
    AS RESTRICTIVE FOR ALL TO PUBLIC
    USING (
        study_domain IS NULL OR
        study_domain = NULLIF(pg_catalog.current_setting('app.eskg_domain', TRUE), '')
    );
COMMIT;
