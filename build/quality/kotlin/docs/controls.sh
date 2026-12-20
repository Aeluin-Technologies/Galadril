#!/usr/bin/env bash
set -euo pipefail

gate="$1"
shift
fixtures="build/quality/kotlin/docs/fixtures"
log="$TEST_TMPDIR/diagnostics"
if TEST_UNDECLARED_OUTPUTS_DIR="$TEST_TMPDIR/negative" "$gate" "$@" "$fixtures/Missing.kt" > "$log" 2>&1; then
    echo "Dokka accepted an undocumented public function" >&2
    exit 1
fi
grep -E 'Undocumented: .*undocumentedPublicContract' "$log" || {
    cat "$log" >&2
    exit 1
}

"$gate" "$@" "$fixtures/Documented.kt"
grep -rlF --include='*.html' 'immutable fixture marker' "$TEST_UNDECLARED_OUTPUTS_DIR/dokka"
