#!/usr/bin/env bash
# Each negative control must fail with its own diagnostic.
set -euo pipefail

expect_failure() {
    local diagnostic=$1
    shift
    local output
    if output=$("$@" 2>&1); then
        printf 'Expected failure from %s\n' "$*" >&2
        return 1
    fi
    while IFS= read -r expected; do
        if ! grep -Fq -- "$expected" <<< "$output"; then
            printf 'Missing expected diagnostic %s\n%s\n' "$expected" "$output" >&2
            return 1
        fi
    done <<< "$diagnostic"
}

expect_failure 'Diff in ' bazel build //build/quality/fixtures:format_violation --config=engineering-rust --output_groups=rustfmt_checks "$@"
expect_failure $'clippy::unwrap-used\nclippy::missing-errors-doc\nclippy::missing-panics-doc\nclippy::missing-safety-doc\nclippy::allow-attributes\nclippy::indexing-slicing\nclippy::cast-possible-truncation\nclippy::disallowed-methods\nclippy::disallowed-types\nclippy::mem-forget\nthis lint expectation is unfulfilled' bazel build //build/quality/fixtures:lint_violation --config=engineering-rust --output_groups=clippy_checks "$@"
expect_failure 'mismatched types' bazel build //build/quality/fixtures:type_violation "$@"
expect_failure 'unresolved link' bazel build //build/quality/fixtures:documentation_violation "$@"
