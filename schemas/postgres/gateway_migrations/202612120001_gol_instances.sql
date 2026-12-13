-- Only the gateway can bind these transaction-local dimensions. Activation
-- revisions isolate reinstalls even when a plugin reuses a capability name.
CREATE TABLE IF NOT EXISTS gol_instance_revisions (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    revision BIGINT NOT NULL CHECK (revision > 0),
    request_id TEXT NOT NULL CHECK (request_id::uuid::text = request_id),
    migrate_from JSONB,
    committed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    payload JSONB NOT NULL CHECK (
        octet_length(payload::text) <= 1048576 AND
        payload @> jsonb_build_object(
            'tenant_id', tenant_id, 'actor_id', owner_id, 'workspace_id', workspace_id,
            'installation_id', installation_id, 'instance_id', instance_id, 'revision', revision
        )
    ),
    PRIMARY KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, instance_id, revision),
    UNIQUE (tenant_id, owner_id, workspace_id, capability_id, installation_id, request_id)
);

-- Heads are replaceable indexes over the immutable ledger. The live key is
-- unique across generations of a logical type, including during migrations.
CREATE TABLE IF NOT EXISTS gol_instance_heads (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    revision BIGINT NOT NULL,
    ontology_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    business_key TEXT CHECK (business_key ~ '^[0-9a-f]{64}$'),
    active BOOLEAN NOT NULL,
    PRIMARY KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, instance_id),
    FOREIGN KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, instance_id, revision)
        REFERENCES gol_instance_revisions
);
CREATE UNIQUE INDEX IF NOT EXISTS gol_instance_keys ON gol_instance_heads
    (tenant_id, owner_id, workspace_id, capability_id, installation_id, ontology_id, symbol, business_key)
    WHERE active AND business_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS gol_instance_search ON gol_instance_heads
    (tenant_id, owner_id, workspace_id, capability_id, installation_id, symbol, instance_id)
    WHERE active;

-- One index row per distinct source/target pair. Roles and multiplicity
-- remain authoritative in the GOL revision, never inferred from this index.
CREATE TABLE IF NOT EXISTS gol_instance_links (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    PRIMARY KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, instance_id, target_id),
    FOREIGN KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, instance_id)
        REFERENCES gol_instance_heads,
    FOREIGN KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, target_id)
        REFERENCES gol_instance_heads
);
CREATE INDEX IF NOT EXISTS gol_instance_inbound ON gol_instance_links
    (tenant_id, owner_id, workspace_id, capability_id, installation_id, target_id, instance_id);

-- Expiry or deletion of a Library file removes the live link without
-- rewriting historical assertions or extending document retention.
CREATE TABLE IF NOT EXISTS gol_instance_documents (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    source_kind TEXT NOT NULL DEFAULT 'file' CHECK (source_kind = 'file'),
    PRIMARY KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, instance_id, document_id),
    FOREIGN KEY (tenant_id, owner_id, workspace_id, capability_id, installation_id, instance_id)
        REFERENCES gol_instance_heads,
    FOREIGN KEY (tenant_id, source_kind, document_id) REFERENCES pengolo_records ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS gol_instance_library ON gol_instance_documents (tenant_id, document_id);

DO $security$
DECLARE
    relation TEXT;
    scope TEXT := $scope$
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '') AND
        owner_id = NULLIF(current_setting('app.gol_owner', true), '') AND
        workspace_id = NULLIF(current_setting('app.gol_workspace', true), '') AND
        capability_id = NULLIF(current_setting('app.gol_capability', true), '') AND
        installation_id = NULLIF(current_setting('app.gol_installation', true), '')
    $scope$;
BEGIN
    FOREACH relation IN ARRAY ARRAY['gol_instance_revisions','gol_instance_heads','gol_instance_links','gol_instance_documents'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('REVOKE ALL ON %I FROM PUBLIC', relation);
        EXECUTE format('DROP POLICY IF EXISTS scoped_read ON %I', relation);
        EXECUTE format('CREATE POLICY scoped_read ON %I FOR SELECT USING (%s)', relation, scope);
        EXECUTE format('DROP POLICY IF EXISTS scoped_insert ON %I', relation);
        EXECUTE format('CREATE POLICY scoped_insert ON %I FOR INSERT WITH CHECK (%s)', relation, scope);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO galadril_app', relation);
        IF relation = 'gol_instance_heads' THEN
            EXECUTE format('DROP POLICY IF EXISTS scoped_update ON %I', relation);
            EXECUTE format('CREATE POLICY scoped_update ON %I FOR UPDATE USING (%s) WITH CHECK (%s)', relation, scope, scope);
            EXECUTE format('GRANT UPDATE ON %I TO galadril_app', relation);
        ELSIF relation <> 'gol_instance_revisions' THEN
            EXECUTE format('DROP POLICY IF EXISTS scoped_delete ON %I', relation);
            EXECUTE format('CREATE POLICY scoped_delete ON %I FOR DELETE USING (%s)', relation, scope);
            EXECUTE format('GRANT DELETE ON %I TO galadril_app', relation);
        END IF;
    END LOOP;
END
$security$;
