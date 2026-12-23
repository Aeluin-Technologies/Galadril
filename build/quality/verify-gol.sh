#!/usr/bin/env bash
# Run from the repository root before resolving external SDKs.
set -euo pipefail

revision=$(sed -nE 's/^_GOL_REV = "([0-9a-f]{40})"$/\1/p' build/modules/core.MODULE.bazel)
[[ "$revision" =~ ^[0-9a-f]{40}$ ]] || { echo 'Expected one immutable GOL revision' >&2; exit 1; }
repo=https://github.com/Aeluin-Technologies/GOL.git
require_pin() {
    local file=$1 pattern=$2
    if ! grep -Fxq "$pattern" "$file"; then
        echo "GOL revision mismatch in $file" >&2
        exit 1
    fi
}
require_pin Cargo.toml "galadril-ontology = { git = \"$repo\", rev = \"$revision\", default-features = false }"
require_pin platform/ontology/pyproject.toml "gol-projections = { git = \"$repo\", rev = \"$revision\", subdirectory = \"python\" }"
require_pin Cargo.lock "source = \"git+$repo?rev=$revision#$revision\""
require_pin uv.lock "source = { git = \"$repo?subdirectory=python&rev=$revision#$revision\" }"
if [[ -e platform/ontology/rust || -e services/intake/interop/gol_probe.rs ]]; then
    echo 'The GOL engine and process probe must come from the pinned upstream' >&2
    exit 1
fi
