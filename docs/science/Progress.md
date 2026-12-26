# Unified scientific intelligence qualification log

## 2026-12-26 · independent components

The four component branches remain experimental. The central agreement is
[Contracts](Contracts.md), revision 7fc0668af. The initial research wave
(11 assignments), specification (8), review (3) and first development
slices (15) have run. The seven service integration and integration review
assignments remain gated on component qualification. No production switch,
deletion of existing readers, dependency repin or release is approved.

### Frozen comparisons

* Galadril origin/main a2be7bb046064c86040136b83f96c89c55a11af2 includes
  PRs 224–227. Use isolated branches from that revision. The pinned
  HippoRAG source is d5c8329422e0a0b834a15874545cb6a74b4f9b26.
* GOL 0.3.0 aebe92f9320ba064c392c303b94651576a4e4e52 in Cargo, Bazel and
  uv shares tree 8ea95af90f0e4ffc3dddd96fe8a5da98316eb42f with origin/main
  0900d918baa06eae6836a1427ee8aaa062c65d40. Keep that pin until migration,
  reader compatibility and independent evidence are available.
* LI-ESKG 0.2.0 99571d2924f2a53bea10c78b09edab238535ff10 is the installed
  baseline. The new local branch retains it as an ancestor.

### Evidence by branch

| Repository and branch | Revisions and decisions | Checks and remaining work |
| --- | --- | --- |
| Galadril feat/eskg-memory | f96abd5fc, 7850469e1, 9da390bdc design, e2bfb293f custody, 94021da51 and f68aca1f4 remote CI, 1b8ff955b pagination, 6c5d2fd26 remote UI check | [Actions](https://github.com/Aeluin-Technologies/Galadril/actions/runs/51953225722) passed at f68aca1f4. [Denied-key counterexample](https://app.buildbuddy.io/invocation/be36e11c-d22a-4b1c-bf3c-f4d20dc5eecd) then [three targets](https://app.buildbuddy.io/invocation/a1592df1-6fd7-4c6a-ad9d-19e597610430), [lint](https://app.buildbuddy.io/invocation/882808ab-4bb4-4852-b402-a56dacb405ba), [UI and process](https://app.buildbuddy.io/invocation/dbfb417f-fcf0-4cf2-82df-95bcb90350cd) and [13 legacy Amarth targets](https://app.buildbuddy.io/invocation/b87bd103-aa1b-48bf-8b9f-b28ee4719108) passed separately. Recheck revocation fencing, hidden scan cost and continuation integrity. |
| GOL feat/knowledge-v31 | Reused feat/scalable-knowledge-p2 through 569d7b2 including indexed semi-naive execution, independent verification, GOLD v2 and publication refusal. f1ca480 research, 251ecb6 raw measurements, 441d702 and fa9eaaa specifications, 55a5f59 history, nominal views, installed composition and cache pins, a4cecfd independent occurrence transitions, cumulative bounds, template ambiguity, contributor groups and downgrade protection | [P2](https://github.com/Aeluin-Technologies/GOL/actions/runs/51956159722) passed 17 jobs. [First slices](https://github.com/Aeluin-Technologies/GOL/actions/runs/51958277097) and [follow-up](https://github.com/Aeluin-Technologies/GOL/actions/runs/51959388933) pending at checkpoint. Review complexity and mutation results. Open dynamic domains, temporal reasoning, standard library, advanced types and publication formats. |
| LI-ESKG feat/collective-v2 | 881d636 research, 77a07cd and 786c1fa specifications, b81e68a initial assembly, 7be09ae local assembly of a3bbe16 collective alternatives, b2de2849 durable ID history in restart state and 7affb5d scoped supervision | 164 local Rust tests across eight packages without default features and strict Clippy passed. Separate 15 Python checks with two RocksDB cases deselected. The journal is volatile. Open durable codec, native storage, composed provider replay, proofs and calibration. |
| Galadril feat/memory-v2 | 9db739a58 research, 501322f5e specifications, 186955cdc central contract, 5a279c629 and d3c3f230e assembly, 72855418b sealed cuts, fresh runs and exact postings, ae4325feb format, 2c0df2082 selection authority and normalized walk analysis | 7 revision, 6 association and 4 maintenance Verus obligations at kernel scope. Full replay, authorized projections including losing candidates, live release fences, LongMemEval, extracted HippoRAG and multimodal comparisons still required. |
| Galadril feat/amarth-native | 8336da8f4 research, 69bae26a0 specifications, 18e0b9366 central contract, d6b6ab0e4 and e27dd1d52 assembly, 964f18048 graph classes, PC-stable, subnormal handling, obstruction and gain checks, 3d8e0e281 and 320451020 format and docs | Two rank proof obligations. Identification completeness, latent model diagnostics, external discovery comparisons, temporal and relational assumptions and estimator validity remain open. |
| Galadril test/science-b255 | 0a093ede7 ESKG and Amarth together, b09ffd79e documentation repair | [10 targets](https://app.buildbuddy.io/invocation/7ce82538-7176-49fa-bec2-7c0471d646f6) passed with 122 Rust and six Python tests. After formatter and Rustdoc corrections [24 checks](https://app.buildbuddy.io/invocation/b8c15290-4570-4984-8e6f-4248c0daece0) passed. This assembly exercises independent libraries only. |

[Global Bazel run](https://app.buildbuddy.io/invocation/8c4a7b03-055d-4ef0-8f93-c9b5cfa8f597)
on the earlier custody revision is incomplete with failures, including
worker toolchain, network and E2E timeout issues. A network-worker rerun
is queued. All Bazel checks use BuildBuddy remote execution with local
fallback disabled. Targeted results do not establish global coverage.

### Review and next gates

Keep the original [review reports](reviews/) as snapshots at the commits
they cite. Review findings may predate corrective commits. Revalidate each
against its target and record remaining assumptions. Static selection
approval covers single-operation, exact integer sites only. Source
provenance and the authority to influence a result require separate records.
Reject unverified graph mappings and unaccounted controls. The shared
contract must preserve independent Rust dependencies, allow authorized
collaboration, and prevent reuse of selection as study admission.

Preserve the 384 eager and 768 paired cold observations under GOL
docs/v3.1/measurements. The seven-cut debug diagnostic measured 42.70 ms
for retained history versus 14.89 ms for cold evaluation. This does not
establish a speedup. The 512-state Gray traversal meters private transitions
separately. Do not extrapolate to 512 edits in one public request.
Require representative latency distributions, memory, adversarial paired
histories, scientific reference baselines, independent proof review,
migration and rollback evidence before replacing any existing path.
