-- Execution receipts contain only Registry identities, never requests, actor
-- inputs, connection coordinates, provider errors or credential references.
CREATE TABLE IF NOT EXISTS model_executions (
    tenant_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    workload TEXT NOT NULL CHECK (workload IN ('vision','scribe')),
    admission JSONB NOT NULL,
    effective JSONB,
    parameters JSONB CHECK (jsonb_typeof(parameters) = 'object'),
    admitted_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    succeeded BOOLEAN,
    tokens BIGINT CHECK (tokens >= 0),
    cost NUMERIC CHECK (cost >= 0),
    currency TEXT CHECK (currency ~ '^[A-Z]{3}$'),
    PRIMARY KEY (tenant_id, execution_id),
    CHECK ((admission->>'tenant' = tenant_id AND admission->>'execution_id' = execution_id) IS TRUE),
    CHECK (effective IS NULL OR (effective->>'tenant' = tenant_id AND effective->>'execution_id' = execution_id) IS TRUE),
    CHECK ((started_at IS NULL) = (effective IS NULL)),
    CHECK ((started_at IS NULL) = (parameters IS NULL)),
    CHECK (finished_at IS NULL OR started_at IS NOT NULL),
    CHECK ((finished_at IS NULL) = (succeeded IS NULL)),
    CHECK ((cost IS NULL) = (currency IS NULL))
);
CREATE INDEX IF NOT EXISTS model_execution_usage ON model_executions(tenant_id,started_at DESC);
ALTER TABLE model_executions ENABLE ROW LEVEL SECURITY;
ALTER TABLE model_executions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS model_execution_scope ON model_executions;
CREATE POLICY model_execution_scope ON model_executions
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

REVOKE ALL ON model_executions FROM PUBLIC, galadril_app;
GRANT SELECT, INSERT, DELETE ON model_executions TO galadril_app;
GRANT UPDATE (effective, parameters, started_at, finished_at, succeeded, tokens, cost, currency)
    ON model_executions TO galadril_app;

-- Tenant deprovisioning must already hold the same transaction-local scope.
CREATE OR REPLACE FUNCTION purge_model_executions(owner_tenant TEXT) RETURNS BIGINT
LANGUAGE plpgsql SECURITY INVOKER AS $$
DECLARE affected BIGINT;
BEGIN
    IF owner_tenant IS DISTINCT FROM NULLIF(current_setting('app.tenant_id', true), '')
       OR owner_tenant IS NULL THEN
        RAISE EXCEPTION 'Invalid model history scope';
    END IF;
    DELETE FROM model_executions WHERE tenant_id = owner_tenant;
    GET DIAGNOSTICS affected = ROW_COUNT;
    RETURN affected;
END;
$$;
REVOKE ALL ON FUNCTION purge_model_executions(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION purge_model_executions(TEXT) TO galadril_app;
