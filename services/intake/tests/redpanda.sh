#!/usr/bin/env bash
# Run the two loopback-only broker contracts in the isolated Docker test VM.
set -euo pipefail

image=redpandadata/redpanda:v26.2.2@sha256:468bd13a9f2bd24794cb7fddc867c767fb1008b9a07b297b89fde48c564d7d96
broker=$(docker run --detach \
    --health-cmd 'rpk cluster health --exit-when-healthy' --health-interval 2s \
    --health-timeout 5s --health-retries 10 \
    -p 127.0.0.1:19092:29092 -p 127.0.0.1:18081:8081 \
    "$image" redpanda start --mode dev-container --smp 1 --memory 512M --node-id 0 \
    --kafka-addr PLAINTEXT://0.0.0.0:9092,OUTSIDE://0.0.0.0:29092 \
    --advertise-kafka-addr PLAINTEXT://127.0.0.1:9092,OUTSIDE://127.0.0.1:19092 \
    --schema-registry-addr 0.0.0.0:8081)
trap 'docker rm --force --volumes "$broker" >/dev/null' EXIT

deadline=$((SECONDS + 90))
while [[ $(docker inspect --format '{{.State.Health.Status}}' "$broker") != healthy ]]; do
    if (( SECONDS >= deadline )) || [[ $(docker inspect --format '{{.State.Running}}' "$broker") != true ]]; then
        docker logs --tail 20 "$broker" >&2
        exit 1
    fi
    sleep 1
done

export INTAKE_SOURCE_TEST_KAFKA=127.0.0.1:19092
export INTAKE_SOURCE_TEST_REGISTRY=127.0.0.1:18081
report="$TEST_TMPDIR/intake-broker.log"
"$1" --ignored --test-threads=1 | tee "$report"
grep -Fq '::mail_notification_commits_only_the_admitted_avro_message ... ok' "$report"
grep -Fq '::publishes_exact_signalprobe_versions_through_redpanda ... ok' "$report"
