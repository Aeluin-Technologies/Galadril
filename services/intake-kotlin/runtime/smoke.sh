#!/usr/bin/env bash
set -euo pipefail

output="$TEST_TMPDIR/preview.log"
if [[ "$1" == jvm ]]; then
    command=("../${2#external/}" -jar "$3/quarkus-app/quarkus-run.jar")
else
    command=("$2")
fi

status=0
"${command[@]}" >"$output" 2>&1 || status=$?
cat "$output"
[[ $status == 0 ]]
[[ "$(grep -cF 'Intake preview passed' "$output")" == 1 ]]
