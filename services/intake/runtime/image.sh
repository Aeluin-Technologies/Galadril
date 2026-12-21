#!/usr/bin/env bash
# Exercise the real OCI entrypoint and the private executable without credentials.
set -euo pipefail

bash "$1"
image=$2
[[ "$(docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Config.WorkingDir}} {{.Config.User}}' "$image")" == "linux/amd64 / 65532:65532" ]]

mounts=(--read-only --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m
    --tmpfs /run/intake-runtime:rw,nosuid,nodev,exec,size=4m,mode=0700,uid=65532,gid=65532)
isolation=(--rm --pull=never --network=none "${mounts[@]}" --cap-drop=ALL --security-opt=no-new-privileges)
docker run "${isolation[@]}" --entrypoint /intake-bindings "$image" --probe
docker run "${isolation[@]}" "$image" --preview 2>&1 | tee "$TEST_TMPDIR/startup.log"
[[ "$(grep -cF 'Intake preview passed' "$TEST_TMPDIR/startup.log")" == 1 ]]
if grep -Eq 'NoClassDefFoundError|ClassNotFoundException|Listening on: .+://' "$TEST_TMPDIR/startup.log"; then
    echo "Unexpected missing runtime class or inbound socket" >&2
    exit 1
fi
docker run "${isolation[@]}" "$image" --verify-gol

