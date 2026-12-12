-- Maintenance sees only expired, pseudonymous locators. A cascading delete
-- erases the corresponding envelope without granting maintenance value access.
CREATE TABLE IF NOT EXISTS plugin_vault_retention (
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL CHECK (scope_id ~ '^[0-9a-f]{64}$'),
    reference TEXT NOT NULL CHECK (octet_length(reference) = 36),
    expires_at BIGINT NOT NULL CHECK (expires_at > 0),
    PRIMARY KEY (tenant_id, scope_id, reference)
);
CREATE INDEX IF NOT EXISTS plugin_vault_expiry ON plugin_vault_retention (expires_at);

CREATE TABLE IF NOT EXISTS plugin_vault_entries (
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    reference TEXT NOT NULL,
    revision BIGINT NOT NULL CHECK (revision > 0),
    key_id TEXT,
    envelope BYTEA,
    PRIMARY KEY (tenant_id, scope_id),
    FOREIGN KEY (tenant_id, scope_id, reference)
        REFERENCES plugin_vault_retention ON DELETE CASCADE,
    CHECK ((key_id IS NULL) = (envelope IS NULL)),
    CHECK (key_id ~ '^[A-Za-z0-9_-]{1,64}$'),
    CHECK (octet_length(envelope) BETWEEN 29 AND 16412)
);

-- No value, plaintext digest, URL, private field or key goes into audit.
CREATE TABLE IF NOT EXISTS plugin_vault_audit (
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL CHECK (scope_id ~ '^[0-9a-f]{64}$'),
    event_id TEXT NOT NULL CHECK (octet_length(event_id) = 36),
    reference TEXT NOT NULL CHECK (octet_length(reference) = 36),
    revision BIGINT NOT NULL CHECK (revision > 0),
    purpose TEXT NOT NULL CHECK (purpose IN
        ('create', 'update', 'revoke', 'delete', 'rotate', 'human_read', 'service_use', 'recover')),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, event_id)
);
ALTER TABLE plugin_vault_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_vault_entries FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS vault_exact_scope ON plugin_vault_entries;
CREATE POLICY vault_exact_scope ON plugin_vault_entries
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
       AND scope_id = NULLIF(current_setting('app.vault_scope', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
       AND scope_id = NULLIF(current_setting('app.vault_scope', true), ''));

ALTER TABLE plugin_vault_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_vault_audit FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS vault_audit_scope ON plugin_vault_audit;
CREATE POLICY vault_audit_scope ON plugin_vault_audit
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
       AND scope_id = NULLIF(current_setting('app.vault_scope', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
       AND scope_id = NULLIF(current_setting('app.vault_scope', true), ''));

ALTER TABLE plugin_vault_retention ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_vault_retention FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS vault_retention_scope ON plugin_vault_retention;
CREATE POLICY vault_retention_scope ON plugin_vault_retention
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
       AND scope_id = NULLIF(current_setting('app.vault_scope', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
       AND scope_id = NULLIF(current_setting('app.vault_scope', true), ''));
DROP POLICY IF EXISTS vault_expiry_read ON plugin_vault_retention;
CREATE POLICY vault_expiry_read ON plugin_vault_retention FOR SELECT
    USING (current_setting('app.vault_maintenance', true) = 'on'
       AND expires_at <= extract(epoch FROM statement_timestamp()));
DROP POLICY IF EXISTS vault_expiry_delete ON plugin_vault_retention;
CREATE POLICY vault_expiry_delete ON plugin_vault_retention FOR DELETE
    USING (current_setting('app.vault_maintenance', true) = 'on'
       AND expires_at <= extract(epoch FROM statement_timestamp()));

REVOKE ALL ON plugin_vault_retention, plugin_vault_entries, plugin_vault_audit FROM PUBLIC;
GRANT SELECT, INSERT, DELETE ON plugin_vault_retention TO galadril_app;
GRANT SELECT, INSERT, UPDATE ON plugin_vault_entries TO galadril_app;
GRANT INSERT, SELECT (reference, revision) ON plugin_vault_audit TO galadril_app;
