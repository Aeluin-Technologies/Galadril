-- Untrusted lookup keys only. Release still requires the signed report and lineage.
CREATE INDEX IF NOT EXISTS idx_eskg_partition_run
ON public.eskg_events (tenant_id, (properties->>'record_id'))
WHERE octet_length(properties#>>'{gol_value,partition_report}') BETWEEN 1 AND 131072
  AND octet_length(properties->>'record_id') = 64;

CREATE INDEX IF NOT EXISTS idx_eskg_partition_recent
ON public.eskg_events (
    tenant_id,
    (properties#>>'{gol_value,pipeline_id}'),
    (properties#>>'{gol_value,step_id}'),
    event_time DESC, event_id
)
WHERE octet_length(properties#>>'{gol_value,partition_report}') BETWEEN 1 AND 131072
  AND octet_length(properties#>>'{gol_value,pipeline_id}') BETWEEN 1 AND 128
  AND octet_length(properties#>>'{gol_value,step_id}') BETWEEN 1 AND 128;
