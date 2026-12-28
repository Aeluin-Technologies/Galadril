#!/bin/bash
# Keep reference dependencies out of the application interpreter.
set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT

python3 -I -m zipfile -e "$1" "$stage"
install -m 755 "$stage/uv-0.13.6.data/scripts/uv" "$stage/uv-bin"
"$stage/uv-bin" --version
"$stage/uv-bin" --no-config --no-cache --no-python-downloads pip install \
    --python /usr/local/bin/python3 --target "$stage/site" \
    --no-build --require-hashes --strict --index-url https://pypi.org/simple \
    -r "$2"
tar -C "$stage/site" --sort=name --mtime=@0 --owner=0 --group=0 -cf - . | gzip -1n > "$3"
