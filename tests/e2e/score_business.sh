#!/usr/bin/env bash
# Run only on the evaluator host, after disposing of the three Galadril stacks.
set -euo pipefail
if [[ $# != 4 || ! -d $1 || -L $1 || ! -f $2 || -L $2 ||
      ! $3 =~ ^[1-9][0-9]*$ || ! $4 =~ ^[1-9][0-9]*$ ]]; then
    echo "Usage: score_business.sh RUN_DIRECTORY REFERENCE_ZIP RELEVANT_GRADE CRITICAL_GRADE" >&2
    exit 2
fi
judge=$(cd -- "$(dirname -- "$0")" && pwd -P)
runs=$(cd -- "$1" && pwd -P)
archive=$(cd -- "$(dirname -- "$2")" && pwd -P)/$(basename -- "$2")
if [[ "$archive" == "$runs/"* || "$runs$judge$archive" == *,* || "$runs" == / ]]; then
    echo "Use separate grading and trial directories" >&2
    exit 2
fi
for trial in 1 2 3; do
    [[ -s "$runs/trial-$trial/journey.json" ]] || exit 2
done
exec docker run --rm --pull=never --network none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --pids-limit=32 --memory=256m --cpus=1 \
    --mount "type=bind,source=$judge/score_business.py,target=/judge/score_business.py,readonly" \
    --mount "type=bind,source=$judge/business_references.py,target=/judge/business_references.py,readonly" \
    --mount "type=bind,source=$judge/business_metrics.py,target=/judge/business_metrics.py,readonly" \
    --mount "type=bind,source=$runs,target=/runs,readonly" \
    --mount "type=bind,source=$archive,target=/reference.zip,readonly" \
    python@sha256:b47659d21a60135f52f162f9a9234784dcef99bdbaf6cd57c8486bfd0eddb29d \
    python -I -S -B -c 'import runpy,sys;sys.path.insert(0,"/judge");runpy.run_module("score_business",run_name="__main__")' "$3" "$4"
