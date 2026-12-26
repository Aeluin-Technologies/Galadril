# Exact bounded session retrieval, review draft 2

Decision requested before implementation. This is a new exploratory execution
profile. Preserve benchmarks/science/eskg/{frozen.md,worker.rs,measure.py}
and their replay hash list and denominators unchanged. Original S rejects
more than 128 sessions before ingestion. The original Index rejects
1025n + sum(lengths) > 150000. Record these refusals separately on M.
The new profile changes how admitted work is partitioned. It cannot change
those outcomes retroactively. No benchmark-specific tuning, corpus export,
new authorization, service endpoint, reader or superiority claim.

## Scope and trust

* One authenticated, complete operation-specific selection S, one ordered
  history and exact query. The host independently verifies all participating
  records, query, feature, statistics, neighborhood derivation and controls,
  including rivals, empty selectors, comparisons with rejected neighbors and
  output uses. Refuse unavailable authority. No cross-history DF, shared ANN,
  retrieval cache or per-block authorization. Excluded proposals consume
  no visible work. Neither signed integer selection nor this benchmark
  verifies arbitrary graph mappings. In particular eskg-native-int-v1 has no
  grant for these derived float weights. Restrict execution to the isolated,
  authorized evaluation fixture. Any other deployment needs a reviewed
  authenticated derivation contract and live effect fence.
* Grader alone validates the pinned source digest and alignment, strips
  IDs, answers, flags, dates and categories and supplies release-order
  whitespace-normalized contents plus the question. Preserve duplicate
  occurrences. Chronology here means ordinal, not timestamp. Only an opaque
  position and the submitted text enter a worker. Launch a fresh worker
  with stdin only, closed inherited descriptors and unchanged sandbox
  denying source reads, writes, network, fork and exec. Demand PermissionDenied
  on the actual source before consuming stdin. No raw text, results, ordinal
  lists, vectors, token keys or study labels in logs. The grader alone may
  receive five ordinal lines after all stages succeed and the admission
  check is still valid. No partial output on any failure.
* Proposed synchronous native extension within eskg_associative. A caller
  supplies an immutable, replayable stream of canonical occurrence-keyed
  token groups through a narrow port. One sealed source handle pins count,
  order, partition and exact bytes for all passes. Keep text normalization
  and signed hash feature profile in the benchmark adapter. The library owns
  checked global statistics, a reusable tile, exact similarity reduction,
  raw lexical and distance hits and construction of one coherent walk input.
  Share checked BM25 and Euclidean scalar helpers with the existing Index,
  guarded by characterization tests. No alternate PageRank implementation.
  No graph or token type duplication. The owner is trusted to provide pure,
  pinned feature generation. No caller-supplied partial DF or local seeds.

## Bounded representation and phases

1. Hold at most one immutable sanitized history frame in the isolated
   worker, indexed by checked ordinal ranges. No duplicated joined corpus,
   tokenized history, dense matrix, session vectors for a second graph or
   cloned snapshots. The backing byte store is the replay source, outside
   the logical index with its own finite quota. Proposed limits are 16 MiB
   per normalized history including framing and query and 1 MiB per line
   including Unicode lowercase scratch. Enforce at read time before unbounded
   line allocation or case expansion. Preserve Rust whole-string to_lowercase
   semantics, then split on non-alphanumerics and retain 2–64 UTF-8 bytes.
   Use bounded, checked storage for expansion. The query stays unread until
   the history graph and global DF are sealed. The grader also bounds the
   payload before launch. The coordinator must approve byte limits before
   any held-out scoring. A declared streaming variant can replay exactly
   the same sanitized bytes from a trusted source instead, see below.
