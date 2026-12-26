#!/usr/bin/env bash
set -euo pipefail
umask 077
ulimit -c 0
export LC_ALL=C
here=$(CDPATH='' cd "$(dirname "$0")" && pwd -P)
repo=$(CDPATH='' cd "$here/../../../.." && pwd -P)
cd "$here"
if command -v sha256sum >/dev/null; then
    sha256sum -c replay.sha256 >/dev/null
else
    shasum -a 256 -c replay.sha256 >/dev/null
fi
run_python() {
    uv run --offline --no-project --python "${PYTHON:-$repo/.venv/bin/python}" python -B "$@"
}
case "${1:-}" in
    test) run_python test_preflight.py ;;
    stream)
        url=https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_m_cleaned.json
        if report=$(
            curl -q --silent --fail --location --proto '=https' --proto-redir '=https' \
                --max-filesize 2737100077 --max-time 1800 --connect-timeout 60 \
                -H 'Accept-Encoding: identity' "$url" 2>/dev/null |
                run_python -I preflight.py 2>/dev/null
        ); then
            printf '%s\n' "$report"
        else
            printf '%s\n' 'M preflight failed' >&2
            exit 1
        fi
        ;;
    *) exit 2 ;;
esac
