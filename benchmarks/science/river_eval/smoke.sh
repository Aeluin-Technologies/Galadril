#!/usr/bin/env bash
# Local macOS smoke qualification. Keep product.zip and the reviewed upstream
# checkout together under the private root.
set -euo pipefail
umask 077
private=$(cd -- "${1:?expected a private checkout with product.zip}" && pwd -P)
output=${2:?expected a fresh output directory}
mkdir -m 700 -- "$output"
output=$(cd -- "$output" && pwd -P)
export PYTHONPATH="$PWD/benchmarks" OPENBLAS_NUM_THREADS=1
python=$(uv run --offline --no-sync python -c 'import sys; print(sys.executable)')
ref="$output/model"
mkdir -p "$ref"/{tools,config/{method,data_preprocess}}
cp "$private"/tools/{baseline_methods,tools}.py "$ref/tools/"
cp "$private/config/benchmark.yaml" "$ref/config/"
cp "$private/config/method/var.yaml" "$ref/config/method/"
cp "$private/config/data_preprocess/default_preprocessing.yaml" "$ref/config/data_preprocess/"
mkdir -p "$output/frozen" "$output/src/science/river_eval"
cp benchmarks/science/{__init__,files}.py "$output/src/science/"
cp benchmarks/science/river_eval/{__init__,reference,inputs,cli}.py "$output/src/science/river_eval/"
runtime=$("$python" -c 'import sys; print(sys.base_prefix)')
executable=$("$python" -c 'import sys,os; print(os.path.realpath(sys.executable))')
packages=$("$python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
worker() (
    scratch=$(mktemp -d)
    trap 'rmdir "$scratch"' EXIT
    sandbox=(/usr/bin/sandbox-exec -D "PRIVATE=$private" -D "OUTPUT=$output" -D "RUNTIME=$runtime" -D "VENV=$PWD/.venv"
        -D "SOURCE=$output/src" -D "REFERENCE=$ref" -D "SCRATCH=$(cd "$scratch" && pwd -P)"
        -f "$PWD/benchmarks/science/river_eval/worker.sb")
    # Anchor descriptor-relative reads in the read-only reference mount.
    cd "$ref"
    env -i PATH=/usr/bin:/bin "PYTHONPATH=$output/src:$packages" "TMPDIR=$scratch" "HOME=$scratch" \
        OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "${sandbox[@]}" "$executable" -B -P -S "$@"
)
duplicate=${3:-"$output/duplicate.zip"}
if [[ $# == 2 ]]; then
    cp "$private/product.zip" "$duplicate"
fi
[[ "$private/product.zip" -ef "$duplicate" ]] && exit 2
cmp "$private/product.zip" "$duplicate"
printf 'sentinel\n' > "$output/frozen/probe"
worker -c '
import sys
for file in sys.argv[1:]:
    for mode in ("rb","r+b"):
        try:
            open(file,mode).close()
        except PermissionError:
            continue
        raise SystemExit("Unexpected private file access")
' "$private/product.zip" "$duplicate" "$output/frozen/probe" "$private/tools/scoring_tools.py"
for i in 0 1 2 3 4; do
    "$python" -m science.river_eval.cohort project "$private" "$i" > "$output/frozen/window-$i.json"
    if "$python" -c '
import json,sys
rows=json.load(sys.stdin)["values"]
sys.exit(0 if any(all(v is None for v in column) for column in zip(*rows,strict=True)) else 1)
' < "$output/frozen/window-$i.json"; then
        echo "Window $i unavailable, entire station missing"
        continue
    fi
    for mode in preprocess var; do
        worker -m science.river_eval.cli "$mode" "$ref" \
            < "$output/frozen/window-$i.json" > "$output/frozen/$mode-$i.json"
    done
done
(cd -- "$output/frozen" && shasum -a 256 ./*.json > SHA256SUMS && chmod 400 ./*.json SHA256SUMS)
cp "$private/tools/scoring_tools.py" "$ref/tools/"
for i in 0 1 2 3 4; do
    if [[ -f "$output/frozen/var-$i.json" ]]; then
        (cd -- "$output/frozen" && shasum -a 256 -c SHA256SUMS >/dev/null)
        "$python" -m science.river_eval.cohort grade "$private" "$i" < "$output/frozen/var-$i.json"
    fi
done
