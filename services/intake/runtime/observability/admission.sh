#!/usr/bin/env bash
# Continue the same single-partition group after the failover and OTLP checks.
start_authority() {
    local deadline
    cp -L "$1" "$work/peer"
    cp -L "$2" "$work/verify"
    cp -L services/intake/runtime/observability/sampler.py "$work/sampler.py"
    chmod 0555 "$work/peer" "$work/verify"
    chmod 0444 "$work/sampler.py"
    docker exec "$broker" rpk topic create lab.raw.samples --partitions 1 --replicas 1 >/dev/null
    authority=$(docker run --detach --pull=never --network "$network" --read-only \
        --cap-drop=ALL --security-opt=no-new-privileges \
        -v "$work/peer:/peer:ro" -v "$work/connectors.yaml:/fixture/connectors.yaml:ro" \
        -v "$work/intake-key:/fixture/intake-key:ro" --entrypoint /peer "$image")
    obs_children+=("$authority")
    deadline=$((SECONDS + 60))
    until docker logs "$authority" 2>/dev/null | grep -Fx ready >/dev/null; do
        ((SECONDS < deadline)) || return 1
        [[ $(docker inspect --format '{{.State.Running}}' "$authority") == true ]]
        sleep 1
    done
}

sample_worker() {
    # This observer reads only PID accounting. It cannot reach the fixture
    # network, credentials, Docker socket or mount namespace.
    local python=python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f
    sampler=$(docker run --detach --network none --read-only --pid "container:$1" \
        --user 65531:65531 --cap-drop=ALL --security-opt=no-new-privileges \
        -v "$work/sampler.py:/sampler.py:ro" "$python" python -IB /sampler.py)
    obs_children+=("$sampler")
    local deadline=$((SECONDS + 20))
    until docker logs "$sampler" 2>/dev/null | grep -F '"ticks"' >/dev/null; do
        ((SECONDS < deadline)) || { echo "No workload process samples" >&2; return 1; }
        sleep 1
    done
}

record() {
    printf '{"eventName":"s3:ObjectCreated:Copy","s3":{"bucket":{"name":"lake"},"object":{"key":"lab/raw/default/item-%d.csv"}}}' "$1"
}

send_objects() {
    local slot
    for slot in "$@"; do
        printf '{"Records":['
        record "$slot"
        printf ']}%2048s\n' ''
    done | docker exec -i "$broker" rpk topic produce s3-notification --compression snappy >/dev/null 2>&1
}

send_traced_object() {
    local slot=$1 trace=$2
    printf '{"Records":[%s]}%2048s\n' "$(record "$slot")" '' |
        docker exec -i "$broker" rpk topic produce s3-notification --compression snappy \
            -H "traceparent:00-$trace-2222222222222222-01" \
            -H tracestate:vendor=must-not-reach-tempo >/dev/null 2>&1
}

committed_offset() {
    docker exec "$broker" rpk group describe galadril-e2e --format json |
        sed -nE 's/.*"current_offset":[[:space:]]*([0-9]+).*/\1/p'
}

retire_replica() {
    docker rm -v "${children[2]}" >/dev/null
    children=("$broker" "$storage")
}

verify_admission() {
    local authority sampler loki started burst offset deadline
    echo "Starting private admission peer"
    docker stop --time 30 "${children[2]}" >/dev/null
    retire_replica
    start_authority "$1" "$2"

    cp -L infrastructure/observability/loki.yaml "$work/"
    obs_start loki -config.file=/etc/loki/galadril.yaml --tmpfs /tmp/loki:rw,mode=1777,size=384m \
        -v "$work/loki.yaml:/etc/loki/galadril.yaml:ro"
    loki=$obs_container
    obs_wait loki:3100/ready

    # Share loopback with the private permit and registry peer. It remains
    # available across a fenced consumer exit without publishing any ports.
    observation_env+=(-e HOSTNAME=bronze-load)
    started=$(date +%s%3N)
    launch_replica "container:$authority"
    wait_for_group 1 7
    echo "$obs_engine launch_to_assignment_ms=$(($(date +%s%3N) - started))"
    sample_worker "${children[2]}"

    # Distinct fixed parents for the peer's grant, denial and malformed CSV.
    send_traced_object 0 33333333333333333333333333333333
    send_traced_object 40 44444444444444444444444444444444
    send_traced_object 42 55555555555555555555555555555555
    wait_for_group 1 10
    echo "Initial grant, refusal and invalid batch settled"
    docker stop --time 10 "$loki" >/dev/null
    sleep 7
    send_objects 1 41 43
    wait_for_group 1 13
    echo "Second group settled while Loki was offline"
    docker start "$loki" >/dev/null
    obs_wait loki:3100/ready

    # A slow first grant lets the broker queue fill behind it.
    burst=$(date +%s%3N)
    send_objects {2..39}
    offset=$(committed_offset)
    [[ "$offset" =~ ^[0-9]+$ ]]
    ((offset >= 13 && offset < 51))
    echo "$obs_engine queued_notifications=$((51 - offset))"
    wait_for_group 1 51
    sleep 1
    docker logs "$sampler" >"$work/samples" 2>/dev/null

    # A read failure fences the entire notification, including its denied
    # sibling. The fresh consumer must re-read both before committing.
    notify "{\"Records\":[$(record 44),$(record 45)]}" snappy
    deadline=$((SECONDS + 75))
    while [[ $(docker inspect --format '{{.State.Running}}' "${children[2]}") == true ]]; do
        ((SECONDS < deadline)) || return 1
        sleep 1
    done
    [[ $(docker wait "${children[2]}") == 1 && $(committed_offset) == 51 ]]
    docker logs "$authority" >"$work/before-replay" 2>/dev/null
    echo "Consumer fenced at the uncommitted notification"
    GF_SECURITY_ADMIN_PASSWORD="$obs_password" "$obs_probe" "$storage" "$obs_engine" admitted

    retire_replica
    observation_env+=(-e HOSTNAME=bronze-replay)
    launch_replica "container:$authority"
    wait_for_group 1 52
    echo "Fresh consumer committed the replay"
    docker logs "$authority" >"$work/receipts" 2>/dev/null
    docker run --rm --pull=never --read-only --network "$network" --cap-drop=ALL \
        --security-opt=no-new-privileges -v "$work/verify:/verify:ro" \
        -v "$work/kafka-key:/run/ingestion-delivery/kafka-key:ro" -v "$work/schemas:/schemas:ro" \
        --entrypoint /verify "$image" --ignored --exact --nocapture --test-threads=1 \
        adapters::kafka::ingress::tests::signed_broker_snapshot 2>/dev/null |
        grep -Fx 'Verified 82 signed Vision observations'
    local report="$PWD/services/intake/runtime/observability/report"
    (cd -- "$work" && "$report" "$burst")
}
