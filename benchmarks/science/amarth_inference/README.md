# Matched binary intervention benchmark

Run `//benchmarks/science/amarth_inference:comparison_test` on BuildBuddy.
This test-only target builds a fresh Rust fixture generator. It supplies
the exact same cell counts, target masses and verified native result to the
comparison. No benchmark label enters the generator. External fits receive
only the expanded observations. The expected effects live in the test.
No live cohort, service access, graph repair or release is involved.

The sole graph is W → A, W → Y, A → Y. Each complete independent row has
one binary baseline, one binary assigned treatment and one binary outcome.
Assume consistency, no interference, conditional exchangeability given W
and stable conditional arm means in the target. For each treatment level
the Rust fixture replays the DAG proof before calling `standardize`.
Counts follow A, W, Y order with Y fastest. Both paths require at least
two observations per arm and a 5% arm share in each stratum. A failed
support check prevents both library fits. The expansion limit is 4096 rows.

DoWhy 0.14 must identify exactly W as the adjustment set. Its regression
uses an intercept, A, W and the A × W interaction. It predicts under each
intervention at both W levels. EconML 0.17.0 uses a T-learner with linear
regression per arm and W as its feature. Both specifications are saturated
on this binary domain. Neither method samples, tunes or needs a seed.
The comparator explicitly averages both stratum contrasts using the fixed
target masses, which can differ from the observed proportions.

| Rows | Target W=0 to W=1 | Stratum risk differences | Expected target difference |
| ---: | --- | --- | ---: |
| 400 | 3 to 1 | 0.5, −0.5 | 0.25 |
| 120 | 3 to 1 | 0.7, −0.2 | 0.475 |
| 120 | 1 to 3 | 0.7, −0.2 | 0.025 |
| 16 | 1 to 1 | −0.5, −0.5 | −0.5 |
| 16 | 1 to 1 | Empty arms | Refused |

The two 120-row paths reuse exactly the same observations. Their observed
W ratio is 90 to 30. A default empirical average would miss the third
target by 0.45. A direct optimized Rust run with Python 3.13 on macOS
arm64 gave absolute errors below 2e−15 for all reported points, against a
prespecified tolerance of 1e−10. DoWhy issued an upstream pandas warning
about the deprecated copy argument. This comparison checks point-estimate
agreement only. It establishes neither external interval coverage nor
validity of the causal assumptions. See the [native interval oracle](../../../platform/amarth/native/inference/README.md)
for independent coverage evidence.

## Isolated provider audit

