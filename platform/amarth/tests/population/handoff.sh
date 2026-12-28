#!/bin/bash
# Keep the synthetic computation in its own networkless action.
set -euo pipefail

printf '%s  %s\n' "$4" "$3" | sha256sum -c -
export AMARTH_REGISTER_PLAN="$4"
printf '%s  %s\n' "$6" "$5" | sha256sum -c -
export AMARTH_PAIR_PLAN="$6"
export AMARTH_TEST_PROVIDER="$PWD/$2"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
exec "$1" --test-threads=1 --nocapture
