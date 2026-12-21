-- A missing worker must not leave the UI in a perpetual testing state.
-- Queued requests created before this migration have no trusted deadline.
ALTER TABLE acquisition_leases ADD COLUMN IF NOT EXISTS queued_until TIMESTAMPTZ
    NOT NULL DEFAULT '-infinity';
ALTER TABLE acquisition_leases
    DROP CONSTRAINT IF EXISTS acquisition_queue_deadline,
    ADD CONSTRAINT acquisition_queue_deadline
    CHECK (phase = 'queued' OR queued_until = '-infinity');
GRANT UPDATE (queued_until) ON acquisition_leases TO galadril_app;

-- One operator budget for all aliases of a selection, regardless of worker,
-- source identity or generation. No raw address or connection secret.
CREATE TABLE IF NOT EXISTS acquisition_budgets (
    tenant_id TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    selection_id TEXT NOT NULL,
    claimed_at TIMESTAMPTZ NOT NULL DEFAULT '-infinity',
    due_at TIMESTAMPTZ NOT NULL DEFAULT '-infinity',
    PRIMARY KEY (tenant_id, connection_id, selection_id),
    CHECK (due_at >= claimed_at)
);
ALTER TABLE acquisition_budgets ENABLE ROW LEVEL SECURITY;
ALTER TABLE acquisition_budgets FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS acquisition_budget_scope ON acquisition_budgets;
CREATE POLICY acquisition_budget_scope ON acquisition_budgets
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON acquisition_budgets FROM PUBLIC, galadril_app;
GRANT SELECT, INSERT ON acquisition_budgets TO galadril_app;
GRANT UPDATE (claimed_at, due_at) ON acquisition_budgets TO galadril_app;
