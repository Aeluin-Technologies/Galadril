# Reconciliation ledger at Galadril 886ab4163

Inventory before structural changes. The base is the signed history ending at #264. The source branches stay intact. The four source groups below have 30 PRs, 96 unique commits and 100 distinct paths. The 96 original commits had a good local OpenPGP signature and a Signed-off-by trailer at inspection. A signature attests authorship under the reviewed key. It cannot certify scientific results.

- [PR map](pulls.tsv) records exact base and head, merge base, diff size and reported invocation IDs. Use the base column for stacking. Main can have advanced since a PR opened.
- [Commit map](commits.tsv) records every member of each base..head range, its original object, signature, tree and parents. Preserve the signed objects by ancestry. Multiple PRs may contain the same commit.
- [Changes](changes.tsv) contains paths and diff sizes from each merge base to its head. All 30 Git Myers diff totals matched the GitHub file, addition and deletion counts.
- [Checks](checks.tsv) records all 156 check entries returned by GitHub at inspection, including 116 successes, 33 skips and seven failures. Recheck live heads and new tests before replacement.
- [BuildBuddy](buildbuddy.tsv) contains direct GetInvocation responses reduced to status, exit and reported commit for 107 distinct IDs linked from PR descriptions. 67 succeeded and 40 failed. These include both negative controls and unresolved failures. Only 12 returned a full commit. An empty field means absent metadata. A runner success, a printed commit or a reported PR link alone cannot prove which tree ran or the scope covered.

## Responsibility and replacements

| Owner and destination | Historical inputs | Preservation test and outstanding dependencies |
| --- | --- | --- |
| Scientific foundations, integration lead | #231–234, #239–257, local integration d7a05e823 | All heads are ancestors of d7a05e823. Keep temporal feedback, strict identification and actual adjustment, descriptive Vision output, DML v4 and provider tests together. Reconcile current ESKG/GOL locks. Preserve the paired study, all failures and frozen inputs. |
| Scientific foundations, identity consumer | #258–259, 34b7994fb | Both heads descend from #257. Preserve synthetic anchors as regression only. Recheck Clippy, private receipt checks and transfer. Production requires the newer LI population contract. |
| Gateway authorization, security owner | #235, #237–238, c26bbe278 | Restore definitive SpiceDB checks and replay of authorized prefixes across sources on the new fixtures. Real service revocation and continuation required. |
| Scribe retrieval, security owner | #230, #236, 646605b96 | Preserve exact graph occurrences and cache scoping to authority and indexed vectors. Recheck against the new model-question path. |
| Investigation engine, scientific owner | Stacked on foundations | Typed proposals, providers and conditional verdicts, independent verification, alternatives, history and discriminators. No release on draft evidence. |
| ESKG integration and qualification, integration lead | Stacked on investigation engine | Real authority, consumers, journal and service exercises, scientific and performance gates. No automatic release. |

At inventory time all 30 source PRs were open. The integration lead checked each live head, reviewed conflict resolutions and ran targeted regressions before replacement. The 30 drafts were closed. A second comparison of all 30 remote branch names and SHAs against the opening inventory matched exactly. No source branch was removed or rewritten. Each signed commit in the original [map](commits.tsv) keeps its Git identity in the corresponding replacement history. Recheck with `git merge-base --is-ancestor` on the cited objects.

| Branch and review owner | Draft and inspected revision | Evidence on this revision | Remaining gates |
| --- | --- | --- | --- |
| `amarth/scribe-scope`, retrieval and security | [#265](https://github.com/Aeluin-Technologies/Galadril/pull/265) · `5b47dda78b1cb2ba7c31b357208f2f3078cdfd3d` | [Five targets](https://app.buildbuddy.io/invocation/d2d78e38-3a5c-4a21-ac53-3136cdb62439) including profile reuse and occurrence checks. Four original runtime files retained. | Real grant and revocation boundary. Encoder qualification excluded. |
| `amarth/scientific-foundations`, integration and independent science review | [#266](https://github.com/Aeluin-Technologies/Galadril/pull/266) · `151910d8814bcf1493558e1fd35c32e18dac3342` | [28 targets](https://app.buildbuddy.io/invocation/50e9a114-ea92-4d7f-ace0-4cc807d92fd8) and [targeted Rust checks](https://app.buildbuddy.io/invocation/d8605c63-c080-4c38-ac2f-b76fb4e38165). All 25 heads, 79 original commits and 85 historical paths accounted for. | Deployment, full calibration, population protocol and revocation. |
| `amarth/gateway-search`, security and integration | [#267](https://github.com/Aeluin-Technologies/Galadril/pull/267) · `1ff38ec30cddcc58cb425d84200565e9464c7145` | [Three targets](https://app.buildbuddy.io/invocation/4ae8a66a-c823-4b3f-949d-d9be584b0136) including live Gateway, PostgreSQL and SpiceDB. [Rust checks](https://app.buildbuddy.io/invocation/29e5422d-e16e-40e4-a2ca-34c9153bdc27). | A denied prefix can exhaust the 1,024-row budget. Memory, vector ranking and distributed fencing remain open. |

These are separate trees on the same baseline. They do not form a combined
service qualification. Historical checks below remain part of the record.

## Adverse checks

The failing GitHub jobs were retrieved by ID and matched to the historical head. #241 failed execution upload. #243 failed the native pipeline lifecycle. #245 and #247 failed Intake JVM sources. #254 failed PostgreSQL identity ownership, pipeline lifecycle and pleading projection. No root cause is inferred from the target name. #258 and #259 failed Clippy on the unused ownership transfer of Study in platform/amarth/tests/receipts/main.rs at line 131. Do not waive these checks.

The [baseline BuildBuddy run](https://app.buildbuddy.io/invocation/5dbfc93b-128c-4756-87b7-f0ffeebfeae0) passed eight uncached test targets on tree fefaaf6faed89990463890a44125efbaa310981b. The [parent](https://app.buildbuddy.io/invocation/d6977bc9-09a5-4b42-bf22-ceb893806267) checked that tree on 886ab4163 before running the pilot, river and machine benchmark harness tests. The runner reported eleven available processors. This establishes neither corpus reproduction nor the eight-vCPU performance profile.

## Independent design review

The scientific reviewer accepted historical reconciliation and requested stronger oracle, coverage and provider controls. The annexes retain asymmetric finite-law probes, separate population and sample targets, the ICP variance convention and an out-of-range ParCorrMult diagnostic. The security reviewer rejected operational publication. The parent contract now distinguishes ESKG head selection from LI covering cuts, private failed-mass diagnostics from authorization failures, nominal checks from authorized reads and pending records from atomic activation. Owner reconciliation and recipient fencing remain live acceptance gates. Neither review ran tests or approved a deployment.