The [decision panel](audit/panel.py) checks symbolic existence only. Its
[driver](audit/replay.rs) calls the existing Rust search and verifier.
No estimator, outcome oracle, scientific algorithm or wire adapter lives in
the driver. The BuildBuddy target
`//benchmarks/science/amarth_inference:panel_test` checks the original
768 keys in order across six passes and hashes every native decision
against the archived transcript. The [archived recipe](https://github.com/Aeluin-Technologies/Galadril/blob/be07d8e0f871ea0895fe573a9b9db056e319d314/benchmarks/science/amarth_inference/README.md)
used an isolated lock incompatible with the application runtime.
Treat the archived host timings only as historical observations.

### Replaying the references

The [frozen protocol](audit/references.json) predates the new runs.
Use separate BuildBuddy actions for the strict official target and the
diagnostic group. Explicitly select these manual test labels in
`//benchmarks/science/amarth_inference` with test result caching disabled,
the CI configuration, no tag filter and remote execution only. Each test
receives a fresh prefix on a network-disabled Linux Firecracker worker.
Only the test environment builders fetch the pinned binary distributions.
The [launcher](audit/reference.sh) verifies the protocol digest. Each
reference checks its own sources. No provider enters the application lock.

| Target | Question | Success criterion on each of six passes |
|---|---|---|
| `y0_official_test` | Unmodified y0 0.2.11 on Python 3.13 | All 384 ID and 384 IDC calls agree. Currently fails. |
| `y0_loss_test` | Same wheel with additional graph inspections | Same 88 ordered exceptions and missing isolates, all other decisions agree. This checks the diagnosis only. |
| `y0_vertices_test` | Separate one-line source experiment | All edges and vertices retained as required after each transformation, 768 agreements, no exceptions |
| `ananke_test` | Ananke 0.5.0 OneLineID on Python 3.11 | All 384 marginal ID decisions agree, including graph and fixed-node checks. No IDC claim. |

Use `panel_test`, `differential_test` and `ananke_reference_test` for the
input, projection and refusal checks. Each full reference run writes
`decisions.tsv` in the test outputs, including on an official rejection.
Partial traces are labeled `partial-decisions.tsv`. Compare the first
seven fields in order within the declared question set. The last three
columns measure native search, native verification and the provider path
in nanoseconds. The diagnostic paths include extra graph inspections.
Ananke initializes lazily on the first query. These timings do not
support a speed ranking. Repeated passes add no distinct questions.

For treatment X, delete incoming arrows and all bidirected edges incident
to X. Every original vertex still belongs to this graph. The wheel
explicitly supplies only X to the constructor. Endpoints of remaining
edges reappear, while other isolates disappear. The experimental prefix
replaces that one argument with the full vertex set and checks both
source digests. It keeps the rest of the identification code unchanged.
Neither run checks equality of the resulting symbolic formulas. GOL
checks the separate five-node numerical replay described below.

The isolated y0 driver intentionally reports failure on any rejected provider
call or decision mismatch. Do not ignore its exit status. On the reviewed
wheel 88 IDC calls per pass failed with KeyError, including every empty
graph. The other 680 decisions per pass agreed. Keep all failed keys and
their digest in the transcript. A missing provider, changed source, invalid
result, interrupted run or failed native replay is incomplete evidence.
Each manual target has a 900-second deadline including staging. The audit
has fixed panel sizes and does not supervise arbitrary workers.

The [provider audit](https://github.com/Aeluin-Technologies/Galadril/blob/be07d8e0f871ea0895fe573a9b9db056e319d314/docs/science/amarth/providers/Inference.md)
records the protocol, failure diagnosis and limitations.

## Five-node oracle

Run `//benchmarks/science/amarth_inference:finite_test` on BuildBuddy after
the historical transcript check. Follow the [frozen protocol](../../../docs/src/science/amarth/identification.md#proposed-frozen-qualification-panel).
The Python side computes the exact interventional distribution with integer
weights, then independently integrates observed conditional risks with
rational arithmetic. For each endpoint bow it instead demonstrates two
models with identical observations and unequal intervention responses.
The Rust fixture only receives the observed counts and reconstructs the
graphs in the declared order. Search, certificate replay and numerical
evaluation use the archived libraries.

The primary denominator is 1,024 masks × two questions at X=1. The
10,240 additional checks exercise the other action and conditioning levels
and an asymmetric law. For bows the two profiles repeat the same witnesses.
Repeated checks add no independent observations. Conditioning is limited
to one binary baseline variable C in these five-node graphs. This panel
cannot establish general IDC correctness. For functional cases only,
the test compares the exact conditioning mass with a separately verified
marginal probability of C under intervention, even when IDC exchanges C.
Obstruction rows check the verdict only and carry no numerical mass.
A timeout, missing row, altered order, invalid verdict, incomplete distribution
or absolute error at or above 1e-10 fails the whole test.

The test output archive contains little-endian unsigned 16-bit counts for
32 cells per table, with Y fastest, then X, D, C and B. Mask is the outer
loop and the denominator offset takes values 2 then 3. Exact and native
transcripts use keys `mask:offset:X:C`, where `all` denotes a marginal.
Numerical columns are the two Y probabilities and the conditioning mass.
The exact transcript also marks primary versus supplementary rows.
Wall time includes process startup and I/O in the native measurement.
The maximum child RSS on Linux excludes the Python parent. This test
does not measure ten-variable p95 latency or qualify an external provider.

## Paired provider witnesses

The [acceptance criteria](../../../platform/amarth/native/inference/EXTERNAL.md)
predate the implementation. On BuildBuddy run `orders_test`, then the
manual `ananke_orders_test` and `y0_orders_test` targets in this package
with the same remote options as the three-node comparison. Use the separate
`finite_test` as a native baseline. Compare only the 1,024 marginal
`mask:2:1:all` keys. The providers see only the graph and question. Python
records the observational law and exact control alongside the reply.

The [first paired run](https://app.buildbuddy.io/invocation/dea57e08-de24-4d44-b06b-2999b1f2c9ab)
at `60d2952a` used unmodified wheels. Each provider agreed on 768 positive
and 256 negative questions, with zero missing answers or conflicts.

| Provider | Import and source checks | Sum of 1,024 timed adapter calls | Process peak RSS |
| --- | ---: | ---: | ---: |
| y0 0.2.11 on CPython 3.13.18 | 2.447 s | 0.496 s | 94,448 KiB |
| Ananke 0.5.0 on CPython 3.11.18 | 11.631 s | 0.805 s | 413,272 KiB |

These are individual measurements on different runtimes. Adapter work
includes graph checks and either rendering the expression or encoding
the order. The first call can include lazy initialization. Peak RSS also
includes the oracle and harness. The Rust subprocess took 228 ms including
startup, transport, replay, estimation and independent negative searches.
Child peak RSS may inherit the Python footprint and cannot isolate Rust
memory. No speed ranking or deployment budget follows from these figures.

The ordered `orders.jsonl` files retain all expressions, fixing steps and
refusals. For Ananke, `orders-input.bin` contains 64 bytes of counts per
question followed by a one-byte block count. Each block gives a one-byte
district size D, D district indices and 5−D elimination indices in BCDXY
order. Zero blocks denote an explicit negative decision. In this run 224
negative replies included partial orders. The ledger preserves them but
only independently replayed obstructions can support non-identification.
All 768 positive questions passed Rust replay of the supplied orders.
The maximum absolute error against the rational control was 8.882e-16.
`orders-observed.tsv` contains both outcome levels or the obstruction.
The numerical comparison does not evaluate y0's symbolic expressions.

The fixture binds records by position in a closed panel. It supplies no
signed production mapping. The independent `finite_gol_test` covers the
native aggregate only. No GOL receipt here authenticates an external
provider or licenses release. The service must bind input revisions,
question, law, premises and provider evidence before any such use.

### Upstream contribution

Keep the [public y0 source](https://github.com/y0-causal-inference/y0/tree/c11df781ccbc78f7c35739c49bcc7f7c54d71163)
independent of GOL. In a separate [source regression](https://app.buildbuddy.io/invocation/7a878ea1-5ed1-4388-8e88-927aa5b59cd1),
the same three new checks failed before preserving the vertex set and
passed afterwards. The two modules then had 38 passing and four skipped
tests. The [fixed-order strict comparison](https://app.buildbuddy.io/invocation/8fe608f4-527e-42dd-b1a6-a8f02dc3532f)
reproduced the exact 88 IDC errors. Restoring the vertices yielded 80
expressions and eight explicit refusals on those keys. The other 680
decisions were unchanged. Both runs keep the failing control.

Propose the graph correction separately from an optional, versioned ID/IDC
trace. Preserve typed expressions, the original question, edge layers,
topological order, rule applications, subquery links, separation witnesses,
normalization and explicit obstructions. Never execute printed formulas.
The trace proposal is unimplemented. Use an Amarth adapter for GOL and
retire any temporary patch once a released upstream version passes.
