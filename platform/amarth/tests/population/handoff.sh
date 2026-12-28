#!/bin/bash
# Keep the synthetic computation in its own networkless action.
set -euo pipefail

printf '%s  %s\n' "$4" "$3" | sha256sum -c -
export AMARTH_REGISTER_PLAN="$4"
printf '%s  %s\n' "$6" "$5" | sha256sum -c -
export AMARTH_PAIR_PLAN="$6"
[[ "$2" == platform/amarth/tests/population_effect && -x "$2" ]]
# A stale override must never select the command, even in this test process.
export AMARTH_TEST_PROVIDER=/usr/bin/false
unset AMARTH_REGISTER_BATCH
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
exec "$1" --test-threads=1 --nocapture
