#!/usr/bin/env bash
# Run only the acquisition role. No Bronze keys, user endpoints or published ports.
set -euo pipefail

bash "$1"
image=$2
source "$3"
work=$(mktemp -d "$TEST_TMPDIR/acquire.XXXXXXXX")
cp -L "$4" "$work/simulator.py"
chmod 0444 "$work/simulator.py"
# The unprivileged peer creates a private 0700 subdirectory inside this
# test-specific scratch mount. Only that subdirectory reaches the worker.
mkdir -m 1777 "$work/fixture"
network=$(docker network create --internal "acquire-${work##*/}")
children=()
cleanup() {
    local status=$?
    if ((status != 0)); then
        for child in "${children[@]}"; do
            docker inspect --format 'running={{.State.Running}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}' "$child" >&2 || true
        done
    fi
    if ((${#children[@]})); then
        docker rm -fv "${children[@]}" >/dev/null || echo "Fixture cleanup failed" >&2
    fi
    stop_observation
    docker network rm "$network" >/dev/null
}
trap cleanup EXIT

python_image=python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f
curl_image=curlimages/curl:8.22.0@sha256:58adaa4e8dca9c988bae2aba4ab3434a0bb2da16bbe3f92dec39ec7785166777
isolation=(--read-only --cap-drop=ALL --security-opt=no-new-privileges)
storage=$(docker run --detach --network "$network" "${isolation[@]}" --entrypoint sleep "$curl_image" 900)
children+=("$storage")
start_observation
peer=$(docker run --detach --network "$network" "${isolation[@]}" --user 65532:65532 \
    -v "$work/fixture:/fixture" -v "$work/simulator.py:/simulator.py:ro" "$python_image" python -IB /simulator.py)
children+=("$peer")
deadline=$((SECONDS + 30))
until docker logs "$peer" 2>/dev/null | grep -Fx ready >/dev/null; do
    ((SECONDS < deadline)) || exit 1
    [[ $(docker inspect --format '{{.State.Running}}' "$peer") == true ]]
    sleep 1
done

started=$(date +%s%3N)
worker=$(docker run --init --detach --pull=never --network "container:$peer" "${isolation[@]}" \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m --memory=768m \
    --tmpfs /run/intake-runtime:rw,nosuid,nodev,exec,size=4m,mode=0700,uid=65532,gid=65532 \
    -v "$work/fixture/config:/run/acquisition:ro" "${observation_env[@]}" \
    -e OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317 -e OTEL_EXPORTER_OTLP_PROTOCOL=grpc \
    "$image" --acquire)
children+=("$worker")
[[ -z "$(docker port "$peer")" ]]
deadline=$((SECONDS + 180))
while ((SECONDS < deadline)); do
    [[ $(docker inspect --format '{{.State.Running}}' "$peer") == true ]]
    [[ $(docker inspect --format '{{.State.Running}}' "$worker") == true ]]
    docker stats --no-stream --format 'cpu={{.CPUPerc}} memory={{.MemUsage}} tasks={{.PIDs}}' "$worker"
    summary=$(docker logs "$peer" 2>/dev/null | grep -E '^leases=70 [a-z0-9._= ]+$' || true)
    [[ -z "$summary" ]] || break
    sleep 1
done
[[ -n "$summary" ]] || { echo "Acquisition workload timed out" >&2; exit 1; }
first=$(docker logs "$peer" 2>/dev/null | sed -n 's/^first_ms=\([0-9]\+\)$/\1/p')
[[ "$first" =~ ^[0-9]+$ ]]
echo "$obs_engine startup_to_first_lease_ms=$((first - started)) $summary"

obs_receipts
GF_SECURITY_ADMIN_PASSWORD="$obs_password" "$obs_probe" "$storage" "$obs_engine" acquire
[[ $(docker inspect --format '{{.State.Running}}' "$peer") == true ]]
[[ $(docker inspect --format '{{.State.Running}}' "$worker") == true ]]
docker logs "$worker" 2>&1 | awk '/private-source-|private-feed-canary|x-acquisition-proof/ { leaked=1 }
    END { if (leaked) { print "Sensitive data in worker log"; exit 1 } }'
