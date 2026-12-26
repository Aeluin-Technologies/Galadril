#!/usr/bin/env bash
# Private macOS replay. The source archive stays in place under a trusted owner.
set -euo pipefail
umask 077
private=$(cd "${1:?private reference}" && pwd -P)
mkdir -m 700 -- "${2:?fresh output}"
out=$(cd "$2" && pwd -P)
worker=${3:?native lag screen}
python=${4:?locked Python interpreter}
export PYTHONPATH="$PWD/benchmarks" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
run_host() { "$python" -B -m science.amarth_eval.river_host "$1" "$private" "$out/frozen"; }
mkdir -p "$out"/{frozen,src/science/river_eval,methods/{tools,config/{method,data_preprocess}}}
cp benchmarks/science/{__init__,files}.py "$out/src/science/"
cp benchmarks/science/river_eval/{__init__,reference,inputs,cli}.py "$out/src/science/river_eval/"
ref="$out/methods"
cp "$worker" "$ref/lag_screen"
cp "$private/tools/"{baseline_methods,tools}.py "$ref/tools/"
cp "$private/config/benchmark.yaml" "$ref/config/"
cp "$private/config/data_preprocess/default_preprocessing.yaml" "$ref/config/data_preprocess/"
cp "$private/config/method/var.yaml" "$ref/config/method/"
runtime=$("$python" -c 'import sys; print(sys.base_prefix)')
venv=$("$python" -c 'import sys; print(sys.prefix)')
packages=$("$python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
executable=$("$python" -c 'import sys,os; print(os.path.realpath(sys.executable))')
sandbox_worker() (
    scratch=$(mktemp -d)
    trap 'rmdir "$scratch"' EXIT
    sandbox=(/usr/bin/sandbox-exec -D "PRIVATE=$private" -D "OUTPUT=$out" -D "RUNTIME=$runtime" -D "VENV=$venv"
        -D "SOURCE=$out/src" -D "REFERENCE=$ref" -D "SCRATCH=$(cd "$scratch" && pwd -P)"
        -f "$PWD/benchmarks/science/river_eval/worker.sb")
    cd "$ref"
    env -i PATH=/usr/bin:/bin "PYTHONPATH=$out/src:$packages" "TMPDIR=$scratch" "HOME=$scratch" \
        OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "${sandbox[@]}" "$@"
)
run_host prepare
sandbox_worker "$executable" -B -P -S -c '
import sys
for path in sys.argv[1:]:
    for mode in ("rb","r+b"):
        try:
            open(path,mode).close()
        except PermissionError:
            continue
        raise SystemExit("Unexpected private file access")
' "$private/product.zip" "$private/tools/scoring_tools.py" "$out/frozen/window-1.json" "$PWD/benchmarks/science/amarth_eval/river_host.py"
for i in 1 2 3 4; do
    for mode in preprocess var; do
        sandbox_worker "$executable" -B -P -S -m science.river_eval.cli "$mode" "$ref" \
          < "$out/frozen/window-$i.json" > "$out/frozen/$mode-$i.json"
    done
    run_host "$i" > "$out/frozen/series-$i"
    sandbox_worker "$ref/lag_screen" < "$out/frozen/series-$i" > "$out/frozen/prediction-$i"
    sandbox_worker "$ref/lag_screen" < "$out/frozen/series-$i" | cmp - "$out/frozen/prediction-$i"
done
(cd "$out/frozen" && shasum -a 256 ./* > SHA256SUMS && chmod 400 ./* && shasum -a 256 -c SHA256SUMS >/dev/null)
run_host grade
