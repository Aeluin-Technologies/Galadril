#!/usr/bin/env bash
# Check the production predicates and require rejection of an exclusive cut.
set -euo pipefail
cd "$(dirname "$0")/.."
verifier="${VERUS_BIN:-verus}"
version="$("$verifier" --version)"
printf '%s\n' "$version"
[[ "$version" == *'0.2026.10.04.426d8b0'* ]]
sha256sum proofs/revision.rs src/domain/invariants.rs
"$verifier" proofs/revision.rs --no-cheating

scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
mkdir -p "$scratch/proofs" "$scratch/src/domain"
cp src/domain/invariants.rs "$scratch/src/domain/"
if [[ "$(grep -Fc 'if recorded_by(commits[mid], cut) {' proofs/revision.rs)" != 1 ]]; then
    echo 'Expected exactly one partition step using the closed recording cut.' >&2
    exit 1
fi
sed 's/if recorded_by(commits\[mid\], cut) {/if recorded_by(commits[mid], cut) \&\& commits[mid] != cut {/' \
    proofs/revision.rs > "$scratch/proofs/revision.rs"
if "$verifier" "$scratch/proofs/revision.rs" --no-cheating > "$scratch/negative.log" 2>&1; then
    echo 'The exclusive-cut mutation escaped verification.' >&2
    exit 1
fi
cat "$scratch/negative.log"
grep -Eq 'error: (invariant not satisfied|assertion failed|postcondition not satisfied)' "$scratch/negative.log"
echo 'Verified the closed cut and rejected the exclusive-cut mutation.'
