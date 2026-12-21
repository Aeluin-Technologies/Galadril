-- Registry is authoritative. A generation watermark survives revocation and
-- deletion to fence delayed polls and late completions for that source.
CREATE TABLE IF NOT EXISTS acquisition_leases (
    tenant_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    generation BIGINT NOT NULL CHECK (generation > 0),
    phase TEXT NOT NULL DEFAULT 'idle' CHECK (
        phase IN ('idle', 'queued', 'leased', 'checking', 'ready', 'error')
    ),
    due_at TIMESTAMPTZ NOT NULL DEFAULT '-infinity',
    expires_at TIMESTAMPTZ,
    capability BYTEA,
    probe BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (tenant_id, source_id),
    CHECK ((phase IN ('leased', 'checking')) = (capability IS NOT NULL)),
    CHECK ((phase IN ('leased', 'checking')) = (expires_at IS NOT NULL)),
    CHECK (octet_length(capability) = 32),
    CHECK (NOT probe OR phase IN ('leased', 'checking'))
);
ALTER TABLE acquisition_leases ENABLE ROW LEVEL SECURITY;
ALTER TABLE acquisition_leases FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS acquisition_lease_scope ON acquisition_leases;
CREATE POLICY acquisition_lease_scope ON acquisition_leases
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON acquisition_leases FROM PUBLIC, galadril_app;
GRANT SELECT, INSERT ON acquisition_leases TO galadril_app;
GRANT UPDATE (generation, phase, due_at, expires_at, capability, probe)
    ON acquisition_leases TO galadril_app;
