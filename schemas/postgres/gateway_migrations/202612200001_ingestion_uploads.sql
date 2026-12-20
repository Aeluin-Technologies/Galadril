-- Only a committed admission can release a notification for processing.
CREATE TABLE IF NOT EXISTS ingestion_uploads (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    staging_key TEXT NOT NULL,
    object_key TEXT NOT NULL,
    bytes BIGINT NOT NULL CHECK (bytes BETWEEN 1 AND 33554432),
    expires_ms BIGINT NOT NULL,
    generation BIGINT NOT NULL DEFAULT 0 CHECK (generation >= 0),
    ticket JSONB NOT NULL,
    facts JSONB NOT NULL,
    PRIMARY KEY (tenant_id, staging_key),
    UNIQUE (tenant_id, owner_id, idempotency_key),
    UNIQUE (tenant_id, object_key),
    CHECK ((ticket->>'tenant' = tenant_id AND ticket->>'owner' = owner_id
        AND ticket->>'staging' = staging_key AND ticket->>'object' = object_key
        AND (ticket->>'generation')::bigint = generation
        AND (ticket->>'expires')::bigint = expires_ms
        AND (ticket->'file'->>'size')::bigint = bytes
        AND ticket->'file'->>'idempotencyKey' = idempotency_key
        AND ticket->>'state' IN ('reserved','verifying','promoting','admitted','publishing','published','rejected','cancelled')
        AND facts->>'mfa_verified' = 'false') IS TRUE)
);
CREATE INDEX IF NOT EXISTS ingestion_uploads_quota
ON ingestion_uploads(tenant_id, expires_ms);
ALTER TABLE ingestion_uploads ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_uploads FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ingestion_upload_scope ON ingestion_uploads;
CREATE POLICY ingestion_upload_scope ON ingestion_uploads
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON ingestion_uploads FROM PUBLIC, galadril_app;
GRANT SELECT, INSERT, DELETE ON ingestion_uploads TO galadril_app;
GRANT UPDATE (ticket, generation) ON ingestion_uploads TO galadril_app;

-- No filename, session identifier or digest. Keep a charge after cancellation
-- until the last outstanding signed PUT can no longer consume quarantine.
CREATE TABLE IF NOT EXISTS document_upload_charges (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    bytes BIGINT NOT NULL CHECK (bytes BETWEEN 1 AND 33554432),
    expires_ms BIGINT NOT NULL,
    PRIMARY KEY (tenant_id, reservation_id)
);
CREATE INDEX IF NOT EXISTS document_upload_charges_expiry
ON document_upload_charges(tenant_id, expires_ms);
ALTER TABLE document_upload_charges ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_upload_charges FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS document_charge_scope ON document_upload_charges;
CREATE POLICY document_charge_scope ON document_upload_charges
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON document_upload_charges FROM PUBLIC, galadril_app;
GRANT SELECT, INSERT, DELETE ON document_upload_charges TO galadril_app;

-- Only an opaque locator and due time are visible to the maintenance
-- inventory. Ticket contents remain behind the ordinary tenant boundary.
CREATE TABLE IF NOT EXISTS ingestion_reconciliation (
    tenant_id TEXT NOT NULL,
    locator TEXT NOT NULL,
    due_ms BIGINT NOT NULL,
    PRIMARY KEY (tenant_id, locator)
);
CREATE INDEX IF NOT EXISTS ingestion_reconciliation_due
ON ingestion_reconciliation(due_ms, tenant_id);
CREATE INDEX IF NOT EXISTS ingestion_uploads_locator
ON ingestion_uploads(tenant_id, (ticket->>'delegation'));
ALTER TABLE ingestion_reconciliation ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_reconciliation FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ingestion_reconciliation_scope ON ingestion_reconciliation;
CREATE POLICY ingestion_reconciliation_scope ON ingestion_reconciliation
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
DROP POLICY IF EXISTS ingestion_reconciliation_inventory ON ingestion_reconciliation;
CREATE POLICY ingestion_reconciliation_inventory ON ingestion_reconciliation FOR SELECT
    USING (current_setting('app.ingestion_maintenance', true) = 'on');
REVOKE ALL ON ingestion_reconciliation FROM PUBLIC, galadril_app;
GRANT SELECT, INSERT, DELETE ON ingestion_reconciliation TO galadril_app;
GRANT UPDATE (due_ms) ON ingestion_reconciliation TO galadril_app;
