-- Optional, operator-owned upgrade after Vision execution fence 005.
-- The worker's closed result remains unchanged. This private anchor binds
-- the successful effect to its exact journal command and receipt.
ALTER TABLE public.pipeline_executions
    ADD COLUMN study_anchor BYTEA CHECK (
        study_anchor IS NULL OR (
            octet_length(study_anchor) = 32
            AND sink_effect_committed
            AND effect_marker_xid IS NOT NULL
            AND effect_result IS NOT NULL
            AND effect_result->>'status' IS NOT DISTINCT FROM 'success'
            AND sink_admission_sha256 IS NOT NULL
            AND sink_payload_sha256 IS NOT NULL
        )
    );
