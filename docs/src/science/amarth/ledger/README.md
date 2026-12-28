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

The old PRs remain open pending preservation and review. For each destination compare the original head against the replacement with `git merge-base --is-ancestor`, inspect every conflicting resolution and record the new SHA. A preserved commit alone cannot show that later edits kept the behavior. Require a reviewed replacement diff, independent regression results and a matching new PR before closing a source. Recheck the live source head and stop if it moved. Never delete its branch.

## Adverse checks

The failing GitHub jobs were retrieved by ID and matched to the historical head. #241 failed execution upload. #243 failed the native pipeline lifecycle. #245 and #247 failed Intake JVM sources. #254 failed PostgreSQL identity ownership, pipeline lifecycle and pleading projection. No root cause is inferred from the target name. #258 and #259 failed Clippy on the unused ownership transfer of Study in platform/amarth/tests/receipts/main.rs at line 131. Do not waive these checks.

The [baseline BuildBuddy run](https://app.buildbuddy.io/invocation/5dbfc93b-128c-4756-87b7-f0ffeebfeae0) passed eight uncached test targets on tree fefaaf6faed89990463890a44125efbaa310981b. The [parent](https://app.buildbuddy.io/invocation/d6977bc9-09a5-4b42-bf22-ceb893806267) checked that tree on 886ab4163 before running the pilot, river and machine benchmark harness tests. The runner reported eleven available processors. This establishes neither corpus reproduction nor the eight-vCPU performance profile.

## Independent design review

The scientific reviewer accepted historical reconciliation and requested stronger oracle, coverage and provider controls. The annexes retain asymmetric finite-law probes, separate population and sample targets, the ICP variance convention and an out-of-range ParCorrMult diagnostic. The security reviewer rejected operational publication. The parent contract now distinguishes ESKG head selection from LI covering cuts, private failed-mass diagnostics from authorization failures, nominal checks from authorized reads and pending records from atomic activation. Owner reconciliation and recipient fencing remain live acceptance gates. Neither review ran tests or approved a deployment.
