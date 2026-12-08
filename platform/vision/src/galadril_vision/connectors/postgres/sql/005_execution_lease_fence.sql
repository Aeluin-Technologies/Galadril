-- Shares the existing Gateway audit schema with Vision's fenced claims.

CREATE TABLE IF NOT EXISTS public.pipeline_executions (
    idempotency_key VARCHAR PRIMARY KEY,
    command_id VARCHAR NOT NULL,
    correlation_id VARCHAR NOT NULL,
    tenant_id VARCHAR NOT NULL,
    pipeline VARCHAR NOT NULL,
    step VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    attempt INTEGER NOT NULL,
    lease_expires_at TIMESTAMPTZ NOT NULL,
    result JSONB,
    error VARCHAR(4096),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_pipeline_executions_status
        CHECK (status IN ('running', 'completed', 'failed'))
);

ALTER TABLE public.pipeline_executions
    ADD COLUMN IF NOT EXISTS publication_revision TEXT,
    ADD COLUMN IF NOT EXISTS lease_token UUID,
    ADD COLUMN IF NOT EXISTS retry_pending BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS sink_admission_sha256 BYTEA
        CHECK (octet_length(sink_admission_sha256) = 32),
    ADD COLUMN IF NOT EXISTS sink_payload_sha256 BYTEA
        CHECK (octet_length(sink_payload_sha256) = 32),
    ADD COLUMN IF NOT EXISTS sink_effect_committed BOOLEAN NOT NULL DEFAULT FALSE,
    -- This stores the Rust wire representation needed for typed replay.
    -- Validate its Kafka message limit and compatibility with the JSONB audit.
    ADD COLUMN IF NOT EXISTS result_wire TEXT
        CHECK (
            result_wire IS NULL OR (
                status = 'completed'
                AND octet_length(result_wire) BETWEEN 1 AND 1048576
                AND result IS NOT NULL
                AND result_wire::JSONB = result
            )
        ),
    ADD COLUMN IF NOT EXISTS result_checkpoint TEXT
        CHECK (
            result_checkpoint IS NULL OR (
                status = 'completed'
                AND result_wire IS NOT NULL
                AND octet_length(result_checkpoint) BETWEEN 1 AND 65536
            )
        ),
    ADD COLUMN IF NOT EXISTS prepared_admission_sha256 BYTEA
        CHECK (octet_length(prepared_admission_sha256) = 32),
    ADD COLUMN IF NOT EXISTS prepared_result_wire TEXT
        CHECK (
            (prepared_result_wire IS NULL AND prepared_admission_sha256 IS NULL)
            OR (
                prepared_result_wire IS NOT NULL
                AND prepared_admission_sha256 IS NOT NULL
                AND status = 'running'
                AND octet_length(prepared_result_wire) BETWEEN 1 AND 1048576
            )
        ),
    ADD COLUMN IF NOT EXISTS prepared_native_capability TEXT
        CHECK (prepared_native_capability IN ('forward', 'filter', 'metadata')),
    ADD COLUMN IF NOT EXISTS prepared_native_input_sha256 BYTEA
        CHECK (
            (prepared_native_input_sha256 IS NULL AND prepared_native_capability IS NULL)
            OR (
                prepared_native_input_sha256 IS NOT NULL
                AND octet_length(prepared_native_input_sha256) = 32
                AND prepared_native_capability IS NOT NULL
                AND prepared_result_wire IS NOT NULL
                AND sink_admission_sha256 IS NULL
                AND sink_payload_sha256 IS NULL
                AND NOT sink_effect_committed
            )
        ),
    ADD COLUMN IF NOT EXISTS prepared_native_authorization TEXT
        CHECK (
            prepared_native_authorization IS NULL OR (
                octet_length(prepared_native_authorization) BETWEEN 1 AND 65536
                AND prepared_native_input_sha256 IS NOT NULL
            )
        ),
    ADD COLUMN IF NOT EXISTS effect_marker_xid XID8,
    ADD COLUMN IF NOT EXISTS effect_result JSONB
        CHECK (
            effect_result IS NULL OR (
                sink_effect_committed
                AND effect_marker_xid IS NOT NULL
                AND jsonb_typeof(effect_result) = 'object'
                AND octet_length(effect_result::TEXT) <= 4096
            )
        );

