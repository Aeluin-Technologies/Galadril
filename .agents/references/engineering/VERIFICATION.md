# Verification protocol

For source acquisition, record reader, operation, provider or simulator, runtime, limitations and BuildBuddy invocation per claim. Distinguish [route tests](../../../services/intake/acquisition/camel/README.md), [worker image scenarios](../../../services/intake/runtime/acquisition/README.md) and real Gateway-to-Vision evidence. A snapshot cannot establish streaming, acknowledgment or provider authentication support.

Use the actual pinned toolchain and `build/quality/README.md`; no generic npm/cargo/pytest replacement for Bazel. Inspect existing commands before running.

For [Intake](../../../services/intake/AGENTS.md), verify BuildBuddy remote execution for Bazel actions. Record the invocation and distinguish remote cache hits from executed tests. Check Kotlin source mapping for inline functions, bridges and coroutine state machines before attributing coverage. Surface missing mappings and unsupported metrics.

Separate [coverage and PIT evidence](../../../build/quality/kotlin/metrics/README.md), Rust binding tests, [runtime probes](../../../services/intake/runtime/smoke.sh) and [real-service workloads](../../../tests/e2e/README.md). For each image record the revision, workload, observed outputs and failures. Require independent admission, schema and Vision fixtures for shared preparation. Report missing fault, revocation or cross-tenant cases explicitly.

Use focused BuildBuddy targets for both profiles. Long Intake E2E requires explicit authorization.

- Check startup with `//services/intake/runtime:jvm_test` and `//services/intake/runtime:native_test`.
- Check image contents with `//services/intake/runtime/acquisition:jvm_catalog_test` and `//services/intake/runtime/acquisition:native_catalog_test`. Keep reader qualification separate.
- Collect [admission and outage evidence](../../../services/intake/runtime/observability/README.md) with `//services/intake/runtime/observability:report_test`, `//services/intake/runtime/observability:jvm_test` and `//services/intake/runtime/observability:native_test`. Check that cumulative re-exports do not count as extra work. Report simulated authorities.

1. Record scope, revision, relevant existing failures and target list. Characterize before refactor; write a failing behavior or gate test, verify failure is the expected assertion/rule, not setup failure.
2. Run smallest affected Bazel tests, then dependent integration tests, then `bazel test //...` and applicable gates. Keep source, lockfiles, generated metadata and coverage aligned. Do not edit gates to make work pass. Preserve exit code when piping output.
3. Baseline commands from the gate guide: `bazel run //build/quality:check -- architecture`; `bazel run //build/quality:python_check -- python`; Rust `bazel build --config=engineering-rust <affected-targets>`; `bazel build //build/quality:rust_docs`; `bazel test //front/dashboard:ui_policy_test`. Replace placeholder with discovered target; verify current CI configuration. Distinguish CI annotation mode from local strict mode for BasedPyright and CRAP.
4. Coverage: `bash build/quality/collect-coverage.sh /tmp/galadril-coverage --config=ci --config=ci-test` then `bazel run //build/quality:check -- crap --artifact /tmp/galadril-coverage --output /tmp/galadril-coverage/crap.json`. Only use when appropriate; verify receipt, invocation ID and digest. CI uses `--warn-high-crap --warn-missing-coverage` to annotate scores above 30 and missing function measurements. Invalid coverage evidence and failed collection still fail. Review the actual configuration.
5. For frontend inspect in real browser; fixtures are not real-service evidence. Capture state, viewport, accessibility and interaction checks; compare before/after under same conditions. For a new checker add a deliberately invalid fixture with exact expected rule. For doc-only work validate references and consistency.
6. Report `PASS`, `FAIL`, `BLOCKED`, `NOT RUN`, each with command, exit result, scope, evidence and reason. Never convert an unavailable environment into pass or hide pre-existing failures. For external tools verify version, permissions, availability and actual output.
