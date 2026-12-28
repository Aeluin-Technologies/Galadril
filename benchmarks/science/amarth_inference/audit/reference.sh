#!/bin/bash
# No network, user site, project imports or shared provider state.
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
"$3" > "$TEST_TMPDIR/decisions"
audit=benchmarks/science/amarth_inference/audit
case "$1" in
    y0_official)
        # Keep the original strict non-zero exit on any provider exception.
        exec "$python" -B -P -s -u "$audit/panel.py" < "$TEST_TMPDIR/decisions" ;;
    *) exit 2 ;;
esac
