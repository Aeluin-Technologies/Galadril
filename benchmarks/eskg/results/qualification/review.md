# Evidence after independent review

Each linked JSONL starts with the complete Git revision and the BuildBuddy
test attempts. Follow the [reproduction procedure](README.md) with the
corresponding labels. The results describe distinct revisions. Later edits
cannot change the status or scope of an earlier measurement.

## Reconstructing earlier source trees

The first qualification commits were replayed above the final reviewed
engine. The recorded SHA always names the original run. For each of the
nine earlier source revisions below the only differences with the listed
stack commit are 14 paths under `platform/eskg` and
`benchmarks/eskg/reasoning`. Both directories at the original run are
identical to their trees in `ad02186f9021b93ff5b07e64cd3c5e9376d8f98c`.
To reproduce the exact earlier source without its original commit object,
start from the stack commit in a fresh disposable worktree and restore
both directories in the index and worktree from that ancestor. Check that
`git write-tree` equals the recorded tree before running on BuildBuddy.
The commit identities remain different. Do not assign early observations
to the final engine.

| Original SHA prefix | Stack commit | Original Git tree |
| --- | --- | --- |
| `0551481cc` | `82663be22` | `639126978a5124f4dd976124e9a9331825b36c95` |
| `0ed493260` | `c02607f7e` | `e5a0484e23cad26a2ef473484cf9d76419f952a2` |
| `2f9afaead` | `0692620b4` | `6563830a4a43dc11b3541b655e9f13c6dc4d1362` |
| `46ca52791` | `07fa7f162` | `90110eb13c0f14068b71753be3da7b28d9f1230c` |
| `4aec9de52` | `a3cac800a` | `61936b18dac3894264f3a7e69046da50ff0feabc` |
| `5f346576f` | `73bf8a642` | `2dcdccd6af93190780019847c861a2cf0874ac7a` |
| `9570016a3` | `6846605d7` | `b314b93c69e7291efd4c0866d99056885188a739` |
| `be4e6ebd4` | `d2b152ad8` | `6a5193091fe6b67c6ca50ddea1d01a0534265382` |
| `c2cf5d731` | `29e9d1ca8` | `4327e4f5e27dfff888144830570a3f078a8b3278` |

## Private publication and access

