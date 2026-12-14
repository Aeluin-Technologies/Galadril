-- An owner-authorized compiler disclosure is distinct from a human read.
ALTER TABLE plugin_vault_audit
    DROP CONSTRAINT IF EXISTS plugin_vault_audit_purpose_check,
    ADD CONSTRAINT plugin_vault_audit_purpose_check CHECK (purpose IN
        ('create', 'update', 'revoke', 'delete', 'rotate', 'human_read',
         'service_use', 'recover', 'document_inject'));
