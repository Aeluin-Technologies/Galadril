# Rust static analysis

Galadril pins Rust 1.98.1 in `build/modules/rust.MODULE.bazel`. Use the
[Clippy 1.98 catalogue](https://clippy.rust-lang.org/rust-1.98.0/index.html)
for selection and the pinned BuildBuddy toolchain for acceptance.

## One policy

`Cargo.toml` owns the levels. Each package inherits `workspace.lints`,
including the GOLC wire crate. The Clippy default group is denied at priority
-1. Individual restrictions cover fallibility, pointer provenance, numeric
conversions, blocking across await points, stack use, cloning and API docs.
Do not enable the entire restriction or pedantic group. The compiler checks
the Verus ghost configuration separately from the executable code.

Bazel does not invoke Cargo to compile these targets. Generate the
`clippy_flag` lines with `bazel run //build/quality:check --config=ci -- rust-flags`
on a BuildBuddy runner. Replace the generated block in `.bazelrc` and refresh
`MODULE.bazel.lock` on the same runner when a manifest changes. CI requires an
exact ordered match. Every Clippy action reads these flags and the root
`clippy.toml`. The engineering configuration requests the Clippy and Rustfmt
aspects. An ordinary Rust build alone does not run Clippy.

CI queries the expanded first-party Rust rule graph, checks it with
`rust-targets`, and builds the returned labels. This includes manual Rust tests,
the parser and runtime GOL variants, minimal, authorization, parser-only and
default GOL libraries, the Outlines test, the isolated worker, supervisor and
Cargo feature combinations for document compilation. The four deliberately
invalid libraries in `fixtures` are checked separately by `verify-rust.sh`.
Adding a skip tag, custom lint configuration, unconditional incompatibility,
response file, weaker lint level or lint cap fails the selection check.

## Review rules

- Use checked conversions at transport and storage boundaries. Preserve the
  direction of rounding for timestamps. Reject non-finite or out-of-range
  scores before rounding to the stored binary32 representation. The JSON
  projection in Intake deliberately preserves its established truncation and
  saturation semantics. Its regression tests cover integer precision.
- Use bounded channels. Pass environment values to the child process and
  use the supervised plugin launcher. The method and type prohibitions in
  `clippy.toml` apply to tests as well.
- Gateway (including IAM, vault and storage), Registry, GOL and the plugin
  launcher forbid unchecked indexing, string slicing, wrapping and sign-loss
  casts and forgetting resources. Pest generates an internal group attribute.
  The parser build keeps the disallowed API checks at deny where forbid would
  conflict with that expansion. The Verus kernel and proof sources are unchanged.
- Prefer an ownership or API correction. A local `#[expect(lint, reason = "...")]`
  must name a reviewed lint and state the contract that requires it. Examples
  include owned Juniper arguments, error adapters passed to `map_err` and
  schema-required floating-point rounding. CI rejects stale expectations,
  inner exemptions, groups, `allow`, `warn` and conditional exemptions even in
  inactive branches. Adding another eligible lint requires a policy review.
- Only the two generated tonic modules and flatc wire module can use their
  generated-code expectations. Their bodies, locations and allowed lint names
  are checked. Handwritten adapters stay outside these modules. The four
  standalone harness modules may expect only dead code. The IAM unit module
  may expect only item ordering. FFI has no blanket unsafe exemption.
  Keep ABI-specific operations behind reviewed safe wrappers.
- The checks cover repository configuration and first-party sources. They
  do not prove safety of external procedural macro expansions or replace
  kernel, authorization, integration and Verus tests.