2. Count n and assign one Ref per session. Use zero-based decimal ordinals
   with width max(3, digits(n−1)) so lexical and numeric order coincide.
   Never concatenate local block indices. Frozen S therefore has identical
   keys. Geometry is global and integer checked. Preflight reserve one D2
   snapshot, one selector, two channels, at most n lexical and n distance
   hits, at most 3n directed links. Require 6n+3 ≤ 25000 and
   201×4n ≤ 5000000 for each cold walk. These worst-case gates allow
   n=4166 and reject 4167. Also reserve the checked upper triangle pair
   count n(n−1)/2, feature evaluations and token passes under the elapsed
   and cumulative host budgets. No one block can reset a global counter.
3. Stream sessions in order. Count each term once per document with a
   BTreeMap keyed by the complete Rust Key and a last-seen ordinal, or a
   per-document sorted frequency map. Accumulate checked u32 token counts
   and DF, including zero-length documents in n. Freeze global vocabulary
   V, total T, maximum per-document length L and mean f64(T)/f64(n).
   Reject overflow, excess keys or an original indivisible document over
   150000−1025 tokens. Fail before any ranking if the vocabulary plus
   required scratch is too large. No DF on FNV buckets.
4. Logical index budget C=150000 covers the resident global map (one item
   per distinct key), one streaming document (charge every token even when
   combined into one count), and each retained vector plus its document
   (1025 items). It also covers query scratch at scoring. Reserve before
   allocating. During graph construction choose B=min(127,
   floor((C−V−L)/1025)−1), checked for underflow. Require B≥1. Retain up
   to B source vectors plus a single comparison vector, never more than 128
   active documents. With V=0 and L=0 the bound is still 127+1. A smaller
   fixed B is permitted for equality trials. At query time require
   V+L+Q+2×1025≤C, Q being the number of query tokens. No postings retained
   for the full history. Track actual high-water counters, input bytes,
   unique terms, block count and work totals privately. These are logical
   item counts, distinct from allocator bytes and peak RSS. Record worker
   RSS and actual byte maxima separately. Admit no unbounded fallback.
5. For each increasing source tile [a,b), construct its vectors in ordinal
   order from the frozen DF. Process its internal upper triangle. Then
   stream each j≥b once for this tile, constructing its vector and comparing
   against each i in [a,b). For each unordered pair use the exact f64 dot
   product summed in coordinate order 0..1023, keeping positive scores only.
   Insert both directions into independent fixed-capacity top-three rows
   under descending total_cmp and global Ref ties. Exclude only the same
   occurrence. This evaluates every pair exactly once and produces the
   directed neighbor relation, which need not be symmetric. Never store
   n² edges. Materialize only each row's own final ordered links with
   ordinal 0..2, source as evidence, channel Similarity and unmodified
   dot as weight. Drain row scratch into one link set without duplicating
   a graph. No query-dependent extraction.
6. Read the bounded query. Form TF maps for query and each replayed document
   by exact Key. Compute the same 1024 signed FNV-1a hash coordinates as
   worker.rs, in Key order, with hash offset 14695981039346656037 and
   wrapping multiplier 1099511628211. Add sign × (1+ln(tf)) ×
   (1+ln((1+n)/(1+df))) per term, including query-only terms with df=0.
   Normalize by the original coordinate-order squared sum and sqrt only
   when positive. Keep zero vectors. Euclidean distances use the same
   ordered hypot loop. Compute BM25 only for matched distinct query terms,
   in ascending Key order per document with k1=1.2 and b=.75. Reuse
   Index's exact arithmetic order and ln_1p, global n, df and mean length.
   No hits on empty or entirely tokenless corpora. Preserve dense hits
   for all sessions. No changed parenthesization, parallel reductions,
   approximate neighbors, fast-math, quantization or local normalization.
7. Sort hit lists globally, descending lexical and ascending distance with
   global Ref ties. Pass both full lists to the existing native recall
   with coefficient 1, reciprocal offset 1 and cap 10 per channel. Invoke
   the two cold walks separately, first empty arcs then the one global
   link set. Same restart .15, empirical tolerance 1e−11, limit 200,
   coefficients all 1, 25000 items and 5000000 work units per arm,
   no approximation. Preserve every competitor for charging and provenance.
   Drop each result after private staging. Require empirical termination.
   Return latest ordinal first, lexical, distance, no-link and linked lists,
   each at most five. Filter nonpositive mass only in the two walk outputs.

