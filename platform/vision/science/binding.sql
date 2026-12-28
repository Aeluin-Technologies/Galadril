-- Optional, operator-owned upgrade after Vision execution fence 005.
-- The worker's closed result remains unchanged. This private anchor binds
-- the successful effect to its exact journal command and receipt.
BEGIN;
ALTER TABLE public.pipeline_executions
    ADD COLUMN study_domain TEXT,
    ADD COLUMN study_anchor BYTEA,
    ADD CONSTRAINT study_binding_complete CHECK (
        (study_domain IS NULL AND study_anchor IS NULL) OR (
            study_domain IS NOT NULL AND octet_length(study_domain) BETWEEN 1 AND 256
            AND study_anchor IS NOT NULL
            AND NOT retry_pending AND error IS NULL AND lease_token IS NOT NULL
            AND prepared_native_input_sha256 IS NULL
            AND prepared_native_authorization IS NULL
            AND (
                (status = 'running' AND result IS NULL
                    AND result_wire IS NULL AND result_checkpoint IS NULL
                    AND (prepared_result_wire IS NULL OR (
                        prepared_admission_sha256 = sink_admission_sha256
                        AND (prepared_result_wire::jsonb #> '{output,data}')
                            IS NOT DISTINCT FROM effect_result
                    )))
                OR (status = 'completed' AND result IS NOT NULL
                    AND result_wire IS NOT NULL AND result_checkpoint IS NOT NULL
                    AND prepared_result_wire IS NULL
                    AND (result #> '{output,data}') IS NOT DISTINCT FROM effect_result)
            )
            AND octet_length(study_anchor) = 32
            AND sink_effect_committed
            AND effect_marker_xid IS NOT NULL
            AND effect_result IS NOT NULL
            AND effect_result->>'status' IS NOT DISTINCT FROM 'success'
            AND sink_admission_sha256 IS NOT NULL
            AND sink_payload_sha256 IS NOT NULL
        )
    );

-- Ordinary ledger readers bind only the tenant. Keep these records private
-- to the scoped journal transaction, including during pending corrections.
-- The owner must use dedicated connections without inherited session scope.
CREATE POLICY study_execution_scope ON public.pipeline_executions
    AS RESTRICTIVE FOR ALL TO PUBLIC
    USING (
        study_domain IS NULL OR
        study_domain = NULLIF(pg_catalog.current_setting('app.eskg_domain', TRUE), '')
    );

-- Returning a bound row to the ordinary replay namespace would let an old
-- receipt bypass current-head verification. Supersede by a new execution.
CREATE FUNCTION public.vision_preserve_study_binding()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $preserve$
BEGIN
    -- This trigger enforces monotonicity even if a future adapter writes
    -- more columns. The owner still verifies the lease token, live domain
    -- and action permit under both locks. No SQL flag grants authority.
    IF TG_OP = 'UPDATE' AND OLD.status = 'running' THEN
        IF NEW.lease_expires_at > clock_timestamp()
            AND ((OLD.lease_expires_at <= clock_timestamp()
                    AND NEW.lease_token <> OLD.lease_token)
                OR (OLD.lease_expires_at > clock_timestamp()
                    AND NEW.lease_token = OLD.lease_token
                    AND NEW.lease_expires_at >= OLD.lease_expires_at))
            AND to_jsonb(OLD) - ARRAY['lease_token','lease_expires_at','updated_at']
                = to_jsonb(NEW) - ARRAY['lease_token','lease_expires_at','updated_at']
        THEN
            RETURN NEW;
        END IF;
        IF OLD.lease_expires_at > clock_timestamp()
            AND NEW.prepared_result_wire IS NOT NULL
            AND (OLD.prepared_result_wire IS NULL
                OR OLD.prepared_result_wire = NEW.prepared_result_wire)
            AND to_jsonb(OLD) - ARRAY['prepared_result_wire','prepared_admission_sha256']
                = to_jsonb(NEW) - ARRAY['prepared_result_wire','prepared_admission_sha256']
        THEN
            RETURN NEW;
        END IF;
        IF OLD.lease_expires_at > clock_timestamp()
            AND NEW.status = 'completed' AND OLD.prepared_result_wire IS NOT NULL
            AND NEW.result_wire = OLD.prepared_result_wire
            AND to_jsonb(OLD) - ARRAY['status','result','result_wire','updated_at',
                'prepared_result_wire','prepared_admission_sha256','result_checkpoint']
                = to_jsonb(NEW) - ARRAY['status','result','result_wire','updated_at',
                    'prepared_result_wire','prepared_admission_sha256','result_checkpoint']
        THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'immutable study execution' USING ERRCODE = '23514';
END
$preserve$;

REVOKE ALL ON FUNCTION public.vision_preserve_study_binding() FROM PUBLIC;
CREATE TRIGGER preserve_study_binding
    BEFORE UPDATE OR DELETE ON public.pipeline_executions
    FOR EACH ROW WHEN (OLD.study_domain IS NOT NULL)
    EXECUTE FUNCTION public.vision_preserve_study_binding();
COMMIT;
