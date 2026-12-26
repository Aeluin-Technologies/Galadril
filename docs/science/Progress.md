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

## 2026-12-26 · independent qualification and restart

The earlier entries are dated snapshots. This entry supersedes the
pending status for the following checks. Temporary directories disappeared
during restart. The signed branch histories survived. Recreated worktrees
are outside the tracked sources. New copies of the independent
[security](reviews/recovery-security.md), [architecture](reviews/recovery-arch.md)
and [proof](reviews/recovery-proofs.md) reviews distinguish recovered
conclusions from rechecks. Lost temporary reports and raw coverage files
cannot support new claims. Preserve the committed observations and require
fresh measurements when the target or its dependencies change.

### Galadril · feat/scientific-kernels

* Shared Rust admission 95bd33bf and cc56ba85 uses one operation, an
  independently reconstructed owner roster and an IFC boundary. The 14
  obligations at 813d19c5 include abstract and production checks. Live
  owner authentication and publication fencing remain host premises.
  ESKG 5f8d461c and 33fb0bc7 require explicit bridge endorsements and
  charge prior and mention sites. Amarth 60cb00343 and 979c405e keep
  study roles distinct and meter comparisons. ESKG ec2f3784 and 131725a7
  compare full rosters and invalidate withdrawn inputs before evaluation.
* At f4ef4afc5 the [20 tests](https://app.buildbuddy.io/invocation/0b8510ef-7d44-469d-9c50-b644e4100b5b),
  [46 build and lint checks](https://app.buildbuddy.io/invocation/b24d755d-808d-4cbc-8886-90720e43b993)
  and [20 coverage targets](https://app.buildbuddy.io/invocation/ae693917-4362-49b3-b212-e1dc37c68be1)
  passed. The pre-restart check compared 303 source files before and
  after the run. Combined LCOV digest
  `3db151b5e72b299a5f32353b857ec24cc2f05a52d9013f2c8a7f1c12d2ff0036`
  covered 12,965 of 13,485 lines in 110 files including tests. Later
  [contract consumers](https://app.buildbuddy.io/invocation/6a5c58b3-0dee-4223-af56-2456999b1398)
  at 6a95f7f24 and [engineering checks](https://app.buildbuddy.io/invocation/5ccb8a17-9ffc-4ffd-96f8-b2864178aaae)
  at 5dffb8ae3 passed. The [scientific and knowledge jobs](https://github.com/Aeluin-Technologies/Galadril/actions/runs/51962674719)
  cover 31a916b90. The earlier global run still has failures.
* Amarth ecbce85b7 repeats complete cohort admission for each estimation.
  67999dbe9 adds the fixed-target interval diagnostics. Corrections include
  8b87ee0b6 for two-tail precision, 02f2efe66 for interim BH ambiguity
  and 7f4137b57 for equal-observation countermodels. In the
  [external comparisons](../../benchmarks/science/amarth_eval/README.md)
  causRCA all-causes Prec@1 was zero across 100 runs. Any-root Accuracy@1
  was 4/14 on the overlapping holdout. CausalRivers yielded pooled lag
  AUROC 0.6875 versus VAR 0.484375 on four usable windows. Neither study
  establishes mechanism truth or a general advantage.

### Retrieval and admissible comparisons

Keep the [original results](../../benchmarks/science/eskg/README.md) at
de1c23feb and the [scorer tests](https://app.buildbuddy.io/invocation/7116bbca-f969-46a4-a40e-5efd33a2b833).
All 500 S histories ran. Thirty abstentions are outside retrieval metrics.
Mean Recall@5 on the remaining 470 was 0.913191 for BM25, 0.868262 for
the lexical mixture and 0.610851 for its directed walk. The
[24-score numerical replay](walk-fd157c4e.txt) on
[BuildBuddy](https://app.buildbuddy.io/invocation/fd157c4e-695a-4196-9ccd-2288b95125b9)
had maximum error about 1.65e-13. Numerical agreement establishes no
retrieval advantage. Keep the adverse retail and tied HotpotQA controls.

The [M preflight](https://app.buildbuddy.io/invocation/492d6511-fd25-4c18-95e4-d6629b24d093)
at 8f2b7e7e4 verified all 500 histories with 460–490 sessions. The
original 128-session and 150,000-token profile refused the complete
histories. The official wrapper also limits the index to 256 passages.
The new bounded native path needs full parity and capacity evidence.
Never score a structural refusal as a successful tie. Keep the S release
as a known replication. Freeze the same authorized corpus, logical
budgets, worker isolation and measurement profile for trained dense,
hybrid, BM25, official retrieval and native ESKG before opening grades.
Report supplied features separately from end-to-end upstream extraction.

### GOL · feat/knowledge-v31

[Actions at 8a00ff4](https://github.com/Aeluin-Technologies/GOL/actions/runs/51962262627)
finished successfully. The dynamic cuts at fcd4cc92 checked 512 signed
graphs. 3506aa8 compared 640 tick cases and 5ca1a33 added shift proofs.
In six debug pairs c65f972 reduced median retained time from 59.26 to
23.94 ms. Rebuilding still took 18.05 ms. Keep both series in
`docs/v3.1/measurements` in GOL. Detached reader 30eafa2 with b90bbd0
charges replay copies and page checks. Preserve the 12k refusal and 8k
success. 8d9cb0b8 and dfc8c9af cover multi-producer joins and exact
installation transfer. [4317b72](https://github.com/Aeluin-Technologies/GOL/actions/runs/51967400227)
includes e871e4ac and 93f59239 for product transforms and scientific tags.
Require independent binding of runs, positions and roots. No host release
or upgrade of the Galadril dependency follows from these checks.

### LI-ESKG · feat/collective-v2

The earlier 024ca296 assembly passed 202 no-default-feature tests across
eight packages, strict Clippy and 13 Verus obligations with five negative
controls. L/2.1 requires a generation-bound file journal and rejects L/2.0
reopening. e8d09ff retained 504 holdout buyers, omitting 55 of 88 true
links during gating. Name-only pair F1 was 0.414 versus 0.355 with
addresses. Unconditional log loss was infinite. Sparse refresh took
15.88 microseconds at the median versus 9.88 cold. Keep the raw 13,600
comparisons and the 291,840-operation contention observations in 934a094.
The new assembly df4ffa3 combines L/2.2 closed-generation replay f4a596b
with 3b30bde. In the 16 NASA EPIC comparisons timestamps alone accounted
for the observed discrimination. Synthetic joint Brier improved to
0.04387 from 0.09971 while recall fell to 0.80 from 0.93. Verify
same-generation deterministic replay, uncertain commits, independent
anchors and current decisions before promotion. No shared or machine
power-loss guarantee follows from file-journal tests.
