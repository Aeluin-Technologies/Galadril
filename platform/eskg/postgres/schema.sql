-- Operator-owned schema. Apply manually as the migration owner, never at startup.
BEGIN;
CREATE SCHEMA eskg;
REVOKE ALL ON SCHEMA eskg FROM PUBLIC;
GRANT USAGE ON SCHEMA eskg TO galadril_app;

CREATE TABLE eskg.frontier (
    tenant text NOT NULL,
    domain_key text NOT NULL,
    position bigint NOT NULL DEFAULT 0 CHECK (position >= 0),
    anchor bytea NOT NULL DEFAULT decode(repeat('00',32),'hex') CHECK (octet_length(anchor)=32),
    epoch bigint NOT NULL DEFAULT 1 CHECK (epoch>0),
    known_at bigint,
    PRIMARY KEY (tenant,domain_key),
    CHECK ((position=0)=(known_at IS NULL))
);
CREATE TABLE eskg.journal (
    tenant text NOT NULL,
    domain_key text NOT NULL,
    position bigint NOT NULL CHECK (position>0),
    actor bytea NOT NULL CHECK (octet_length(actor)=32),
    request_key text NOT NULL CHECK (octet_length(request_key) BETWEEN 1 AND 256),
    business_key text NOT NULL CHECK (octet_length(business_key) BETWEEN 1 AND 256),
    envelope bytea NOT NULL CHECK (octet_length(envelope) BETWEEN 1 AND 1056768),
    digest bytea NOT NULL CHECK (digest=sha256(envelope)),
    recorded_at bigint NOT NULL,
    recording bytea NOT NULL CHECK (octet_length(recording)=32),
    PRIMARY KEY (tenant,domain_key,position),
    UNIQUE (tenant,domain_key,actor,request_key),
    UNIQUE (tenant,domain_key,business_key),
    FOREIGN KEY (tenant,domain_key) REFERENCES eskg.frontier
);
CREATE TABLE eskg.pending (
    tenant text NOT NULL,
    domain_key text NOT NULL,
    position bigint NOT NULL,
    PRIMARY KEY (tenant,domain_key),
    FOREIGN KEY (tenant,domain_key,position) REFERENCES eskg.journal
);
CREATE TABLE eskg.result (
    tenant text NOT NULL,
    domain_key text NOT NULL,
    position bigint NOT NULL,
    produced_at bigint NOT NULL,
    proof_recorded_at bigint NOT NULL CHECK (proof_recorded_at>=produced_at),
    body bytea NOT NULL CHECK (octet_length(body) BETWEEN 1 AND 1048576),
    body_pin bytea NOT NULL CHECK (body_pin=sha256(body)),
    proof bytea NOT NULL CHECK (octet_length(proof) BETWEEN 1 AND 1048576),
    proof_pin bytea NOT NULL CHECK (proof_pin=sha256(proof)),
    PRIMARY KEY (tenant,domain_key,position),
    FOREIGN KEY (tenant,domain_key,position) REFERENCES eskg.journal
);
CREATE TABLE eskg.posting (
    tenant text NOT NULL,
    domain_key text NOT NULL,
    position bigint NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal BETWEEN 1 AND 1024),
    input bytea NOT NULL CHECK (octet_length(input)=32),
    consumer bytea NOT NULL CHECK (octet_length(consumer)=32),
    PRIMARY KEY (tenant,domain_key,position,ordinal),
    FOREIGN KEY (tenant,domain_key,position) REFERENCES eskg.result
);
CREATE INDEX eskg_reverse ON eskg.posting (tenant,domain_key,input,position,ordinal);
CREATE TABLE eskg.outbox (
    tenant text NOT NULL,
    domain_key text NOT NULL,
    position bigint NOT NULL,
    intent bytea NOT NULL CHECK (octet_length(intent) BETWEEN 1 AND 1048576),
    pin bytea NOT NULL CHECK (pin=sha256(intent)),
    PRIMARY KEY (tenant,domain_key,position),
    FOREIGN KEY (tenant,domain_key,position) REFERENCES eskg.result
);
CREATE TABLE eskg.activation (
    tenant text NOT NULL,
    domain_key text NOT NULL,
    position bigint NOT NULL,
    known_at bigint NOT NULL,
    anchor bytea NOT NULL CHECK (octet_length(anchor)=32),
    PRIMARY KEY (tenant,domain_key,position),
    FOREIGN KEY (tenant,domain_key,position) REFERENCES eskg.outbox
);

DO $policies$
DECLARE target text;
BEGIN
    FOREACH target IN ARRAY ARRAY['frontier','journal','pending','result','posting','outbox','activation'] LOOP
        EXECUTE format('ALTER TABLE eskg.%I ENABLE ROW LEVEL SECURITY',target);
        EXECUTE format('ALTER TABLE eskg.%I FORCE ROW LEVEL SECURITY',target);
        EXECUTE format($policy$
            CREATE POLICY isolated ON eskg.%I FOR ALL TO galadril_app
            USING (tenant=NULLIF(current_setting('app.tenant_id',true),'')
               AND domain_key=NULLIF(current_setting('app.eskg_domain',true),''))
            WITH CHECK (tenant=NULLIF(current_setting('app.tenant_id',true),'')
               AND domain_key=NULLIF(current_setting('app.eskg_domain',true),''))
        $policy$,target);
    END LOOP;
END
$policies$;
REVOKE ALL ON ALL TABLES IN SCHEMA eskg FROM PUBLIC;
GRANT SELECT ON ALL TABLES IN SCHEMA eskg TO galadril_app;
GRANT INSERT ON eskg.journal, eskg.pending, eskg.result, eskg.posting,
    eskg.outbox, eskg.activation TO galadril_app;
GRANT INSERT (tenant,domain_key) ON eskg.frontier TO galadril_app;
GRANT UPDATE (position,anchor,known_at) ON eskg.frontier TO galadril_app;
GRANT DELETE ON eskg.pending TO galadril_app;
COMMIT;
