# LongMemEval M · Frozen-profile feasibility and streaming protocol

This is a shape audit of the cleaned M release and a proposal for a separate
experiment. No retrieval score, variance estimate, speedup or acceptance claim
follows from a capacity check. The S-only pilot freeze does not register a new
M model. Keep the existing primary comparison in [the registered protocol](../../../ESKG.md) unchanged.

## Limits in execution order

The [frozen S worker](../worker.rs) reads n, the number of sessions, and requires 1 ≤ n ≤ 128 before building
a single document. For n sessions, T retained token occurrences and D = 1024
coordinates, the [native index](../../../../platform/eskg/associative/src/domain/index.rs) requires

    n(D + 1) + T ≤ 150000.

This counts every retained token occurrence. Even with T = 0, n must be at most
146. At 147 the lower bound is 150675. At 128 only 18800 tokens remain.
Both tests apply to the entire history. Compressing the input file, lowering
RSS, faster arithmetic, truncating zero vector coordinates or streaming the
JSON cannot change either guard. The worker emits no latest-five, BM25,
dense, seed-only or walk list until the shared index has succeeded. The
first refusal is the worker session guard. The index obstruction is a second
independent counterfactual, never an observed index call on a refused case.

The [S aggregate audit](../audit.txt) covers 500 histories with 38–62 sessions. Its [full run](../full.txt)
reports 470 answerable, 30 abstention and zero worker failures. The S-only
hash-vector arm is an exploratory dense proxy. Preserve the retrieval-only
scope, supplied order and distinction from trained embeddings and dated
forecasting. Shared S/M questions are repeated observations.

## Acquisition and verification

Read only the pinned public object in the registered protocol. A trusted
local coordinator streams its uncompressed bytes, enforces the declared
maximum length, updates SHA-256 and frames a single top-level array of
objects across arbitrary chunk boundaries. Require exact array completion,
500 rows, strict schema, aligned dates, sessions and IDs, and a nonempty
resolvable evidence set for each answerable row. Audit ambiguous duplicate
IDs, chronology, empty sessions and abstention counts separately. Keep every
original position. A duplicate label mapping to different occurrences needs
an explicit disposition before scoring. Never select a convenient occurrence.

The preflight uses 256 KiB chunks, a 64 MiB history framing limit, strict
Pydantic models, no disk-backed corpus, disabled core dumps and no external
scoring. The replay wrapper prints the report only on successful transport
and verification. A truncated response aborts the packaged replay.
Discard results on any stream, schema, size, count or digest error. The
synthetic framing check varies boundaries across escapes, embedded braces
and UTF-8. Coordinator memory also includes the parsed history, temporary
objects and aggregate counters. No claim about OS paging follows.

For later scoring without a stored corpus, use a separately authorized,
pinned stream. Validate the full digest again and quarantine all aggregates
until it matches. If verification must precede any worker input, authenticate
bounded chunks against a private ordered digest manifest from an independently
verified pass, or withhold the run. A matching length alone is insufficient.
Do not place signed redirects, private paths or annotation material in logs.
Keep the coordinator and worker separate, close inherited descriptors and
deny grader, network, writes and subprocess access. Test denial against a
private coordinator-owned canary when no source file exists, and verify
that raw stream descriptors cannot be inherited. A canary test is weaker
than the frozen S source-file denial test and must be reported separately.
Send only opaque ordinal order, normalized turn text and question. Repeat
the predeclared eight pilot positions after annotation scrambling. Require
identical sanitized bytes and worker results. Keep rankings in memory only.

## Comparisons when the frozen profile cannot fit

1. Preserve the original guards. Report the full history count, guard
   refusals, coverage and first failure reason. If failure accounting is
   applied, distinguish implied zero credit on answerable cases from an
   observed quality score. No superiority or tie inference is possible
   from common refusal. A shape check is not a recorded execution.
