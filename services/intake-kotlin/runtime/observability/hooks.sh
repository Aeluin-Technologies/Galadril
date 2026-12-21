#!/usr/bin/env bash
# Sourced by the OCI failover test. Keep every listener on its internal network.
obs_children=()
obs_engine=native
[[ "$image" != local/intake-layout:linux_jvm ]] || obs_engine=jvm
obs_probe=services/intake-kotlin/runtime/observability/probe

stop_observation() {
    if ((${#obs_children[@]})); then
        docker rm -fv "${obs_children[@]}" >/dev/null || echo "Telemetry cleanup failed" >&2
    fi
}

obs_start() {
    local service=$1 command=$2 ref
    shift 2
    ref=$(awk -v name="$service:" '/^  [^ ]/ { inside = ($1 == name) }
        inside && $1 == "image:" { print $2; exit }' infrastructure/docker/observability.yaml)
    [[ -n "$ref" ]]
    obs_container=$(docker run --detach --network "$network" --network-alias "$service" \
        "$@" "$ref" ${command:+"$command"})
    obs_children+=("$obs_container")
}

obs_wait() {
    local endpoint=$1 deadline=$((SECONDS + 120))
    until docker exec "$storage" curl --noproxy '*' -fs --max-time 3 "http://$endpoint" >/dev/null; do
        if ((SECONDS >= deadline)); then
            echo "Readiness failed for ${endpoint%%:*}" >&2
            return 1
        fi
        sleep 1
    done
}

obs_receipts() {
    local deadline=$((SECONDS + 30))
    until docker exec "$storage" curl --noproxy '*' -fs --max-time 3 http://otel-collector:8888/metrics |
        awk '/="otlp"/ && /^otelcol_receiver_accepted_metric_points/ { points += $2 }
             /="otlp"/ && /^otelcol_receiver_accepted_spans/ { spans += $2 }
             END {
                 printf "Collector accepted %d OTLP points and %d spans\n", points, spans
                 exit !(points > 0 && spans > 0)
             }'; do
        ((SECONDS < deadline)) || return 1
        sleep 2
    done
}

start_observation() {
    local configs=infrastructure/observability
    observation_env=(-e QUARKUS_OTEL_METRIC_EXPORT_INTERVAL=5s -e OTEL_METRIC_EXPORT_INTERVAL=5000
        -e DEPLOYMENT_ENVIRONMENT=test)
    cp -L "$configs"/{mimir,tempo,otel-collector,grafana-datasources,grafana-dashboards}.yaml "$work/"
    mkdir -p "$work/dashboards"/{services,community}
    cp -L "$configs/dashboards/services/intake.json" "$work/dashboards/services/"

    obs_start mimir -config.file=/etc/mimir.yaml --tmpfs /data:rw,mode=1777,size=768m \
        -v "$work/mimir.yaml:/etc/mimir.yaml:ro"
    obs_backends=("$obs_container")
    obs_start tempo -config.file=/etc/tempo.yaml --tmpfs /var/tempo:rw,mode=1777,size=768m \
        -v "$work/tempo.yaml:/etc/tempo.yaml:ro"
    obs_backends+=("$obs_container")
    obs_password=$(head -c 24 /dev/urandom | base64)
    GF_SECURITY_ADMIN_PASSWORD="$obs_password" obs_start grafana '' -e GF_SECURITY_ADMIN_PASSWORD \
        -v "$work/grafana-datasources.yaml:/etc/grafana/provisioning/datasources/datasources.yaml:ro" \
        -v "$work/grafana-dashboards.yaml:/etc/grafana/provisioning/dashboards/galadril.yaml:ro" \
        -v "$work/dashboards:/var/lib/grafana/dashboards:ro"
    obs_backends+=("$obs_container")
    obs_wait mimir:9009/ready
    obs_wait tempo:3200/ready
    obs_wait grafana:3000/api/health
    obs_start otel-collector --config=/etc/otelcol-contrib/config.yaml -e GALADRIL_TRACE_DECISION_WAIT=5s \
        -e GALADRIL_TRACE_SUCCESS_SAMPLE_PERCENT=100 \
        -v "$work/otel-collector.yaml:/etc/otelcol-contrib/config.yaml:ro"
    obs_collector=$obs_container
    obs_wait otel-collector:8888/metrics
}

verify_observation() {
    local ip offset service
    local payload='{"Records":[{"eventName":"s3:ObjectCreated:Copy","s3":{"bucket":{"name":"lake"},"object":{"key":"lab/raw/default/retired.txt"}}}]}'
    ip=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "${children[2]}")
    [[ -n "$ip" && -z "$(docker port "${children[2]}")" ]]
    # Only connection refusal passes. An HTTP error still means a listener exists.
    local code=0
    docker exec "$storage" curl --noproxy '*' --max-time 3 -s "http://$ip:8080/q/metrics" >/dev/null || code=$?
    [[ "$code" == 7 ]]

    GF_SECURITY_ADMIN_PASSWORD="$obs_password" "$obs_probe" "$storage" "$obs_engine" before
    obs_receipts
    docker stop --time 10 "$obs_collector" >/dev/null
    notify "$payload" snappy
    wait_for_group 1 3
    sleep 7
    [[ $(docker inspect --format '{{.State.Running}}' "$obs_collector") == false ]]
    docker start "$obs_collector" >/dev/null
    obs_wait otel-collector:8888/metrics

    # Keep the Collector online but stall every query backend through a full
    # export interval. The test trace is produced only after they recover.
    docker pause "${obs_backends[@]}" >/dev/null
    notify "$payload" snappy
    wait_for_group 1 4
    sleep 7
    for service in "${obs_backends[@]}"; do
        [[ $(docker inspect --format '{{.State.Paused}}' "$service") == true ]]
    done
    docker unpause "${obs_backends[@]}" >/dev/null
    obs_wait mimir:9009/ready
    obs_wait tempo:3200/ready
    obs_wait grafana:3000/api/health
    echo "Offset 4 committed with Mimir, Tempo and Grafana suspended"

    # Space observations across export periods so rate and quantile panels
    # must resolve changes on the surviving replica.
    for offset in 5 6; do
        sleep 7
        notify "$payload" snappy
        wait_for_group 1 "$offset"
    done
    printf '%s\n' "$payload" | docker exec -i "$broker" rpk topic produce s3-notification \
        -H traceparent:00-11111111111111111111111111111111-2222222222222222-01 \
        -H tracestate:vendor=must-not-reach-tempo \
        -H private-canary:must-not-reach-tempo >/dev/null
    wait_for_group 1 7
    GF_SECURITY_ADMIN_PASSWORD="$obs_password" "$obs_probe" "$storage" "$obs_engine" after
    obs_receipts
}
