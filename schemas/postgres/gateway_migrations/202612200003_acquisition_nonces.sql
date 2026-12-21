-- Proofs are consumed across replicas of the authenticated worker. The
-- application never stores the signed request, its payload or its nonce.
CREATE TABLE IF NOT EXISTS acquisition_nonces (
    tenant_id TEXT NOT NULL,
    worker_id TEXT NOT NULL CHECK (worker_id <> ''),
    digest BYTEA NOT NULL CHECK (octet_length(digest) = 32),
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, worker_id, digest)
);
CREATE INDEX IF NOT EXISTS acquisition_nonce_expiry
    ON acquisition_nonces (tenant_id, worker_id, expires_at);
ALTER TABLE acquisition_nonces ENABLE ROW LEVEL SECURITY;
ALTER TABLE acquisition_nonces FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS acquisition_nonce_scope ON acquisition_nonces;
CREATE POLICY acquisition_nonce_scope ON acquisition_nonces
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON acquisition_nonces FROM PUBLIC, galadril_app;
GRANT SELECT, INSERT, DELETE ON acquisition_nonces TO galadril_app;
