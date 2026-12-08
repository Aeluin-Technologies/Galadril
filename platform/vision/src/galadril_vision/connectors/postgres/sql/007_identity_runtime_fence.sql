-- One active identity writer per tenant, across publications and workers.
-- A transaction-scoped lock survives the controller while its worker is alive.

CREATE TABLE IF NOT EXISTS public.identity_execution_outcomes (
    tenant_id TEXT NOT NULL,
    execution_key TEXT NOT NULL REFERENCES public.pipeline_executions(idempotency_key)
        ON DELETE CASCADE,
    admission_sha256 BYTEA NOT NULL CHECK (pg_catalog.octet_length(admission_sha256) = 32),
    payload_sha256 BYTEA NOT NULL CHECK (pg_catalog.octet_length(payload_sha256) = 32),
    output_wire TEXT NOT NULL CHECK (
        pg_catalog.octet_length(output_wire) BETWEEN 1 AND 1048576
        AND pg_catalog.jsonb_typeof(output_wire::JSONB) = 'object'
    ),
    PRIMARY KEY (tenant_id, execution_key)
);

ALTER TABLE public.identity_execution_outcomes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.identity_execution_outcomes FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON public.identity_execution_outcomes;
CREATE POLICY tenant_isolation ON public.identity_execution_outcomes FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON public.identity_execution_outcomes FROM PUBLIC;
GRANT SELECT, INSERT ON public.identity_execution_outcomes TO galadril_app;

CREATE OR REPLACE FUNCTION public.vision_enter_identity_work(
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
AS $identity_ownership$
BEGIN
    IF NULLIF(pg_catalog.current_setting('app.vision_identity_claim', TRUE), '') IS NOT NULL
       OR NOT EXISTS (
        SELECT 1
        FROM public.pipeline_executions
        WHERE idempotency_key = expected_key
          AND lease_token = expected_token
          AND tenant_id = expected_tenant_id
          AND tenant_id = NULLIF(pg_catalog.current_setting('app.tenant_id', TRUE), '')
          AND publication_revision = expected_revision
          AND attempt = expected_attempt
          AND status = 'running'
          AND NOT sink_effect_committed
          AND sink_admission_sha256 = expected_admission_sha256
          AND sink_payload_sha256 IS NOT NULL
          AND lease_expires_at > pg_catalog.clock_timestamp()
    ) THEN
        RETURN FALSE;
    END IF;

    -- The two-integer key space is separate from the legacy modality locks.
    -- A hash collision can delay another tenant without sharing tenant data.
    IF NOT pg_catalog.pg_try_advisory_xact_lock(1329879369, pg_catalog.hashtext(expected_tenant_id)) THEN
        RETURN FALSE;
    END IF;

    PERFORM pg_catalog.set_config('app.vision_identity_claim', expected_token::TEXT, TRUE);

    RETURN TRUE;
END
$identity_ownership$;

CREATE OR REPLACE FUNCTION public.vision_finish_identity_work(
    expected_key TEXT,
    expected_token UUID,
    expected_tenant_id TEXT,
    expected_revision TEXT,
    expected_attempt INTEGER,
    expected_admission_sha256 BYTEA,
    outcome_wire TEXT
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $identity_outcome$
BEGIN
    IF pg_catalog.current_setting('app.vision_identity_claim', TRUE) IS DISTINCT FROM expected_token::TEXT
       OR NOT EXISTS (
           SELECT 1
           FROM pg_catalog.pg_locks
           WHERE locktype = 'advisory'
             AND pid = pg_catalog.pg_backend_pid()
             AND classid = 1329879369::OID
             AND objid = (pg_catalog.hashtext(expected_tenant_id)::BIGINT & 4294967295)::OID
             AND objsubid = 2
             AND mode = 'ExclusiveLock'
             AND granted
       )
       OR NOT public.vision_begin_sink_effect(
           expected_key, expected_token, expected_tenant_id, expected_revision,
           expected_attempt, expected_admission_sha256
       ) THEN
        RETURN FALSE;
    END IF;

    INSERT INTO public.identity_execution_outcomes (
        tenant_id, execution_key, admission_sha256, payload_sha256, output_wire
    )
    SELECT tenant_id, idempotency_key, sink_admission_sha256, sink_payload_sha256, outcome_wire
    FROM public.pipeline_executions
    WHERE idempotency_key = expected_key
      AND tenant_id = expected_tenant_id;

    RETURN TRUE;
END
$identity_outcome$;

REVOKE ALL ON FUNCTION public.vision_enter_identity_work(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.vision_enter_identity_work(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA
) TO galadril_app;
REVOKE ALL ON FUNCTION public.vision_finish_identity_work(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA, TEXT
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.vision_finish_identity_work(
    TEXT, UUID, TEXT, TEXT, INTEGER, BYTEA, TEXT
) TO galadril_app;
