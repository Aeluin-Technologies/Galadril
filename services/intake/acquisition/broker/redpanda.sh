#!/usr/bin/env bash
# Private Firecracker VM only, never use an operator cluster.
set -euo pipefail

image=redpandadata/redpanda:v26.2.2@sha256:468bd13a9f2bd24794cb7fddc867c767fb1008b9a07b297b89fde48c564d7d96
broker=$(docker run --detach --network none \
    "$image" redpanda start --mode dev-container --smp 1 --memory 512M --node-id 0 \
    --kafka-addr 127.0.0.1:9092 --advertise-kafka-addr 127.0.0.1:9092)
trap 'docker rm --force --volumes "$broker" >/dev/null' EXIT
deadline=$((SECONDS + 90))
until docker exec "$broker" rpk cluster health --exit-when-healthy >/dev/null 2>&1; do
    if (( SECONDS >= deadline )); then exit 1; fi
    sleep 1
done
docker exec "$broker" rpk topic create snapshot --partitions 2 --replicas 1
{
    printf 'older-%s\n' {1..20}
    printf 'newest%2048s\n' ''
} | docker exec -i "$broker" rpk topic produce snapshot --partition 0 --compression snappy
jdk=$(dirname "$(dirname "$(realpath "../${2#external/}")")")
docker run --rm --network "container:$broker" --read-only --user 65532:65532 \
    --cap-drop=ALL --security-opt=no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m \
    --tmpfs /run/intake-runtime:rw,nosuid,nodev,exec,size=4m,mode=0700,uid=65532,gid=65532 \
    -v "$jdk:/jdk:ro" -v "$(realpath "$1"):/reader.jar:ro" \
    --entrypoint /jdk/bin/java "$image" -Djava.io.tmpdir=/run/intake-runtime -jar /reader.jar
groups=$(docker exec "$broker" rpk group list --format json)
[[ $groups == '[]' || $groups == 'null' ]]
