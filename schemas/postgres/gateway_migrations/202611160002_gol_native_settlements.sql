-- A native Running transfer is one broker effect per signed command attempt.
-- Retain its disposition even after the bounded receipt replay window closes.
CREATE TABLE IF NOT EXISTS gol_native_settlements (
    tenant_id TEXT NOT NULL,
    command_id TEXT NOT NULL CHECK (octet_length(command_id) = 36),
    attempt BIGINT NOT NULL CHECK (attempt BETWEEN 0 AND 4294967295),
    command_proof_hash BYTEA NOT NULL CHECK (octet_length(command_proof_hash) = 32),
    request_hash BYTEA NOT NULL CHECK (octet_length(request_hash) = 32),
    disposition TEXT NOT NULL CHECK (disposition IN ('pending', 'confirmed', 'rejected')),
    expires_at TIMESTAMPTZ NOT NULL,
    signed_receipt TEXT CHECK (octet_length(signed_receipt) BETWEEN 1 AND 65536),
    PRIMARY KEY (tenant_id, command_id, attempt),
    UNIQUE (tenant_id, request_hash),
    CHECK (disposition <> 'rejected' OR signed_receipt IS NULL)
);

CREATE INDEX IF NOT EXISTS gol_native_settlements_receipt_expiry
    ON gol_native_settlements (tenant_id, expires_at)
    WHERE signed_receipt IS NOT NULL;

ALTER TABLE gol_native_settlements ENABLE ROW LEVEL SECURITY;
ALTER TABLE gol_native_settlements FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON gol_native_settlements;
CREATE POLICY tenant_isolation ON gol_native_settlements
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
REVOKE ALL ON gol_native_settlements FROM PUBLIC;
