#!/usr/bin/env bash
# Run concurrent independent bindings and require failure without mounted keys.
set -euo pipefail

output="$TEST_TMPDIR/preview.log"
if [[ "$1" == jvm ]]; then
    launcher="$PWD/../${2#external/}"
    args=(-jar "$PWD/$3/quarkus-app/quarkus-run.jar")
else
    launcher="$PWD/$2"
    args=()
fi

ln -s "$PWD/${!#}" "$TEST_TMPDIR/intake-bindings"
cd "$TEST_TMPDIR"
# Quarkus extracts libsnappyjava.so under a fixed name. Give each process
# a private directory, as the isolated container filesystems do in service.
run_intake() {
    local scratch
    scratch=$(mktemp -d "$TEST_TMPDIR/intake.XXXXXXXX")
    "$launcher" "-Djava.io.tmpdir=$scratch" "${args[@]}" "$@"
}
run_intake --preview >"$output" 2>&1 || { cat "$output"; exit 1; }
cat "$output"
if grep -Eq 'NoClassDefFoundError|ClassNotFoundException|Listening on: .+://' "$output"; then
    echo "Unexpected missing runtime class or inbound socket" >&2
    exit 1
fi
[[ "$(grep -cF 'Intake preview passed' "$output")" == 1 ]]

checks=()
for run in 1 2; do
    run_intake --verify-gol >"check-$run.log" 2>&1 &
    checks+=("$!")
done
for pid in "${checks[@]}"; do
    wait "$pid" || { cat check-*.log; exit 1; }
done
status=0
run_intake >unconfigured.log 2>&1 || status=$?
[[ $status == 1 ]] || { cat unconfigured.log; exit 1; }
echo "Both GOL projection sessions passed and unconfigured ingestion failed closed"