## Why this is equivalent where defined

Every key's DF is the sum of its distinct-document indicators on disjoint
sessions. TF, length and order are identical at replay. Per-document BM25
receives the same summands in the original sorted query order despite the
changed outer loop. Each coordinate and distance uses the original reduction
order. Finite products commute when computing the reverse dot. Comparing a
pair once therefore supplies both directed candidate lists. Top-three by a
fixed total order composes by union followed by top-three, including exact
ties. Row order is finalized globally. Identical sorted hits and arcs imply
the same seeds and cold residual tests in the same native kernel. Bit-level
claims require the same binary64 toolchain, math runtime and target. No
cross-machine equality follows. An independent dense oracle is still needed.

## Costs, streaming and security

Let p=ceil(n/B), D=1024, L_i be retained token counts, U_i distinct counts,
and m≤3n. Source construction plus suffix rereads form at most pn vector
evaluations before the scoring pass. DF, graph and scoring together parse
each session at most p+2 times. Tree work is bounded by O((p+2)T log(V+2))
plus query processing, vector work O((p+1)(T+nD)), similarity kernel
n(n−1)D/2 coordinate products, constant-size per-row selection, O(n log n)
hit ordering, and O((t+1)(n+m)) iteration per arm plus native preparation
and witness construction. No speed claim. Account for all repeats and
both arms, wall deadline 30 s per history including launch as frozen,
cancellation before each bounded phase, tile, replay, pair batch, iteration
and final handoff. Measure separately preflight, statistics, token replay,
vectors, dot products, retrieval, CPU, peak RSS and end-to-end wall time.
Timeout, quota failure and nonconvergence are explicit failures with zero
retrieval credit. An unavailable sandbox or denial-test mismatch aborts
the run and cannot be masked as ordinary failure.

No disk spill in this profile. A replay source using repeated stdin must
bind every pass to the same sanitized immutable bytes and ordinal roster,
verify completeness before use, preserve the query boundary and enforce
cumulative byte and time limits. It trades a resident frame for repeated
O(p × input bytes) transfer. A one-way source without repeatability must
refuse. Materializing vectors after DF to an authorized spool could reduce
re-tokenization, but requires a separate storage profile with isolated
per-operation quotas, authenticated immutable chunk order, confidentiality,
no broader reuse, owner-controlled lifecycle, atomic revocation and cleanup
on crash or uncertain completion. The current sandbox forbids worker writes.
No temporary-file exception, writable descriptor or hidden mmap is proposed.

The host owns the original cut and serializes private acceptance against
every revocation. A revoked control or losing competitor cancels all stages.
Discard the entire frame, DF, neighbors, staged lists and outstanding work.
Never resume or expose partial ranks under a different authority. Retry only
after reconciliation of the scoped journal under fresh admission, with no
quota reset, duplicate handoff, hidden shared state or cache reuse. A new
worker does not by itself establish these host properties.

## Gates before scientific use

1. Independent review of semantics, cost and scope. Freeze the reviewed
   exploratory profile, byte caps and machine/toolchain pins before M scoring.
   Run a private aggregate-only preflight on sanitized inputs to count
   unsupported histories without looking at labels or changing thresholds.
2. Differential tests before implementation. Compare against fitting
   monolithic inputs at B=1,2,7,127 and boundary layouts. Check exact
   DF, raw signal bits, ties, global arcs, both finite walks including
   step, residual, scores, influence and explanation, and final output bytes.
   Include FNV collisions, Unicode casing, zero and identical vectors,
   duplicate occurrences, late winning neighbors, empty query, all-zero
   corpus, nonfinite features, cancellation, malicious replay, one item
   over each cap and orphaned or duplicated ordinals. For n>128 use a
   separate small synthetic enumerator without changing native caps.
