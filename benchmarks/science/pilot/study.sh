#!/usr/bin/env bash
# Reproducible, local macOS supplemental pilot. Restrict methods to one role.
set -euo pipefail
umask 077
cache=$(cd -- "${1:?expected cache}" && pwd -P)
cohort=$(cd -- "${2:?expected river evaluation folder}" && pwd -P)
mkdir -m 700 -- "${3:?expected new study folder}"
work=$(cd -- "$3" && pwd -P)
for path in "$cache" "$cohort" "$work"; do
    [[ "$path" == /private/tmp/* ]] || exit 2
done
export PYTHONPATH="$PWD/benchmarks:$PWD/platform/amarth/src" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python=$(uv run --offline --no-sync python -c 'import sys; print(sys.executable)')
mkdir -p "$work/src/science/pilot"
cp benchmarks/science/{contracts.py,__init__.py} "$work/src/science/"
cp benchmarks/science/pilot/{worker.py,__init__.py} "$work/src/science/pilot/"
mkdir "$work/src/science/engine"
cp benchmarks/science/engine/{__init__,baselines,discovery,runner,window}.py "$work/src/science/engine/"
for role in discovery autonomous expert forecast river; do
    "$python" -m science.pilot.coordinator prepare "$role" "$cache" "$cohort" > "$work/$role.in"
    scratch=$(mktemp -d "$work/scratch.XXXXXXXX")
    sandbox=(/usr/bin/sandbox-exec -D "PROJECT=$PWD" -D "VENV=$PWD/.venv"
        -D "AMARTH=$PWD/platform/amarth/src" -D "SOURCE=$work/src" -D "SCRATCH=$(cd "$scratch" && pwd -P)"
        -f "$PWD/benchmarks/science/pilot/method.sb")
    method=(env -i "PATH=/usr/bin:/bin" "PYTHONPATH=$work/src:$PWD/platform/amarth/src" "TMPDIR=$scratch"
        "HOME=$scratch" "MPLCONFIGDIR=$scratch" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
        "${sandbox[@]}" /usr/bin/env "DYLD_LIBRARY_PATH=$PWD/.venv/lib/python3.13/site-packages/torch/lib" "$python" -B -P)
    "${method[@]}" -c '
import sys
for p in sys.argv[1:]:
    try: open(p,"rb").close()
    except PermissionError: continue
    sys.exit("Unexpected private access")
' "$cache"/* "$cohort/frozen/window-1.json" "$work/$role.in" "$PWD/benchmarks/science/causrca_eval/baseline.jsonl"
    (cd "$scratch" && "${method[@]}" -m science.pilot.worker) < "$work/$role.in" > "$work/$role.out"
    chmod 400 "$work/$role.in" "$work/$role.out"
done
(cd "$work" && shasum -a 256 ./*.in ./*.out > SHA256SUMS && chmod 400 SHA256SUMS)
for role in discovery autonomous expert forecast river; do
    (cd "$work" && shasum -a 256 -c SHA256SUMS >/dev/null)
    "$python" -m science.pilot.coordinator grade "$role" "$cache" "$cohort" < "$work/$role.out" > "$work/$role.json"
done