# Two replicas contend for one partition. Confirm absence in S3 before
# committing a late event. Neither this nor an empty event needs a grant.
broker_image=redpandadata/redpanda:v26.2.2@sha256:468bd13a9f2bd24794cb7fddc867c767fb1008b9a07b297b89fde48c564d7d96
store_image=rustfs/rustfs:1.0.1@sha256:1803faef57627e2d9c2e7d89d655d712ddded5389040054987163043fecb6a3c
client_image=bitnamilegacy/minio-client:2025.7.21-debian-12-r3@sha256:73bd39f7899a0cef12b8dd5df13aa93a3ed1aaa44236542442e9ac76819ac158
work=$(mktemp -d "$TEST_TMPDIR/replicas.XXXXXXXX")
mkdir "$work/schemas"
cp -L schemas/avro/*.avsc "$work/schemas/"
head -c 32 /dev/urandom > "$work/intake-key"
head -c 32 /dev/urandom > "$work/kafka-key"
export RUSTFS_SECRET_KEY
RUSTFS_SECRET_KEY=$(head -c 24 /dev/urandom | base64)
cat > "$work/connectors.yaml" <<YAML
registry:
  endpoint: http://127.0.0.1:50054
connectors:
  kafka:
    brokers: ["redpanda:9092"]
    consumer_group: galadril-e2e
    schema_registry: http://redpanda:8081
  s3:
    endpoint: http://rustfs:9000
    region: us-east-1
    bucket: lake
    bucket_notifications: s3-notification
    access_key: fixture
    secret_key: "$RUSTFS_SECRET_KEY"
YAML
chmod 0555 "$work/schemas"
chmod 0444 "$work/intake-key" "$work/kafka-key" "$work/connectors.yaml"
network=$(docker network create --internal "bronze-${work##*/}")
children=()
observation_env=()
cleanup() {
    local status=$?
    for child in "${children[@]}"; do
        if ((status != 0 && ${#observation_env[@]} == 0)) && [[ "$child" != "$broker" && "$child" != "${storage:-}" ]]; then
            docker logs --tail 40 "$child" >&2 || true
        elif ((status != 0)); then
            docker inspect --format 'running={{.State.Running}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}' "$child" >&2 || true
        fi
        docker rm -fv "$child" > /dev/null || echo "Replica cleanup failed" >&2
    done
    if declare -F stop_observation >/dev/null; then stop_observation; fi
    docker network rm "$network" > /dev/null
}
trap cleanup EXIT
broker=$(docker run --detach --network "$network" --network-alias redpanda \
    "$broker_image" redpanda start --mode dev-container --smp 1 --memory 512M --node-id 0 \
    --kafka-addr PLAINTEXT://0.0.0.0:9092 --advertise-kafka-addr PLAINTEXT://redpanda:9092 \
    --schema-registry-addr 0.0.0.0:8081)
children+=("$broker")
deadline=$((SECONDS + 90))
until docker exec "$broker" rpk cluster health --exit-when-healthy >/dev/null 2>&1; do
    ((SECONDS < deadline)) || exit 1
    sleep 1
done
docker exec "$broker" rpk topic create s3-notification --partitions 1 --replicas 1
storage=$(docker run --detach --network "$network" --network-alias rustfs \
    -e RUSTFS_ACCESS_KEY=fixture -e RUSTFS_SECRET_KEY -e RUSTFS_CHECK_UPDATE=false \
    "$store_image" rustfs /data)
children+=("$storage")
until docker exec "$storage" curl -fsS http://127.0.0.1:9000/health/ready >/dev/null 2>&1; do
    ((SECONDS < deadline)) || exit 1
    sleep 1
done
docker run --rm --network "$network" -e RUSTFS_SECRET_KEY --entrypoint /bin/sh "$client_image" -ec \
    'mc alias set local http://rustfs:9000 fixture "$RUSTFS_SECRET_KEY" && mc mb local/lake'
unset RUSTFS_SECRET_KEY
if [[ $# == 6 ]]; then
    source "$3"
    start_observation
fi
launch_replica() {
    child=$(docker run --init --detach --pull=never --network "$1" "${mounts[@]}" --cap-drop=ALL \
        --security-opt=no-new-privileges \
        -e GALADRIL_INGESTION_GATEWAY_URL=http://127.0.0.1:8081 \
        -e GALADRIL_INGESTION_KEY_FILE=/run/ingestion-secrets/intake-key \
        -e INTAKE_BOOTSTRAP_PATH=/e2e/connectors.yaml \
        -e OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317 \
        -e OTEL_EXPORTER_OTLP_PROTOCOL=grpc \
        "${observation_env[@]}" \
        -v "$work/intake-key:/run/ingestion-secrets/intake-key:ro" \
        -v "$work/kafka-key:/run/ingestion-delivery/kafka-key:ro" \
        -v "$work/connectors.yaml:/e2e/connectors.yaml:ro" -v "$work/schemas:/schemas:ro" "$image")
    children+=("$child")
}
for replica in 1 2; do
    launch_replica "$network"
done
wait_for_group() {
    local size=$1 offset=$2 state deadline=$((SECONDS + 75))
    while ((SECONDS < deadline)); do
        for child in "${children[@]}"; do
            [[ $(docker inspect --format '{{.State.Running}}' "$child") == true ]] || return 1
        done
        state=$(docker exec "$broker" rpk group describe galadril-e2e --format json) || state=""
        if grep -Eq '"state":[[:space:]]*"Stable"' <<< "$state" &&
            grep -Eq "\"members\":[[:space:]]*$size([,}]|$)" <<< "$state" &&
            grep -Eq "\"current_offset\":[[:space:]]*$offset([,}]|$)" <<< "$state"; then
            return 0
        fi
        sleep 1
    done
    echo "Consumer group did not reach size $size and offset $offset" >&2
    return 1
}
notify() {
    # Small records may be sent uncompressed even by a compressing client.
    # Exercise the native consumer with a compressible S3 notification batch.
    printf '%s%2048s\n' "$1" '' | docker exec -i "$broker" rpk topic produce s3-notification --compression "$2"
}
notify '{"Records":[]}' none
wait_for_group 2 1
# Only the partition owner's departure exercises a transfer. The members
# inventory also includes the idle consumer, so inspect the assignment alone.
group=$(docker exec "$broker" rpk group describe galadril-e2e --format json)
assignment=${group%%\"members_details\"*}
owner=
survivor=
for child in "${children[@]:2}"; do
    address=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$child")
    [[ -n "$address" ]]
    if [[ $assignment == *"\"host\":\"$address\""* ]]; then
        owner=$child
    else
        survivor=$child
    fi
done
[[ -n "$owner" && -n "$survivor" ]]
docker stop --time 30 "$owner"
docker rm -v "$owner"
children=("$broker" "$storage" "$survivor")
notify '{"Records":[{"eventName":"s3:ObjectCreated:Copy","s3":{"bucket":{"name":"lake"},"object":{"key":"lab/raw/default/retired.txt"}}}]}' snappy
wait_for_group 1 2
echo "Single-partition failover committed both notifications"
if declare -F verify_observation >/dev/null; then
    verify_observation
    source "$6"
    verify_admission "$4" "$5"
fi
