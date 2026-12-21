#!/usr/bin/env bash
set -euo pipefail
export TMPDIR="$TEST_TMPDIR"
"$1" --verify-gol
status=0
"$1" || status=$?
[[ "$status" == 1 ]]
! compgen -G "$TEST_TMPDIR/galadril-intake.*" > /dev/null
