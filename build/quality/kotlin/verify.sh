#!/usr/bin/env bash
# Run in a BuildBuddy runner. A missing target or a broken toolchain is not a negative control.
set -euo pipefail

expect_kotlin_diagnostic() {
    local target=$1 diagnostic=$2 log
    shift 2
    if log=$(bazel build "//build/quality/kotlin/fixtures:$target" "$@" 2>&1); then
        echo "Expected Kotlin compiler failure for $target" >&2
        exit 1
    fi
    if ! grep -Fq -- "$diagnostic" <<< "$log"; then
        printf 'Missing %s for %s\n%s\n' "$diagnostic" "$target" "$log" >&2
        exit 1
    fi
    echo "Verified $target compiler rejection"
}

bazel build //services/intake-kotlin:composition "$@"
expect_kotlin_diagnostic explicit_api "return type must be specified in explicit API mode" "$@"
expect_kotlin_diagnostic warnings "negative warning fixture" "$@"
expect_kotlin_diagnostic infrastructure "unresolved reference 'apache'" "$@"

# Compare Git's source inventory to the attributes the compiler and linter
# consume. An unrelated dependency or a runtime resource is not a source.
directory=$(mktemp -d)
trap 'rm -f "$directory"/{actual,lint,compiled,non_strict,tests}; rmdir "$directory"' EXIT
export LC_ALL=C
suite='tests(//build/quality/kotlin/... union //services/intake-kotlin/... union //tests/e2e:all)'
bazel query --lockfile_mode=error "$suite except attr(tags, 'manual', $suite)" > "$directory/tests"
while read -r target; do
    if ! grep -Fxq -- "$target" "$directory/tests"; then
        echo "Missing mandatory test $target" >&2
        exit 1
    fi
done <<'REQUIRED'
//build/quality/kotlin/docs:dokka_controls_test
//build/quality/kotlin/docs:dokka_test
//build/quality/kotlin/duplication:controls_test
//build/quality/kotlin/duplication:dryer_test
//build/quality/kotlin/lint:controls_test
//build/quality/kotlin/lint:policy_test
//build/quality/kotlin/metrics:controls_test
//build/quality/kotlin/metrics:coverage_test
//build/quality/kotlin/metrics:mutation_test
//services/intake-kotlin:foundation_test
//services/intake-kotlin/acquisition/api:api_test
//services/intake-kotlin/acquisition/broker:broker_test
//services/intake-kotlin/acquisition/broker:mail_test
//services/intake-kotlin/acquisition/broker:mqtt_test
//services/intake-kotlin/acquisition/broker:redpanda_test
//services/intake-kotlin/acquisition/camel:routes_test
//services/intake-kotlin/acquisition/client:client_test
//services/intake-kotlin/acquisition/document:document_test
//services/intake-kotlin/acquisition/earth:earth_test
//services/intake-kotlin/acquisition/edge:edge_test
//services/intake-kotlin/acquisition/finance:accounts_test
//services/intake-kotlin/acquisition/finance:finance_test
//services/intake-kotlin/acquisition/industrial:industrial_test
//services/intake-kotlin/acquisition/industrial:passive_test
//services/intake-kotlin/acquisition/industrial:snapshot_test
//services/intake-kotlin/acquisition/profile:profile_test
//services/intake-kotlin/acquisition/storage:access_test
//services/intake-kotlin/acquisition/storage:servers_test
//services/intake-kotlin/acquisition/storage:storage_test
//services/intake-kotlin/acquisition/transport:transit_test
//services/intake-kotlin/acquisition/transport:transport_test
//services/intake-kotlin/acquisition/web:transport_test
//services/intake-kotlin/acquisition/web:web_test
//services/intake-kotlin/acquisition/worker:profiles_test
//services/intake-kotlin/acquisition/worker:worker_test
//services/intake-kotlin/bindings:bindings_test
//services/intake-kotlin/bindings/java:channel_test
//services/intake-kotlin/bindings/java:measured_channel_test
//services/intake-kotlin/interop:gol_interop_test
//services/intake-kotlin/runtime:jvm_test
//services/intake-kotlin/runtime:linux_image_test
//services/intake-kotlin/runtime:linux_jvm_image_test
//services/intake-kotlin/runtime:native_test
//services/intake-kotlin/runtime/acquisition:jvm_test
//services/intake-kotlin/runtime/acquisition:native_test
//services/intake-kotlin/runtime/acquisition:simulator_test
//services/intake-kotlin/runtime/observability:jvm_test
//services/intake-kotlin/runtime/observability:native_test
//services/intake-kotlin/telemetry:camel_trace_test
//services/intake-kotlin/telemetry:connector_meters_test
//services/intake-kotlin/telemetry:intake_meters_test
//tests/e2e:intake_vision_jvm_test
//tests/e2e:intake_vision_native_test
//tests/e2e:intake_vision_rust_test
//tests/e2e:intake_sources_jvm_test
//tests/e2e:intake_sources_native_test
//tests/e2e:intake_sources_rust_test
//tests/e2e:pipeline_lifecycle_jvm_test
//tests/e2e:pipeline_lifecycle_native_test
//tests/e2e:pipeline_lifecycle_test
REQUIRED

git ls-files --cached --others --exclude-standard -- '*.kt' |
    grep -vE '^build/quality/kotlin/(docs/fixtures/(Documented|Missing)|fixtures/(Implicit|Infrastructure|Warning))\.kt$' |
    sort -u > "$directory/actual"
libraries='kind("kt_jvm_library rule", //services/intake-kotlin/...)'
bazel query --lockfile_mode=error "$libraries except attr(kotlinc_opts, 'build/kotlin:strict', $libraries)" > "$directory/non_strict"
if [[ -s "$directory/non_strict" ]]; then
    echo "Missing strict compiler options" >&2
    cat "$directory/non_strict" >&2
    exit 1
fi
kotlin_sources() {
    local direct="labels($1, $2)"
    bazel query --lockfile_mode=error "filter('[.]kt$', $direct union labels(srcs, kind('filegroup rule', $direct)))" |
        sed -nE 's#^//([^:]+):(.+[.]kt)$#\1/\2#p' |
        sort -u
}
kotlin_sources srcs "$libraries" > "$directory/compiled"
kotlin_sources data //build/quality/kotlin/lint:policy_test > "$directory/lint"
diff -u "$directory/actual" "$directory/compiled"
diff -u "$directory/actual" "$directory/lint"
