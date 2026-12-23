# Scientific benchmarks

Use these packages to distinguish statistical evidence, connector fidelity,
deployment correctness and resource isolation. The [contract](CONTRACT.md)
and [extension guide](science/README.md) define those boundaries. A passing
method run cannot release a deployment. No benchmark-specific logic belongs
in a service.

| Question | Execution and evidence |
| --- | --- |
| What did the methods predict? | [Frozen study, scores and counterexamples](science/pilot/README.md) |
| What did the reference methods achieve? | [causRCA](science/causrca_eval/README.md) and [CausalRivers](science/river_eval/README.md) |
| Which identities match and what changes during floods? | [Station identity](science/geography/README.md) and [time-series audit](science/rivers/README.md) |
| Which capabilities belong to Amarth? | [Implementation audit](science/engine/README.md) and [metric definitions](science/metrics/README.md) |
| What can a Camel worker actually read? | [Transport procedure](science/transport/README.md) and [observations](OPERATIONS.md) |
| What information does each effect depend on? | [End-to-end flow audit](IFC.md) and [Registry feasibility](REGISTRY-IFC.md) |
| Where does a deployed observation go? | [GOL and Vision packages](science/models/README.md) and [isolated deployment](../tests/e2e/scientific/README.md) |
| How do we challenge boundaries and measure contention? | [Isolation controls](science/isolation/README.md) and [operational metrics](science/operations/README.md) |

## Prepare one input

Use the repository's locked uv environment. Reserve a private directory on
the coordinator. The CLI accepts only registered releases. Collect each role
in its own file outside the repository. The following projections contain
observations only.

```sh
umask 077
export PYTHONPATH="$PWD/benchmarks"
work=$(mktemp -d /private/tmp/galadril-projections.XXXXXXXX)
project() { uv run --offline --no-sync python -m science.pilot.release "$@"; }
project csv causrca "$work/cache" real_op/dataset_real_op_31410.csv 0 128 > "$work/a.csv"
project csv rivers "$work/cache" east:random_3:0 0 128 > "$work/b.csv"
project csv causrca "$work/cache" real_op/dataset_real_op_31410.csv 0 256 > "$work/machine.csv"
project csv rivers "$work/cache" east:random_3:0 0 256 > "$work/river.csv"
```

The cache is verified even on hits. The raw CSV projection preserves cell
strings. The envelope mode prepares the existing text pipeline's two-column
CSV transport. Methods cannot use a projection's filename as input.
Follow the [industrial data attribution](science/causrca/README.md) and
[German discharge data attribution](science/rivers/README.md) for all
extracts. Do not commit raw archives, projections, temporary keys, tokens
or unredacted diagnostic logs.

## Checks

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  //benchmarks/science/... //tests/e2e/scientific:all \
  //tests/e2e:e2e_support_test //tests/e2e:test_transport_contracts
bazel build --config=ci --config=ci-test --config=engineering-rust \
  //benchmarks/science/models:publication_test
```

Live runs require explicit operator approval and a clean, disposable
non-production runner. Never reuse a tenant's service account, mount
evaluation files in the stack or weaken a policy after a refusal.

## Engineering evidence

BuildBuddy ran these checks during development. The invocations use different
revisions and overlap. Counts are Bazel targets and must not be added.

* [Kotlin and acquisition](https://app.buildbuddy.io/invocation/1731a4e2-998a-4880-a6cd-218dcaa188cc)
  ran 35 targets including the quality harness. The
  [fast repository suite](https://app.buildbuddy.io/invocation/7c1f3b4b-9c53-4255-9f4c-0bfeda747711)
  also ran the Kotlin verification script. Its test filter excluded integration,
  Docker, benchmark, periodic and image layout targets.
* [Authorization](https://app.buildbuddy.io/invocation/ff4a720c-2d8d-4bda-b838-118c160dcb91)
  ran 41 targets. [Gateway and ontology](https://app.buildbuddy.io/invocation/9374acde-d36b-4ba1-8bae-6e8ef856c3b8)
  passed the engineering Rust build and 33 targets.
* [Vision Rust](https://app.buildbuddy.io/invocation/413d1dd2-5beb-4804-8723-81701a1938c9)
  passed its engineering checks. [Context propagation](https://app.buildbuddy.io/invocation/afcb1ff5-aa28-4156-9bde-d86f28e7484a)
  ran 19 targets including the scientific worker, resolution authority,
  local session, hexagonal boundaries and telemetry contracts.
* [Studio and blind grading](https://app.buildbuddy.io/invocation/bc69f9f2-c70e-4954-abc2-8116a7c73877)
  exercised two additional control suites independently of deployed services.
* [After the decimal correction](https://app.buildbuddy.io/invocation/ca39cb84-6428-4bca-9806-5350ce0efa07)
  the benchmark and E2E support tests, GOL permission, receipt and IFC
  checks, telemetry contracts, architecture and Python CI passed. The
  [Rust contract run](https://app.buildbuddy.io/invocation/727a261c-f9c2-492e-81a6-c9727abb34f8)
  compiled the two profiles and checked the worker representation.
* [Two-volume harness](https://app.buildbuddy.io/invocation/bdc37cce-e62b-4387-967c-07f1690833c4)
  passed [41 targeted tests](https://app.buildbuddy.io/invocation/bc3ad8f5-b953-4bf2-a15d-036e179040be),
  architecture and Python CI. The Python gate still reports warnings in
  existing code, including Amarth and E2E scenario helpers.
* [Coverage and complexity](https://app.buildbuddy.io/invocation/c04faf06-0e77-4506-8cfd-8950df02de88)
  completed before the wire correction. CI reports high CRAP scores and
  missing function measurements as warnings. Examples include existing
  Gateway and authorization functions with high scores and unmeasured
  coordinator and CLI functions under `benchmarks/science`. This was
  neither a warning-free strict gate nor coverage of live deployment tests.
  No thresholds or exclusions were changed.

## Weekly live qualification

[Scientific benchmarks](../.github/workflows/scientific-benchmarks.yaml)
runs on Sunday at 03:17 UTC once installed on the default branch. Each
engine gets an independent BuildBuddy job with both tenants, the standard
192-row schedule, a one-hour Amarth window and two Studio sessions.
Manual dispatch also offers the original 15-minute window. Keep results
from the two publications separate. The existing repository secret
`BUILDBUDDY_ORG_API_KEY` is needed only for Bazel steps.

Open **Show benchmark results** or the Actions job summary. The table
counts rows in batches that reached verified analytics. A dash means no
delivery was scheduled. Zero means no verified capture for that batch.
A failed job stays failed even if every batch completed before Studio.
The workflow reports operational checks. For offline scientific scores
use the [frozen study](science/pilot/README.md).

The weekly job checks for the exact reviewed transport projections in
BuildBuddy first. On a cache miss the projection tool fetches the original
release without the BuildBuddy credential. Both paths verify size and
SHA-256 before the deployment. An unexpected payload fails the job. A
hosted runner can fail before testing if the cached object has expired
and the upstream repository refuses its request.
