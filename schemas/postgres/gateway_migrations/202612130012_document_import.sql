-- Original source selections are ledger-only. Existing links remain local.
ALTER TABLE gol_instance_revisions ADD COLUMN IF NOT EXISTS document_import JSONB
    CHECK (document_import IS NULL OR
        (revision = 1 AND jsonb_typeof(document_import) = 'object'));
