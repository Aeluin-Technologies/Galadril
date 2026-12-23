#!/usr/bin/env bash
# Local macOS trial with the same method sandbox as the blind pilot.
set -euo pipefail
umask 077
cache=$(cd -- "${1:?expected cache}" && pwd -P)
model=$(cd -- "${2:?expected reference model}" && pwd -P)
mkdir -m 700 -- "${3:?expected fresh study directory}"
work=$(cd -- "$3" && pwd -P)
for path in "$cache" "$model" "$work"; do
    [[ "$path" == /private/tmp/* ]] || exit 2
done
export PYTHONPATH="$PWD/benchmarks" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python=$(uv run --offline --no-sync --no-cache python -c 'import sys; print(sys.executable)')
mkdir -p "$work/src/science/geography" "$work/scratch"
cp benchmarks/science/geography/{method,__init__}.py "$work/src/science/geography/"
"$python" -m science.geography.coordinator prepare "$cache" "$model" > "$work/coordinates"
method=(env -i "PATH=/usr/bin:/bin" "PYTHONPATH=$work/src" "TMPDIR=$work/scratch"
        "HOME=$work/scratch" /usr/bin/sandbox-exec -D "PROJECT=$PWD" -D "VENV=$PWD/.venv"
        -D "AMARTH=$work/src" -D "SOURCE=$work/src" -D "SCRATCH=$work/scratch"
        -f "$PWD/benchmarks/science/pilot/method.sb" "$python" -B -P)
"${method[@]}" -c '
import sys
for p in sys.argv[1:]:
    try: open(p,"rb").close()
    except PermissionError: continue
    sys.exit("Unexpected private access")
' "$cache"/* "$model/tools/scoring_tools.py" "$work/coordinates" "$PWD/benchmarks/science/rivers/lock.json"
(cd "$work/scratch" && "${method[@]}" -m science.geography.method) < "$work/coordinates" > "$work/predictions"
(cd "$work" && chmod 400 coordinates predictions && shasum -a 256 coordinates predictions > SHA256SUMS && chmod 400 SHA256SUMS && shasum -a 256 -c SHA256SUMS)
"$python" -m science.geography.coordinator grade "$cache" "$model" < "$work/predictions" > "$work/metrics.json"