3. Repeat all fitting S histories against unchanged worker bytes with
   identical payloads, compare inside the private grader and release only
   aggregate equality and counts. Require zero disagreements. Retain pilot
   label scrambling and source-denial probes. Keep all 500 M histories
   and 30 abstention rules per release validation, not an outcome-selected
   subset. Preserve pilot/full denominators, all failures and run digests.
   A failed equality gate blocks use. M is repeated-question scale evidence,
   not an independent trial or a replacement for the frozen S result.

## Review decisions and stricter preflight gates

The M aggregate preflight verified 500 histories with 460–490 sessions,
237655 sessions in total and 5126162–5863534 raw object bytes per history.
Every history fails both frozen caps independently. At n=490 the sparse
preflight needs at most 2943 items and 393960 residual units per arm.
Preflight alone supplies no actual token count, vocabulary, time or RSS bound.

* Additional operation ceilings proposed before scoring, separate from the
  existing D2 ceilings and checked with integer arithmetic. Bound pair work
  to 2^27 coordinate products (therefore n≤512), count at most 32 token
  passes including DF and scoring, 2^28 bytes of cumulative replay input
  and 2^25 token occurrences cumulatively across passes. Reserve the first
  DF pass before reading and debit actual work while scanning. For a known
  B, p=ceil(n/B), reserve (p+2)×history bytes and (p+2)×T plus the query
  once, reserving remaining capacity before query read. A smaller requested
  B must also fit. The B=1 replay gate uses small synthetic histories where
  p+2≤32. Larger S tests use only legal tile sizes. Check authorization and
  cancellation before allocation. No Vec<Key> retained alongside a TF map.
  Consume token events directly. Preserve a bounded one-term scratch slot
  and single-copy DF, TF and query maps. Charge transient entries before
  insertion and release a document's TF map before processing another.
* For file-backed S or M require the real source permission probe and
  verified digest before dispatch. For a streaming-only acquisition there
  is no actual file to probe. A distinct, explicitly approved streaming
  profile would need trusted first-pass per-position frame digests checked
  against the complete release SHA-256, exact byte length and 500 frames.
  Verify each raw frame against its prior commitment before worker dispatch
  in pass two. Check the entire second stream again, retain private outputs
  until full verification, and discard everything on failure. Close every
  source descriptor and test descriptor noninheritance, network, writes,
  and denial on a protected grader canary. This evidence is weaker than an
  actual file probe. Do not silently substitute it. In the absence of that
  approval require the file-backed profile or withhold scoring.
* Match the original wire exactly. Normalize each turn using Python
  `" ".join(turn.content.split())`, then join normalized turns with one
  space even for empty turns. Preserve whole-line lowercase contextual
  mappings such as Greek final sigma. Store only session lines in the
  replay frame. Query bytes may be prefetched in bounded transport buffers
  but never interpreted, tokenized or included in the replay source until
  the graph is sealed. Charge all input bytes, including punctuation-only
  sessions. Check the combined frame-plus-query cap before scoring.
* The 201 residual evaluations exclude one additional linear trace
  reconstruction for a passing positive step. Reserve up to another 4n
  touches per arm in the outer work plan. No increase to the native
  residual quota. Failure before source-denial confirmation, including an
  early timeout, is a failed isolation gate. Only a confirmed sandboxed
  execution that then fails may be scored as an ordinary zero.
* Freeze the original S worker and original core and associative trees
  together before helper extraction. Rebuild the old reference with its
  original dependency versions and the same compiler outside the new
  scratch namespace. The tiny exhaustive test oracle cannot reuse newly
  shared scoring helpers. Compare raw bit patterns on n=129 and larger
  synthetic cases with legal B=7,127, including cross-tile winning ties.
  Directly test the pair reducer on 129 vectors at B=1,2 without replaying
  a history. The full operator must reject those schedules under the pass
  budget. Compare complete S result bytes on unchanged payloads.
