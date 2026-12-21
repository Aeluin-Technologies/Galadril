#!/usr/bin/env bash
# Resolve the pinned catalog in the actual image without a network or any deployment credentials.
set -euo pipefail
export LC_ALL=C

bash "$1"
image=$2
engine=$3
schemes=$4
readers=$5
log="$TEST_TMPDIR/inventory.log"
[[ "$(docker image inspect --format '{{.Config.User}}' "$image")" == 65532:65532 ]]
docker run --rm --pull=never --network=none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --memory=768m \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m \
    --tmpfs /run/intake-runtime:rw,nosuid,nodev,exec,size=4m,mode=0700,uid=65532,gid=65532 \
    "$image" --verify-catalog >"$log" 2>&1 || {
        grep -E '^inventory [a-z]+ [a-z0-9.+_-]+$' "$log" >&2 || true
        exit 1
    }

{
    echo "inventory engine $engine"
    echo 'inventory version 4.18.5'
    sed 's/^/inventory component /' "$schemes"
    awk -F '\t' -v engine="$engine" 'NR > 1 && (engine == "jvm" ? $4 : $5) == "yes" {
        print "inventory reader", $1, $2
    }' "$readers" | sort
    echo 'inventory templates private-only'
} >"$TEST_TMPDIR/expected"
grep '^inventory ' "$log" >"$TEST_TMPDIR/observed"
diff -u "$TEST_TMPDIR/expected" "$TEST_TMPDIR/observed"
cat "$TEST_TMPDIR/observed"