The [initial withdrawal trial](https://app.buildbuddy.io/invocation/9997ce63-b9ab-4fb0-9d98-7d4b17228d0c)
passed [five optimized targets](withdraw.jsonl). A guard double withdrew
historical and current rights after admission in 340 cases across ten
tenants. All 340 retries were refused. A separate PostgreSQL session rotated
the epoch while ten already admitted writers were waiting for a row lock.
The resulting obligations remained pending.

The [database restart trial](https://app.buildbuddy.io/invocation/39915b57-e96e-4168-835e-dbd4103b99b2)
passed [five optimized targets](restart.jsonl). It stopped the disposable
PostgreSQL container with zero grace at each of ten boundaries. Each stop
required exit status 137 and interrupted ten separate tenant sessions.
The test waited for WAL recovery on the same storage. It checked the
six publication tables before reconciliation and required identical
receipts from two exact contenders plus refusal of a conflicting activation.
A final sweep read all 100 active requests. The existing independent 100
writer deaths remained enabled. In this revision the withdrawal test also
covered two domains per tenant, 680 withdrawals and 680 denied retries,
and required all seven tables to be empty outside the transaction scope.
These tests do not simulate disk loss, machine loss or replicated failover.

The [first Gateway policy trial](https://app.buildbuddy.io/invocation/c3d24443-c985-40a6-ae35-7357c5f5eb35)
passed [two targets](evidence-live.jsonl) with `--test_arg=evidence`.
The application used PostgreSQL, SpiceDB v1.56.2 and Cedar in disposable
fixtures across ten tenants with repeated business IDs. Adding 33 denied
events left items, warnings, engine and continuation behavior unchanged.
Removing the first event's relationship during the lookahead caused refusal.
An old continuation failed after withdrawal. The new list returned only
the remaining event. Changing the policy to forbid blocked the next page.

The [private-key scan](https://app.buildbuddy.io/invocation/b86a5e84-1a4c-4b3b-b05a-74f1d4d6c942)
passed [four integration and 39 filtered checks](key-window.jsonl) with
forced row security and 257 denied events in one tenant. The new probe
returns only private positions and verifies a resumed anchor. A second
query loads exactly the selected keys. A reviewer identified a window in
which the first record could still be loaded after its permission was
removed during lookahead. The release guard refused the page. Revision
0534f4323 adds a second check immediately **before** materialization.
The deadline covers selection, that check and materialization. A local
statement timeout caps each SQL statement and preserves tighter role
limits. Saturation and timing remain observable. Live checks at separate
resources and a later network send are not one atomic authorization fence.

The [Rust gate](https://app.buildbuddy.io/invocation/22c58245-ded4-4339-b38d-0c6b84381e02)
and [53-target fastbuild run](https://app.buildbuddy.io/invocation/b3e2b984-8d5f-4093-908e-7e11d004fb63)
on d5fed60ea passed. The [attempts](reviewed.jsonl) include Gateway with
839 tests passed and one ignored. The subsequent
[engineering build](https://app.buildbuddy.io/invocation/161b681c-b873-49ec-b725-45a6767c9339)
covered the new database stop control on 89ec2bfa7.

At 57b10a082 the [Rust gate](https://app.buildbuddy.io/invocation/c13c0ba4-4a46-408f-8815-fe9e7e9b9400)
and [54-target run](https://app.buildbuddy.io/invocation/c7432b66-8bf6-4cae-ad54-c70c6730b17c)
passed. The [attempts](guard.jsonl) include the pre-read revocation
regression, the live policy fixture, all seven tables including the
frontier on both sides of each container stop, and 839 passed Gateway
tests with one ignored. This is the fastbuild scope. These checks do
not include the later persisted producer target.

The [persisted producer trial](https://app.buildbuddy.io/invocation/2958a4ca-f4c0-4040-9cf9-db4404f37668)
passed [both optimized targets](durable.jsonl) at a48004d06. For each of
100 distinct cases it recorded two GOL generations, checked incremental
results against a full rebuild and required activation retries to return
the identical receipt. A new database connection rechecked both historical
and current denials, then verified both certificates against retained inputs.
All initial cases and 70 corrected cases had the expected disagreement and
its two contributing assertions. The other 30 returned no explanation for
that atom. This uses one tenant with 100 domains and fixture authorities.
The [first engineering check](https://app.buildbuddy.io/invocation/0fbbd72f-60a5-4239-8719-e16cae752972)
required documentation of the test oracle's assertions.
The [rerun](https://app.buildbuddy.io/invocation/b75b6ab4-3591-48dd-8d51-0519d921d0a9)
passed the three affected Rust targets on 79a02dd3e.

The [next CI run](https://github.com/Aeluin-Technologies/Galadril/actions/runs/52126493027)
reported a manifest inheritance failure for the detached Differential
Dataflow workspace. Its Cargo manifest now inherits the pinned workspace
lint settings and retains the stricter unsafe-code prohibition. The
[remote rerun](https://app.buildbuddy.io/invocation/a8cd95c0-d94d-4392-b99b-8ded1596d3a7)
passed the [isolated comparison](policy-fix.jsonl) at e1045e0c9.

## Graph and temporal reference controls

The [larger reference run](https://app.buildbuddy.io/invocation/0435b177-488c-4d03-80c8-1a4bb7275229)
passed [six targets](large-smoke.jsonl). All five published graph500-23
outputs matched at all 4,610,222 vertices over 129,333,677 edges. Isolated
SciPy algorithm times in seconds were 20.786 for BFS, 55.125 for CDLP,
2,542.854 for local clustering, 20.608 for PageRank and 16.974 for weak
components. The entire graph control took 2,736.019 s. Weighted SSSP uses
the separate weighted references documented in the main ledger. No
provenance, rights or temporal guarantee follows from these controls.

The [stricter temporal comparison](https://app.buildbuddy.io/invocation/2ed9a4ca-708e-4d3d-ba0f-6a1858fb931d)
resolved every TGB result from the **actual returned revision** and checked
its clocks and payload. Swapping two same-time heads can no longer pass by
echoing the expected ordinal. The two journal children took 2.666 s and
26.888 s on POLECAT and GitHub. All five TGB targets passed within an
[optimized invocation](followups.jsonl) that also had one failed Madrid
fixture. The individual partitions are independent. There is no prediction
score or simultaneous global activation claim.

## Madrid

The same invocation produced 840 segment pairs at scale 1. Each of three
delivery contracts crossed four changes and seven nominal rates, with
five pairs in each execution order. The table shows the range across
twelve cells of the median of ten paired candidate / full ratios. The
timers include reconciliation, dependency expansion and output files.
They exclude the SPARQL index, end-user authorization and database commit.

| Nominal rate | Metric | Lowest cell | Highest cell |
| --- | --- | ---: | ---: |
| 0% | CPU | 0.00879 | 0.01195 |
| 1% | Wall | 0.01709 | 0.15177 |
| 5% | Wall | 0.01725 | 0.15641 |
| 25% | Wall | 0.01823 | 0.16788 |
| 50% | Wall | 0.01835 | 0.93864 |
| 75% | Wall | 0.01748 | 0.90493 |
| 100% | Wall | 0.01924 | 0.94357 |

All 120 unchanged candidates reported zero write calls and bytes. All
nominal 1% cells and the three 5% modification cells required a one-key
supplement. At scale 1, one key out of 5 or 13 is a materially larger
change. Retain the realized fractions and mixed-case flags. These cells
cannot qualify exact 1% or 5% updates. A test fixture lacked the fixed
AGENCY rows and failed. The corrected [two-cut run](https://app.buildbuddy.io/invocation/c1a7c906-407d-478f-b312-f724ca3f52a6)
passed [all eleven targets](two-cut.jsonl). The new oracle checks the
intermediate upsert state before the complete checkpoint and checks
the final state separately outside the measured operation. The Rust
journal verifies the final row projection of three tables for 252
histories across scales 1, 10 and 100. Only three scale 1 segment cases
were repeated after the measurement change. Keep those observations separate.

The [optimized scale 10 trial](https://app.buildbuddy.io/invocation/2c579441-39b6-4994-aaaf-c7d6a6e0df84)
passed [all 15 targets](madrid-balanced.jsonl) at 00568dfdf. The 840
pairs used the original timing boundary, including the reference checks
in admission. Each of the 84 cells compares ten repetitions of the same
history, five in each order. The range is over twelve cell medians at
each nominal rate, using candidate divided by full for every pair.

| Nominal rate | Metric | Lowest cell | Highest cell |
| --- | --- | ---: | ---: |
| 0% | CPU | 0.00964 | 0.01240 |
| 1% | Wall | 0.01071 | 0.12855 |
| 5% | Wall | 0.01051 | 0.12852 |
| 25% | Wall | 0.01041 | 0.97287 |
| 50% | Wall | 0.01023 | 1.00018 |
| 75% | Wall | 0.01055 | 1.01425 |
| 100% | Wall | 0.01039 | 1.02394 |

All 120 unchanged candidates reported zero write calls and bytes.
No key was supplemented. The nominal 1% condition changed one of 50
or 130 keys. Mixed edits with one key are degenerate. The nominal 5%
condition changed three of 50 or seven of 130. Deletions missed the
1.5× wall time objective at nominal 25% for explicit (0.95033), implicit
(0.96585) and partial (0.97287) feeds. The implicit deletion median
already exceeded parity at 50%. All 75% and 100% cell medians were below
the 1.25 cost ceiling. A future strategy should estimate the affected
segment bytes after expansion and select a rebuild near parity. These
trials do not measure SPARQL index updates or certified publication.

The [first six scale 100 cells](https://app.buildbuddy.io/invocation/dd052470-3b35-4cf1-a907-557b335f5ee5)
passed [as recorded](hundred-first.jsonl). These included JSON, rotation
4, 1% creation, 100% deletion, 25% mixed edits and 5% modification. The
[remaining scale 100 cells](https://app.buildbuddy.io/invocation/03d98183-90b7-4e2d-b736-3fbef9fb58e5)
passed [31 of 31 targets](hundred.jsonl). Both optimized runs used
46ca52791. These 37 targets plus the [earlier CSV base](madrid-rows.jsonl)
at 5f346576f give 38 separate graph evaluations. Each checked 86 mapping
rules and ran 12 simple and 18 complex SELECTs, for 1,140 evaluations.
Across the 37 new targets, process CPU ranged from 48.707 to 5,968.206 s,
peak RSS from 1,208,360 to 7,440,756 KiB and materialized size from
160,360,699 to 7,879,142,470 bytes. Keep worker elapsed time and process
CPU separate.

The 28 CSV successors covered creation, modification, deletion and mixed
edits at seven rates. Each exercised all three delivery checks. The rates
were exact on 500 calendar keys or 1,300 route keys. All four unchanged
graphs matched both the CSV rule commitment and its answer digest. The
six nonzero modification graphs changed the rule commitment but kept
the same answer digest. Query answers alone cannot check those edits.
Full creation returned 68,549,634 bindings and full deletion 300,297.
These are complete recomputations with separate delivery checks. They
do not establish incremental speed, or cross every distribution with
every edit.

All ten base profiles returned 40,343,604 bindings each, with identical
per-query counts. JSON, XML, controlled MongoDB and live rotations 0, 1
and 4 matched the CSV answer digest. SQL and live rotations 2 and 3
each returned a different digest. Retain all four distinct sets of
answers as separate commitments. Mapping order can affect the aggregate
rule commitment. The source-level audit below covers smaller scales only.

The [source audit](https://app.buildbuddy.io/invocation/e228e540-9065-4763-a9fd-efef9feff05d)
found the same 86 mapping rules, source keys and row multiplicities.
The [per-column counts](source-proofs.jsonl) distinguish MySQL
`DECIMAL(18,15)` saturation from differences in spelling. Of six mapped
columns across SHAPES, STOPS and STOP_TIMES, 173,341 values saturated
at scale 1 and 1,797,873 at scale 10. Another 7,167 and 7,207 differences
respectively were lexical only. Of the saturated values, 173,337 and
1,797,866 also differed as binary64. These are overlapping counts.
Preserve the distinct native commitments. Wider numeric storage would
need a separately declared profile with the original retained as control.

## IncRML

The [certified cohort run](https://app.buildbuddy.io/invocation/4e45ecf8-e44d-4334-9061-0cfa798b1136)
passed [three targets](certify.jsonl). Sixteen keys selected from the first
edition were tracked at every cut. BlueBike had 1,440 versions, 23,040
present occurrences and 46 transitions changing the logical result. NMBS
had seven versions, 109 occurrences and four logical changes. The raw series
and the selected GOL cohort have different denominators. The [restart
run](restart.jsonl) subsequently read back every emitted fixed-policy image
and delta stream on the two full source projections, in addition to the
adaptive path. A file readback does not establish process crash recovery.

The [weather replay](https://app.buildbuddy.io/invocation/32cbac64-82ba-42f2-b6fd-5b0708d6aca6)
passed [both targets](weather-fixed.jsonl). The [traffic replay](https://app.buildbuddy.io/invocation/d7da1dc3-cb04-4e3e-9ed8-cd3fdfe4b36e)
passed [seven targets out of eight](traffic-complete.jsonl). Both complete
CHANGE series passed all per-version comparisons for the selected fields.
The table reports update wall and CPU time after initialization, cumulative
logical bytes including the initial image, process writes during updates
and the inclusive time including acquisition and verification. The explicit
mode includes generation of changes from snapshots.

| Series | Method | Wall s | CPU s | Retained B | Process write B | Inclusive s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| KMI 144 | Full | 178.620 | 150.613 | 5,706,996,336 | 5,667,958,784 | 1,151.716 |
| KMI | Implicit | 81.502 | 81.267 | 39,643,216 | 606,208 | 1,055.151 |
| KMI | Explicit | 21.772 | 21.574 | 39,643,216 | 606,208 | 994.988 |
| KMI | Adaptive | 82.420 | 82.186 | 39,643,216 | 606,208 | 1,055.658 |
| VVC 28,761 | Full | 78.885 | 54.043 | 2,203,063,839 | 2,320,760,832 | 1,160.790 |
| VVC | Implicit | 26.619 | 10.555 | 13,983,351 | 131,706,880 | 1,108.525 |
| VVC | Explicit | 22.073 | 5.992 | 13,983,351 | 131,706,880 | 1,103.978 |
| VVC | Adaptive | 28.158 | 11.884 | 13,983,351 | 131,706,880 | 1,110.064 |

Peak process RSS reached 819,504 and 2,413,700 KiB respectively, shared
across methods. These are single runs. The ALL pairing in the traffic
invocation failed because the expected directory contained zero matched
timestamps. The [prior paired attempts](https://app.buildbuddy.io/invocation/fc51ae0f-ffaa-4a7a-a223-9dfd528d2989)
also recorded [a weather HTTP 500 and the same traffic layout failure](balanced-large.jsonl).
[Prefix probes](https://app.buildbuddy.io/invocation/73216ebb-4084-40d8-a6c9-022e35b711cf)
found [metrics at the beginning of both ALL archives](archive-probe.jsonl).
This alone proves nothing about the remaining members. Do not equate the
projected source replay with independent reproduction of the published
RML engine or with a comparison of both complete carriers.

The [weather follow-up](https://app.buildbuddy.io/invocation/835d47cb-f6a7-46b7-b0ab-b575c4b31576)
passed [four out of five targets](weather-replay.jsonl). KMI ALL also
had zero matched source or mapping positions in the expected directory.

The [optimized archive inspection](https://app.buildbuddy.io/invocation/57cb4488-7758-4721-9994-edda814daef5)
verified both complete ALL archives. The [fixture test](archive-agreement.jsonl)
passed, while both real agreement checks failed with zero source and zero
mapping positions. Each archive exposed metadata, five run metrics files,
aggregate, statistics and summary CSV files and a nested output ZIP.
The inventory did not inspect that ZIP as source data. The matching
layouts recorded under `source_test` belong to synthetic fixtures.
Independent comparison requires a separately identified input archive
with ordered timestamp labels and matching source and mapping bodies.

The same [source audit](source-proofs.jsonl) verified a fixed 16-board
cohort from 1,563 first-edition boards on VVC CHANGE. The GOL comparison
covered all 28,761 editions, 460,176 checked occurrences, 28,760 revisions
and seven transitions changing logical membership. The complementary KMI
cohort **failed** after verifying all 144 source files. The first release
had fewer than 16 distinct station keys under the latest-per-station
projection. Keep that threshold and the failed attempt. A future study
could predeclare a smaller cohort or a different key. The 144-release
weather source comparison remains separate from GOL certification.

## SNB Interactive

The [extended SF10 trial](https://app.buildbuddy.io/invocation/c55e1a54-75d2-4df5-99ef-64b10e86d6bd)
passed the input test and [failed coverage](interactive-ten.jsonl) in
4,256.027 s. Use the optimized flags with `--test_timeout=18000` and
`--remote_timeout=19000s`. After verifying 23 artifacts and compiling
293 sources, the loader reached the foreign keys in 578.74 s. PostgreSQL
used a 128 MB work memory setting. Generation of the validation parameters
exceeded its 3,600 s budget with 34,506,653,696 bytes still available.
The last observed operation name was `LdbcQuery13`. That observation does
not identify the cause. A future study should capture per-operation plans
and temporary file usage for this phase before changing either budget.
No SF10 validation, mix coverage or timing result is available. The
[SF1 timing failure](README.md#social-network-benchmark) still stands.

## SNB business intelligence

The [power run](https://app.buildbuddy.io/invocation/a952e25d-8216-4fd8-b312-5cb120a13600)
completed SF1 and SF10 in an invocation with other failures.
See the [executed targets](partition.jsonl). It includes two failed
source replays, and other Madrid targets failed analysis before execution
due to a test-only dependency. The later Madrid run is reported separately.
The [extended run](https://app.buildbuddy.io/invocation/ae64aad2-ce96-49cd-80cf-d764d1d0c9fa)
passed [five targets out of six](answer-check.jsonl). The separate
reference control matched all 840 ordered SF10 answers with the published
Umbra parameters on day one. Only 445 of the generated parameter rows
matched the archived input at the same ordinal. Do not assign those
answer checks to other inputs or later days.

| Scale | Throughput days | Throughput s | Reads including power | Insert rows | Delete requests | Duration gate |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| SF1 | 32 | 816.665 | 27,720 | 2,495,466 | 35,904 | Failed, input exhausted |
| SF10 | 17 | 3,753.835 | 15,120 | 11,035,370 | 145,037 | Passed |

Both counts include one additional power batch for edits and reads. Delete
requests precede cascade expansion. Each batch executed 28 variants with
30 parameters each. There were zero read errors. SF10 had reached
3,518.677 s after 16 throughput days and crossed the 3,605 s target on
the next day. SF1 exhausted its entire archive before the target.
These sequential DuckDB controls include capture and integrity checks.
They establish neither an audited throughput score nor concurrent ACID
behavior. See the [BI workload and differences](../../snb/bi/README.md).
