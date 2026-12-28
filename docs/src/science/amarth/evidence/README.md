# Paired provider evaluations and private study admission

The [investigation results](investigations.md) include graph-specific
proposals, industrial diagnosis and matched river forecasts. They retain
the failed historical controls and the actual common support.

All recorded tests ran on BuildBuddy with test result caching disabled.
[Artifact digests](artifacts.tsv) bind the child invocation, source commit,
Git tree, target, file size and SHA-256. The parent runner starts from
886ab416, applies the patch, verifies the Git tree and supplies the tested
commit as child metadata. These are measurements of separate revisions.
The test gate reports replay integrity. Publication, performance and
scientific acceptance have independent criteria.

## Static discovery

[Protocol](../../../../../platform/amarth/tests/static_panel/README.md)
at be31c8d53. First [execution](https://app.buildbuddy.io/invocation/5de73f67-baf2-4ee4-999b-d84543b8a0f5)
at 2f2a9ad4f. [Accounting replay](https://app.buildbuddy.io/invocation/7e9d399c-baf4-4687-a2f1-f3a03eaaa9b7)
at 3f01a6730 after review. The common trial and summary fields agree
except elapsed times. The replay retains independent adapter and reference
outcomes even on errors. Both runs use the same split.

There are six scenarios, 100 independent draws each, three paired methods
per draw and 2,048 units before any selection. All 1,000 admissible adapter
matrices match the respective direct causal-learn 0.1.4.8 calls. All 800
expected design refusals skipped both searches. The calls share the same
scientific implementation. Ground-truth scores use separately specified
partial graph classes. No GOL or external authority participates here.

| Method | Strong skeleton F1 | Strong compelled mark F1 | Weak skeleton F1 | Weak compelled mark F1 |
|---|---:|---:|---:|---:|
| PC | 0.9885 | 0.9851 | 0.9950 | 0.6767 |
| FCI | 0.9885 | 0.9802 | 0.9950 | 0.5861 |
| GES | 0.9950 | 0.9917 | 0.9983 | 0.7667 |

All three methods meet the prespecified 0.85 and 0.80 thresholds on the
strong primary case. On the weak case all three retain adjacency accuracy
while losing many compelled marks. There is no promotion on that profile.
The chain has no compelled marks, so its mark F1 is undefined. FCI recovered
all scored marks in the four-variable latent case. That observation does
not identify a particular latent factor. The endpoints of a PAG and a CPDAG
have different meanings. Avoid ranking the methods by pooled mark F1.

## Heterogeneous effects

[Protocol](../../../../../benchmarks/science/amarth_calibration/README.md)
at 4eeb56b63. The [first regression](https://app.buildbuddy.io/invocation/73d26ae6-098f-47f1-a176-422dec81ba3d)
at 0498ea741 and its [accounting replay](https://app.buildbuddy.io/invocation/0d03f2d6-d80b-40b0-948e-e29427467494)
at a58354c71 each use the same 100 draws per surface. The latter preserves
valid point estimates if a single inference operation fails. The separate
[calibration split](https://app.buildbuddy.io/invocation/74d193d4-017c-4949-b5d5-ea210742439f)
at a58354c71 has 2,000 independent draws per surface. Each draw uses 2,000
randomized units. Amarth and direct EconML share the historical two-fold,
32-tree LinearDML design. No GOL or embedding model runs in this comparison.

| Conditional effect | Mean error | RMSE of observed-X average | PEHE | Direct 95% interval coverage for observed-X average |
|---|---:|---:|---:|---:|
| 0 | −0.00090 | 0.05446 | 0.07871 | 1,895 / 2,000 |
| 1 + X | +0.00173 | 0.05430 | 0.07884 | 1,901 / 2,000 |

All 4,000 comparisons returned points and matched within 1e-10. Maximum
observed numerical difference was 8.89e-16 or less. Under the null, 105
of 2,000 tests rejected at 5% (5.25%, Wilson 95% interval 4.36–6.32%).
The median absolute standardized bias was 0.02425 on the mean and 0.01029
on the slope. All four upper paired bootstrap bounds were below zero for
the declared 1.05 margin. This comparison checks the same LinearDML model
through two call paths. It does not choose between estimators.

**The v1 interval verdict remains unavailable.** The original adapter exposed no
intervals. The direct provider's coverage cannot fill these six missing
cells. The calibration verdict remains unavailable despite numerical
agreement. Nonrandom assignment, nonempty adjustment sets, weak overlap,
the four-estimator comparison and operational performance remain open.

## Interval evidence on new streams

The [prospective protocol](../../../../../benchmarks/science/amarth_calibration/INTERVALS.md)
at 829922d1 fixes two independent streams, without changing the model,
the original targets or their recorded results. The
[first descriptive panel](https://app.buildbuddy.io/invocation/15ec591d-4437-4f3a-a02b-7b31f42b0f2c)
at 2e34b1d9 included 100 draws per surface. All 200 pairs returned the
observed-modifier average interval and both pointwise intervals. Every
endpoint agreed exactly with direct EconML. Maximum discrepancy for point
predictions, slopes and tests was below 9e-16. This checks extraction only.
Calibration uses a separate stream. Interval discrepancy statistics refer
only to complete pairs. Any incomplete pair fails agreement. Missing
pointwise evidence cannot distinguish support refusal from extraction
failure. Randomized assignment comes from this generator. No corresponding
assumption is inferred from observational data.

## What goes through GOL

| Study | Scientific check | GOL boundary | Persistence |
|---|---|---|---|
| [Three-node ID and IDC](../../../../../benchmarks/science/amarth_inference/README.md#replaying-the-references) | Bounded Rust decisions against y0 and marginal Ananke | No GOL in the symbolic comparison | Per-call ledgers including failed calls |
| Finite identification | Exact rationals against bounded Rust identification | One aggregate Identification receipt after the numerical gate | Private test artifacts |
| Paired trial | DoWhy and exact conditional randomization | Mechanism, Identification and Estimate for each revision | Private PostgreSQL journal |
| [Identity sensitivity](../../../../../platform/amarth/tests/population/README.md) | Joint LI draws and conditional DoWhy contrasts on a synthetic register | Incoming restricted IdentityHypothesis at Read and Release only | Reopened in-memory LI journal |
| Hydrology and industrial pilot | Frozen upstream controls and historical files | Separate GOL package and observer tests | Test artifacts |
| Static discovery and LinearDML | Direct library and synthetic truth comparisons | None in the timed comparison | Test artifacts |

The [finite control](https://app.buildbuddy.io/invocation/649f2a38-8db6-4e23-8204-7b32cc14e100)
at d139a19be compares 2,048 primary questions (1,536 functionals and 512
obstructions) and 10,240 auxiliary probes. Maximum numerical error was
2.054e-15. The [frozen manifest](../../../../../platform/amarth/tests/fixtures/finite-v1.md)
binds 2,048 source tables in order. The peer checks all three artifact
digests and framing before any GOL operation. Its positive path checks
2,050 obligations at Read and Release. Reversing the selection retains
the same set of obligations but must fail at Read before Release.
The host controls the grants. No individual identification certificate,
empirical theorem, PostgreSQL publication or service credential follows
from this aggregate read. The 88 historical external IDC exceptions
remain separate.

### Identity worker control

The [negative control](https://app.buildbuddy.io/invocation/3c9e4acf-a472-47c1-bff9-79dad499077f)
at 7679af12 set the historical worker override to a command that fails.
The two cases requiring a real fit failed and eleven other tests passed.
With the same override, the [fixed launcher](https://app.buildbuddy.io/invocation/4d15df20-f535-45a7-9455-c40cfbe83ca0)
at 0c06afe2 passed all thirteen tests using the declared runfile. Both
profiles retained their registered results. This check covers command
selection in the private harness. The runfiles tree and host remain trusted.

## Three-node comparison on BuildBuddy

The [protocol](../../../../../benchmarks/science/amarth_inference/audit/references.json)
at 3fd19e26 predates the new provider executions. At 3cfab2ba the
[strict official comparison](https://app.buildbuddy.io/invocation/408aa2dd-55b5-43c7-a865-4dd3c2637c06)
**failed** and the [separate diagnostics](https://app.buildbuddy.io/invocation/df15e0e9-df97-41f3-bcd4-52dbef59d91d)
reproduced the exact ordered failures. Counts below describe each of six
passes over the same 64 graphs. Positive and negative columns count
agreements with the bounded Rust verifier. All returned verdicts agreed.

| Provider | ID positive | ID negative | IDC positive | IDC negative | IDC exceptions |
|---|---:|---:|---:|---:|---:|
| y0 0.2.11 unmodified | 325 | 59 | 212 | 84 | 88 |
| y0 with added projection checks | 325 | 59 | 212 | 84 | 88 |
| y0 with the isolated vertex-preserving change | 325 | 59 | 292 | 92 | 0 |
| Ananke 0.5.0 | 325 | 59 | Outside scope | Outside scope | Outside scope |

The direct and instrumented unmodified ledgers have identical first seven
columns, including the header and LF terminators. Their SHA-256 is
`7ce3fc730f21776dc4c64b2d8793afec4e51591de8b2f47f1a12e26c070f1844`.
All 88 KeyErrors per pass coincided with the loss of isolated vertices.
Rust classified those keys as 80 functionals and eight obstructions.
Preserving the nodes removed the exceptions on this profile. The original
wheel remains blocked for IDC. This comparison checks functional existence
only. Formula equivalence and empirical validity remain separate questions.

The same diagnostics ran both five-node targets. All three archived files
matched byte for byte with and without the GOL review. The peak process
RSS for the three-node direct, instrumented, corrected and marginal Ananke
processes was 95,864, 95,132, 95,240 and 413,916 KiB respectively. Runtime
profiles include different setup and graph checks. There is no common
8 vCPU and 32 GiB hardware qualification here.

The earlier run at a89adaad recorded an empty unit-test log for
`differential_test`. The launcher was missing its unittest entry point.
Exclude that initial target from the evidence. The 3cfab2ba logs record
three differential tests, three panel tests and two Ananke adapter tests.

## Private study with GOL

[Combined test](https://app.buildbuddy.io/invocation/87b437db-f5a7-43a4-ac62-3cac7827d07b)
at 1443e2276 runs [the paired trial](../../../../../platform/amarth/PAIRED_RESULT.md)
and one synthetic correction. Each goes through three GOL reviews of a
72-occurrence roster. The private PostgreSQL journal preserves the two
activations across a new connection. The owner fixture simulates grants
and denials. See the [security boundary](../../../../../platform/eskg/science/README.md).

The recorded observation for both studies was 20.465 s for Python startup
and provider replay and 40.61 ms for the Rust layout, GOL reads and dossier
assembly. The first successful recording took 17.01 ms, activation 14.13 ms
and the two recovery operations together 34.44 ms. These are single elapsed
times on a shared test worker. Provisioning, unsuccessful operations and
the simulated correction's writes are outside those intervals. No isolated
GOL latency, percentile or reference hardware claim follows.

[Negative controls](https://app.buildbuddy.io/invocation/129c0ff3-73f3-4e75-b654-cd9aa6c5a56e)
reproduced an exchange of control and seal and a mismatch in information
flow. A [further test](https://app.buildbuddy.io/invocation/2e799e72-4020-480d-87e1-4a0105eb87c8)
caught reuse of a role seal. The combined test includes all three fixes.
There is no service-level publication, automatic revision selection or
authorization to release a result.

## Worker accounting

The scheduling request on a BuildBuddy controller is insufficient evidence
for its remote tests. The worker samples at b16affc11 showed only three
affinity CPUs and a 45 GiB memory limit in both provider replays. The
reference request now applies to the actual test action. The subsequent
[static replay](https://app.buildbuddy.io/invocation/c80c5e42-dd16-40a1-8a02-61c1abe56996)
at 5b7e70a82 still had three affinity CPUs and a 45 GiB limit. Verify the
private worker file alongside the controller logs before reporting any
reference timing. A new measurement on the same split remains a replay.
