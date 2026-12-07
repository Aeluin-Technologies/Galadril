CREATE SCHEMA IF NOT EXISTS vision_runtime;

CREATE TABLE IF NOT EXISTS vision_runtime.ray_generation (
    scope text NOT NULL CHECK (length(scope) BETWEEN 1 AND 128),
    worker_id uuid NOT NULL,
    nonce uuid NOT NULL,
    tenant text NOT NULL CHECK (length(tenant) BETWEEN 1 AND 128),
    binding text NOT NULL CHECK (length(binding) BETWEEN 1 AND 128),
    profile text NOT NULL CHECK (length(profile) BETWEEN 1 AND 128),
    model text NOT NULL CHECK (length(model) BETWEEN 1 AND 128),
    requirements jsonb NOT NULL CHECK (jsonb_typeof(requirements) = 'object'),
    ray_session text,
    ray_job text,
    ray_actor text,
    PRIMARY KEY (scope, worker_id),
    CHECK (
        num_nonnulls(ray_session, ray_job, ray_actor) IN (0, 3) AND
        length(ray_session) BETWEEN 1 AND 128 AND
        length(ray_job) BETWEEN 1 AND 128 AND
        length(ray_actor) BETWEEN 1 AND 128
    )
);

REVOKE ALL ON SCHEMA vision_runtime FROM PUBLIC;
REVOKE ALL ON TABLE vision_runtime.ray_generation FROM PUBLIC;

-- Inspect the bigint advisory lock on the backend executing the statement.
CREATE OR REPLACE FUNCTION vision_runtime.ray_scope_held(scope text)
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH key AS (SELECT hashtextextended('galadril-vision-ray:' || scope, 0) AS value)
    SELECT EXISTS (
        SELECT 1 FROM pg_locks CROSS JOIN key
        WHERE locktype = 'advisory' AND pid = pg_backend_pid()
          AND mode = 'ExclusiveLock' AND granted AND objsubid = 1
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND classid = ((key.value >> 32) & 4294967295)::oid
          AND objid = (key.value & 4294967295)::oid
    );
$$;

CREATE OR REPLACE FUNCTION vision_runtime.ray_scope_owned(scope text, owner text)
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT current_setting('galadril.ray_journal_owner', true) IS NOT DISTINCT FROM owner
       AND vision_runtime.ray_scope_held(scope);
$$;

REVOKE ALL ON FUNCTION vision_runtime.ray_scope_held(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION vision_runtime.ray_scope_owned(text, text) FROM PUBLIC;
