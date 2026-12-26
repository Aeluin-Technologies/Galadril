#!/bin/sh
set -eu
umask 077
here=$(CDPATH='' cd "$(dirname "$0")" && pwd -P)
repo=$(CDPATH='' cd "$here/../../.." && pwd -P)
: "${ESKG_EVAL_DIR:?Set ESKG_EVAL_DIR to a private directory outside the repository}"
cd "$ESKG_EVAL_DIR"
case "$PWD/" in "$repo/"*) exit 2;; esac
export TMPDIR="$PWD" UV_CACHE_DIR="$PWD/cache" MPLCONFIGDIR="$PWD/mpl" XDG_CACHE_HOME="$PWD/cache"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
python_bin=${PYTHON:-"$repo/.venv/bin/python"}
run_python() {
    uv run --offline --no-project --python "$python_bin" python -B "$@"
}
case "$1" in
build)
    git -C "$repo" rev-parse HEAD HEAD:platform/eskg/associative HEAD:platform/eskg/core
    git -C "$repo" diff --quiet HEAD -- platform/eskg/core platform/eskg/associative
    rustc -V
    rustc --edition 2024 -O --crate-type rlib --crate-name eskg_core "$repo/platform/eskg/core/src/lib.rs" -o libeskg_core.rlib
    rustc --edition 2024 -O --crate-type rlib --crate-name eskg_associative "$repo/platform/eskg/associative/src/lib.rs" --extern eskg_core=libeskg_core.rlib -o libeskg_associative.rlib
    for target in probe worker; do
        rustc --edition 2024 -O -L . --extern eskg_core=libeskg_core.rlib --extern eskg_associative=libeskg_associative.rlib "$here/$target.rs" -o "$target"
    done
    ;;
pilot|full) run_python "$here/measure.py" "$1";;
audit|sensitivity) run_python "$here/$1.py";;
hotpot|retail)
    export PYTHONPATH="$repo/tests/e2e:$repo/machine-learning/scribe/python:$repo/third_party/hipporag:$repo/third_party/hipporag/upstream:$repo/platform/plugin_sdk/src"
    if [ "$1" = hotpot ]; then
        run_python "$here/evaluate.py" "$repo"
    else
        run_python "$here/retail.py"
    fi
    ;;
*) exit 2;;
esac
