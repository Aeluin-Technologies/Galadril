# Private LI population sensitivity in Amarth

This regression exercises one incoming identity transfer and conditional
estimation. The host supplies a synthetic, closed authorization scope.
The [older exact study](../../IDENTITY_STUDY.md) remains a separate test of
two earlier JSON archives.

## Reproduction on BuildBuddy

Run the following targets on a BuildBuddy remote runner. The first is
manual. Use the repository's CI configuration, remote execution only,
no test cache, an empty tag filter for the manual test and the exact Git
commit and tree as build metadata.

- `//platform/amarth/tests/population:handoff_test`
- `//platform/amarth/tests:test_population_effect`
- `//platform/amarth/tests:test_identity_transfer`

The [source pins](../../../../build/modules/core.MODULE.bazel) select
[LI 9be667c1](https://github.com/Aeluin-Technologies/LI-ESKG/tree/9be667c1c9b7663b34c7314ae267b2d8c70d5bf2)
and the same GOL e27d955 as Galadril. A networked build action uses the
upstream Rust image and locked GOL qualification workspace. It stages
extra test modules in a disposable copy. The producer's reader, journal,
sampler, Cedar policy, scientific evaluator and existing tests are unchanged.
The second action runs the resulting binary and the pinned Python provider
in a separate VM configured with networking off. Neither a production
LI dependency nor a service credential is required.

## Scientific claim

The [register](protocol.json) fixes sixteen external subjects, four in each
binary exposure and response cell. A seventeenth subject, r-0, has observed
response 1. Its only possible positive exposure record is r-1. Under a
complete register, a separate r-1 is outside this cohort and r-0 has
exposure zero. All other linkage occurrences supply context only. A
missing registration would invalidate this design. An independent record
of exposure would discriminate the two explanations.

For each complete joint draw the Rust consumer compares labels within
that draw only. The provider receives one of two assignments and no
identity, score or outcome from the resolver. DoWhy 0.14 identifies and
estimates the contrast under the assumed graph and empty adjustment.
The treated minus untreated empirical mean is 5/9 − 4/8 = 1/18 when linked
and 4/8 − 5/9 = −1/18 otherwise. Every observed projection must match within
1e-10. Randomization, consistency, full registration and absence of
interference are assumptions. This constructed register supplies an
arithmetic oracle, without establishing an experimental causal truth.

| Approved solve | Linked | Separate | Provider calls | What was exercised |
|---|---:|---:|---:|---|
| Original LI fixture, 504 occurrences | 0 | 128 | 1 | Multi-block transfer and one observed assignment only |
| Separate [two-record control](pair.json) | 67 | 61 | 2 | Both assignments under a different fixed population |

The [first execution](https://app.buildbuddy.io/invocation/f5af4d01-76dd-4cb3-a917-a5ab9e3ab5b6)
had zero linked draws. It cannot establish that the linked assignment
is impossible. The [pair protocol](https://github.com/Aeluin-Technologies/Galadril/blob/b031ac6c2e70fdb48baa4516914f84bb8d5653d7/platform/amarth/tests/population/pair.json)
was fixed after seeing that limitation and before its own first execution.
It uses a new question, operation, generation, roster and seed. It exercises
the same library and prior family on a different population. Both use
the same synthetic pair score of 0.75 with log potential ln(3). Neither
experiment is a holdout. The [two-profile replay](https://app.buildbuddy.io/invocation/3344a21a-f5ec-496a-b80b-cb2b761c1d7a)
recorded the full revision digests used as subsequent regression pins.
The test refuses changes to either protocol, revision or draw count.

All 128 draws in each solve retain their original order and weight of 1/128.
An identical assignment within one frozen trial reuses its provider result.
There is no pooling, calibration, significance claim or return channel to LI.
The separate 42/128 missing-coverage check injects a refusal every third
draw to test accounting. It makes no claim that DoWhy discovered an
identification obstruction. Cancellation on the last draw returns no
partial result.

## Boundary of the evidence

LI opens and reopens its in-memory journal. The authorized `Journal::export`
holds a synchronous transfer grant through the computation. Its GOL peer
checks the restricted IdentityHypothesis, li.read, Read and Release against
an independently prepared descriptor. The original control covers 508
occurrences under a grouped obligation and the pair covers five. These
are not individual policy decisions. The consumer keeps the entire
recovered revision, including deferred records, model, diagnostic scores,
lineage and calibration limits. It checks the original law before and
after evaluation. The private result also records the protocol and the
event and knowledge coordinates.

GOL checks the incoming hypothesis. This test issues no GOL receipt for the
downstream effect and publishes nothing to ESKG. The worker and the host
are trusted test components. Network isolation does not isolate them from
one another. The launcher calls the declared worker by its fixed path
relative to the Bazel runfiles root. The test deliberately sets the old
environment override to a failing command and requires both real fits.
The in-memory grant test is synchronous. Durable recovery,
a live service authority, distributed revocation and an investigation
with naturally ambiguous units remain separate qualifications.
