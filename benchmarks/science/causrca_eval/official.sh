#!/usr/bin/env bash
# Run only the reviewed definitions of the pinned upstream implementations.
set -euo pipefail
umask 077
revision=d932ab7ad91abe889b67e4d87186d0fccec7fbc1
raw="https://raw.githubusercontent.com/causalgraph/causRCA/$revision"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
fetch() {
    curl -fsS --max-time 60 --max-filesize 1000000 --proto '=https' "$1" -o "$work/$2"
    if command -v sha256sum >/dev/null; then
        (cd "$work" && printf '%s  %s\n' "$3" "$2" | sha256sum -c - >&2)
        return
    fi
    (cd "$work" && printf '%s  %s\n' "$3" "$2" | shasum -a 256 -c - >&2)
}
fetch "$raw/src/causrca/rca_models/common.py" common.py 4df22cdc7f320b31814cc2165fbced6c9852bbd9a24059efdc870f2d266f2867
fetch "$raw/src/causrca/rca_models/unsupervised_rca_models.py" models.py 283ecc58ce07cd5954c4830484053119098ed9c1e1944c7bcf744a3753afb759
fetch "$raw/src/causrca/utils/utils.py" utils.py 8f1dda79cdac9701ca0b204caab2925a08a681e16d49e7942027d91a10534c0e
fetch "$raw/eval/rca/helpers_rca_eval.py" helpers.py eb1c46b9e7e5d6fb81791771c48e186df8b04a87c03092c8df98ba1479bde0e6
fetch "$raw/eval/rca/results/unsupervised_results.csv" published.csv 7ed6246e9e1a71729f505acb7515a429e80991fd86720967f09074e81df6984e
fetch "https://files.pythonhosted.org/packages/a6/e4/27877a17fb07a509f76a945c90d6f612a51a9e74328ae1691d46277365f2/gcastle-1.0.4-py3-none-any.whl" castle.whl 84cedabf7fb1038add53527036a73badb5f458be76c825a6229fd9a70d963b48
{
    echo 'from pathlib import Path'
    echo 'from abc import ABC, abstractmethod'
    echo 'import networkx as nx, sys'
    echo 'rcacom = utils = sys.modules[__name__]'
    echo 'import pandas as pd'
    sed -n '10,$p' "$work/common.py"
    echo
    sed -n '41,67p' "$work/utils.py"
    sed -n '22,223p' "$work/models.py"
    cat benchmarks/science/causrca_eval/worker.py
    bind=False
    if [[ ${1:-} == --stage ]]; then
        bind=True
        echo 'import os'
        echo 'os.chdir(sys.argv[1])'
    fi
    echo 'predict_cases(TimeRecency_BaselineUnsupervisedRCA, lambda edges: CausalPrioTimeRecencyRCA(nx.DiGraph(edges)), bind='"$bind"')'
} > "$work/worker.py"
{
    echo 'from pathlib import Path'
    echo 'import sys'
    unzip -p "$work/castle.whl" castle/metrics/evaluation.py
    echo
    sed -n '214,$p' "$work/helpers.py"
    echo
    if [[ ${1:-} == --stage ]]; then
        echo 'from science.causrca_eval.runner import grade_linux'
        echo 'grade_linux(get_in_k_counters, calculate_mapk, lambda a,b: MetricsDAG(np.array(a),np.array(b)).metrics)'
    else
        echo 'sys.path.insert(0, str(Path.cwd() / "benchmarks"))'
        echo 'from science.causrca_eval.runner import run'
        echo 'run(get_in_k_counters, calculate_mapk, lambda a,b: MetricsDAG(np.array(a),np.array(b)).metrics, Path(__file__).parent)'
    fi
} > "$work/official.py"
if [[ ${1:-} == --stage ]]; then
    cp "$work"/{official.py,worker.py,published.csv} "$2/"
    exit 0
fi
uv run --no-cache --no-sync python -I "$work/official.py" "$@"