2. A new exploratory full-history profile may retain exact scoring behavior
   with a separately specified bounded streaming algorithm. This changes
   the working-set contract of the S worker. Never call it a successful
   frozen-profile run. Freeze the new limits, code, tests, timeout and
   resource accounting before M scoring. Repeat both S and M with this
   same new profile. Validate equality against the original on fitting S
   histories, synthetic edge cases and different block sizes.
3. Compute global term counts and document frequencies by exact terms,
   before signed FNV hashing. Keep original Rust tokenization, sorted
   reductions, smoothed IDF, unit normalization, per-coordinate hypot,
   global BM25 lengths and distinct query terms. Stream bounded source
   blocks against every target session, retaining the best three positive
   dot products per source with supplied ordinal tie order. No self-neighbors.
   Use global rankings and one global seed-only and walk solve. Independent
   shard IDF, shard top-five voting and independent PageRank are different
   algorithms. A per-block bound alone does not satisfy the old total
   per-history cap. Account for all retained vocabulary, vectors, links,
   rankings, repeated input, coordinator memory and work. Fail closed on
   any unsupported session, global table or exhausted budget.
4. Preserve restart .15, empirical tolerance 1e-11, up to 200 updates with
   a final residual check at step 200, no approximation, 25000 items and 5000000
   work units. For one selector, two hit channels and at most 3n arcs,
   D2 recall consumes at most 6n+3 input items and 201·4n residual work
   units. The O(n²D) neighbor work is extra. These upper bounds do not
   prove convergence, runtime safety or index feasibility.
5. A reduced-dimensional proxy would require D ≤ floor((150000−T)/n)−1
   even without the session guard. It cannot repair the session guard,
   and no positive dimension works when T+2n exceeds 150000. Treat any
   such alternative, recency window, lexical-only stream or independent
   latest-five arm as a different prespecified experiment. No selective
   fallback, silent truncation, threshold changes or favorable subset.
6. Retain all answerable histories and zero failed predictions according
   to the declared failure policy. Exclude abstentions from retrieval
   metrics only. Report session Recall@5, all-support success, MRR@5,
   binary nDCG@5, failures, coverage and resource tails. Keep the analyst
   blind to individual records and labels. Do not tune on S or M.

## Verified aggregate outcome

The stream matched the pinned digest and length. Every M history exceeds
both independent bounds. Thus the original worker has zero possible
ranking coverage. No retrieval was attempted. At n = 490 the stated
global D2 input and residual bounds are 2943 and 393960 respectively.
The supplied sequence is day-ordered but not consistently timestamp-ordered.
Use the supplied ordinal for the frozen-order comparison. Never infer
availability at question time from this order. A dated sensitivity analysis
needs its own eligibility and missing-evidence policy.

See the [verified aggregate](aggregate.txt). The local preflight used Python
3.13, Pydantic v2 and a streaming HTTPS coordinator. The original parser
and launcher SHA-256 digests were
`e76442a2af627b78249a6fb65f72b9c494037dc7df0f60d4f00e94949b953a25`
and `940713b3ed9386e8f7a9e4c1f6f4e8b07e888d906ddc3a37acaa21c80fa032a0`, respectively.
The packaged replay separates HTTPS transport from the stdin parser,
strictly checks JSON whitespace and emits no intermediate counts.
Synthetic checks cover this packaging. The original aggregate has not
been regenerated with a second full corpus transfer. Elapsed time
includes the original network transfer and is unsuitable for comparisons
of model or parser performance.

## Replay

Run from this directory using Bash, uv, the repository Python environment
with Pydantic v2, and sha256sum or shasum. Set PYTHON to an absolute
interpreter path for a separate virtual environment. Both commands verify
the [local manifest](replay.sha256) before proceeding. Use a trusted checkout.
The synthetic tests require no network or private input. The second command
uses curl to read the entire pinned release once. Use it only in an
authorized private environment. Do not enable shell tracing or redirects
that capture transport diagnostics.

```sh
./run.sh test
./run.sh stream
```

The BuildBuddy synthetic target is
`//benchmarks/science/eskg/m-preflight:test_preflight`.
The corpus stream stays outside CI and the checkout.