CREATE INDEX IF NOT EXISTS idx_pipeline_executions_correlation
    ON public.pipeline_executions (tenant_id, correlation_id);
CREATE INDEX IF NOT EXISTS idx_pipeline_executions_lease
    ON public.pipeline_executions (status, lease_expires_at);

ALTER TABLE public.pipeline_executions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pipeline_executions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON public.pipeline_executions;
CREATE POLICY tenant_isolation ON public.pipeline_executions FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON public.pipeline_executions FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.pipeline_executions
    TO galadril_app;

-- Rust and trusted scientific sinks lock the same execution row until commit.
CREATE OR REPLACE FUNCTION public.vision_lock_execution_fence(
    expected_key TEXT,
    expected_token UUID,
    expected_tenant_id TEXT,
    expected_revision TEXT,
    expected_attempt INTEGER
)
RETURNS BOOLEAN
LANGUAGE SQL
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $execution_fence$
    SELECT COALESCE((
        SELECT lease_expires_at > pg_catalog.clock_timestamp()
        FROM (
            SELECT lease_expires_at
            FROM public.pipeline_executions
            WHERE idempotency_key = expected_key
              AND lease_token = expected_token
              AND tenant_id = expected_tenant_id
              AND publication_revision = expected_revision
              AND attempt = expected_attempt
              AND status = 'running'
              AND tenant_id = NULLIF(
                  pg_catalog.current_setting('app.tenant_id', TRUE), ''
              )
            FOR UPDATE
        ) AS active_execution
    ), FALSE);
$execution_fence$;

REVOKE ALL ON FUNCTION public.vision_lock_execution_fence(
    TEXT, UUID, TEXT, TEXT, INTEGER
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.vision_lock_execution_fence(
    TEXT, UUID, TEXT, TEXT, INTEGER
) TO galadril_app;

-- Stage the receipt-independent marker in the graph and outbox transaction.
-- Only its commit makes the marker durable and visible to the orchestrator.
CREATE OR REPLACE FUNCTION public.vision_begin_sink_effect(
    expected_key TEXT,
    expected_token UUID,
    expected_tenant_id TEXT,
    expected_revision TEXT,
    expected_attempt INTEGER,
    expected_admission_sha256 BYTEA
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $sink_effect$
BEGIN
    IF NOT public.vision_lock_execution_fence(
        expected_key, expected_token, expected_tenant_id,
        expected_revision, expected_attempt
    ) THEN
        RETURN FALSE;
    END IF;

    UPDATE public.pipeline_executions
    SET sink_effect_committed = TRUE, effect_marker_xid = pg_catalog.pg_current_xact_id(),
        updated_at = pg_catalog.clock_timestamp()
    WHERE idempotency_key = expected_key
      AND tenant_id = expected_tenant_id
      AND sink_admission_sha256 = expected_admission_sha256
      AND NOT sink_effect_committed;

    RETURN FOUND;
END
$sink_effect$;

REVOKE ALL ON FUNCTION public.vision_begin_sink_effect(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.vision_begin_sink_effect(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA
) TO galadril_app;

-- Only the transaction that stages the effect can journal its result.
CREATE OR REPLACE FUNCTION public.vision_record_effect_result(
    expected_key TEXT,
    expected_token UUID,
    expected_tenant_id TEXT,
    expected_revision TEXT,
    expected_attempt INTEGER,
    expected_admission_sha256 BYTEA,
    completed_effect JSONB
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $effect_result$
BEGIN
    IF completed_effect IS NULL OR NOT public.vision_lock_execution_fence(
        expected_key, expected_token, expected_tenant_id,
        expected_revision, expected_attempt
    ) THEN
        RETURN FALSE;
    END IF;

    UPDATE public.pipeline_executions
    SET effect_result = completed_effect
    WHERE idempotency_key = expected_key
      AND tenant_id = expected_tenant_id
      AND sink_admission_sha256 = expected_admission_sha256
      AND sink_effect_committed
      AND effect_marker_xid = pg_catalog.pg_current_xact_id()
      AND effect_result IS NULL;

    RETURN FOUND;
END
$effect_result$;

REVOKE ALL ON FUNCTION public.vision_record_effect_result(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA, JSONB
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.vision_record_effect_result(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA, JSONB
) TO galadril_app;
