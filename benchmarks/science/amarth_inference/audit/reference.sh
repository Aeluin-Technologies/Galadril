#!/bin/bash
# No network, user site, application dependencies or shared provider state.
set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONHASHSEED=0
export HOME="$TEST_TMPDIR/home"
mkdir "$HOME"
python3 -I -m venv --without-pip "$TEST_TMPDIR/env"
python="$TEST_TMPDIR/env/bin/python"
site=$("$python" -I -B -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
tar xzf "$2" -C "$site"
"$python" --version
audit=benchmarks/science/amarth_inference/audit
echo "380698607fe1d6a24110ec37ad33ebefa02ade9dd662d76172ea818f6a2109dd  $audit/references.json" | sha256sum -c -
unset PYTHONPATH PYTHONHOME
export PYTHONPATH="$PWD/benchmarks"
case "$1" in
    ananke_orders|y0_orders)
        exec "$python" -B -P -s -u -m science.amarth_inference.audit.orders "$1" "$3" ;;
    y0_vertices)
        # A separate, disposable source experiment. The official target
        # always checks the wheel's original graph module independently.
        echo "99d3d6f339765ca545b942fa62e144a184df32328428a3a80f2fa57166bcbf31  $site/y0/graph.py" | sha256sum -c -
        sed -i '506s/nodes=vertices/nodes=self.nodes()/' "$site/y0/graph.py"
        echo "67275ff6139c5f67d305e4adbdaed67846a44e27aa2102868df5d3484923f0a7  $site/y0/graph.py" | sha256sum -c - ;;
    ananke|y0_loss|y0_official) ;;
    *) exit 2 ;;
esac
"$3" > "$TEST_TMPDIR/decisions"
exec "$python" -B -P -s -u -m science.amarth_inference.audit.differential "$1" < "$TEST_TMPDIR/decisions"
