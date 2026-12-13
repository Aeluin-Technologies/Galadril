-- Private derived projection of committed revisions. The random archive ID
-- names a single physical object, including across delete/recreate cycles.
CREATE TABLE IF NOT EXISTS gol_instance_archives (
    tenant_id TEXT NOT NULL,
    archive_id UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    owner_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    revision BIGINT NOT NULL CHECK (revision > 0),
    pin BYTEA CHECK (octet_length(pin) = 32),
    retired BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (tenant_id, archive_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS gol_instance_current_archive ON gol_instance_archives
    (tenant_id, owner_id, workspace_id, capability_id, installation_id,
     instance_id, revision) WHERE NOT retired;

-- Only the opaque scheduling envelope is visible to the maintenance scan.
CREATE TABLE IF NOT EXISTS gol_instance_archive_schedule (
    tenant_id TEXT NOT NULL,
    archive_id UUID NOT NULL,
    due_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
    lease UUID,
    PRIMARY KEY (tenant_id, archive_id),
    FOREIGN KEY (tenant_id, archive_id)
        REFERENCES gol_instance_archives (tenant_id, archive_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS gol_instance_archive_due ON gol_instance_archive_schedule
    (due_at, tenant_id);

ALTER TABLE gol_instance_archives ENABLE ROW LEVEL SECURITY;
ALTER TABLE gol_instance_archives FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS archive_scope ON gol_instance_archives;
CREATE POLICY archive_scope ON gol_instance_archives
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', TRUE), '')
        AND owner_id = NULLIF(current_setting('app.gol_owner', TRUE), '')
        AND workspace_id = NULLIF(current_setting('app.gol_workspace', TRUE), '')
        AND capability_id = NULLIF(current_setting('app.gol_capability', TRUE), '')
        AND installation_id = NULLIF(current_setting('app.gol_installation', TRUE), '')
    );
DROP POLICY IF EXISTS archive_claim ON gol_instance_archives;
CREATE POLICY archive_claim ON gol_instance_archives FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', TRUE), '')
        AND EXISTS (
            SELECT 1 FROM gol_instance_archive_schedule AS s
            WHERE s.tenant_id = gol_instance_archives.tenant_id
              AND s.archive_id = gol_instance_archives.archive_id
              AND s.lease::text = NULLIF(current_setting('app.gol_archive_claim', TRUE), '')
              AND s.due_at > statement_timestamp()
        )
    );

ALTER TABLE gol_instance_archive_schedule ENABLE ROW LEVEL SECURITY;
ALTER TABLE gol_instance_archive_schedule FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON gol_instance_archive_schedule;
CREATE POLICY tenant_isolation ON gol_instance_archive_schedule
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', TRUE), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', TRUE), ''));
DROP POLICY IF EXISTS archive_inventory ON gol_instance_archive_schedule;
CREATE POLICY archive_inventory ON gol_instance_archive_schedule FOR SELECT
    USING (current_setting('app.gol_archive_maintenance', TRUE) = 'on'
           AND due_at <= statement_timestamp());
REVOKE ALL ON gol_instance_archives, gol_instance_archive_schedule FROM PUBLIC;

-- The outbox survives source removal until the unversioned object is gone.
-- Fencing the old lease before cleanup leaves a full retirement interval
-- for already submitted PUTs. A replacement gets a distinct object ID.
CREATE OR REPLACE FUNCTION schedule_gol_instance_archive() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    object_id UUID;
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO gol_instance_archives
            (tenant_id, owner_id, workspace_id, capability_id, installation_id,
             instance_id, revision)
        VALUES (NEW.tenant_id, NEW.owner_id, NEW.workspace_id, NEW.capability_id,
                NEW.installation_id, NEW.instance_id, NEW.revision)
        RETURNING archive_id INTO object_id;
        INSERT INTO gol_instance_archive_schedule (tenant_id, archive_id)
        VALUES (NEW.tenant_id, object_id);
    ELSE
        UPDATE gol_instance_archives SET retired = TRUE, pin = NULL
         WHERE tenant_id = OLD.tenant_id AND owner_id = OLD.owner_id
           AND workspace_id = OLD.workspace_id AND capability_id = OLD.capability_id
           AND installation_id = OLD.installation_id AND instance_id = OLD.instance_id
           AND revision = OLD.revision AND NOT retired
         RETURNING archive_id INTO STRICT object_id;
        INSERT INTO gol_instance_archive_schedule (tenant_id, archive_id, due_at)
        VALUES (OLD.tenant_id, object_id, clock_timestamp() + INTERVAL '5 minutes')
        ON CONFLICT (tenant_id, archive_id) DO UPDATE
            SET due_at = EXCLUDED.due_at, lease = NULL;
    END IF;
    RETURN NULL;
END
$$;
DROP TRIGGER IF EXISTS gol_instance_archive_outbox ON gol_instance_revisions;
CREATE TRIGGER gol_instance_archive_outbox
AFTER INSERT OR DELETE ON gol_instance_revisions
FOR EACH ROW EXECUTE FUNCTION schedule_gol_instance_archive();

GRANT SELECT, INSERT, UPDATE, DELETE ON gol_instance_archives,
    gol_instance_archive_schedule TO galadril_app;
