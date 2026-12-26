# ESKG memory research and integration audit

This is a source audit and a research synthesis. It freezes the comparison
baseline before changes. No timings, accuracy figures or production assurance
are inferred from source inspection. See the [design](eskg-memory.md) for
the proposed contracts.

## Reproduction boundary

| Source | Revision | What the revision identifies |
| --- | --- | --- |
| Galadril | `a2be7bb046064c86040136b83f96c89c55a11af2` | Merged knowledge and evidence hosts including the scientific worker partition change |
| [GOL](https://github.com/Aeluin-Technologies/GOL/tree/aebe92f9320ba064c392c303b94651576a4e4e52) | `aebe92f9320ba064c392c303b94651576a4e4e52` | Rust semantic authority selected by Cargo.toml:29, v0.3.0. Some architecture links still describe earlier releases |
| [LI-ESKG](https://github.com/Aeluin-Technologies/LI-ESKG/tree/99571d2924f2a53bea10c78b09edab238535ff10) | `99571d2924f2a53bea10c78b09edab238535ff10` | Licorne 0.2.0 from uv.lock, including PyO3 scheduler and native solver |
| [HippoRAG](https://github.com/OSU-NLP-Group/HippoRAG/tree/d5c8329422e0a0b834a15874545cb6a74b4f9b26) | `d5c8329422e0a0b834a15874545cb6a74b4f9b26` | Upstream reference recorded in third_party/hipporag/PROVENANCE.json. The extracted differential kernel and the Scribe adapter have different boundaries |

Paths below are relative to the indicated revision. The audit follows the
host calls. A library capability does not establish that the host uses it.

### Semantics, storage and permissions

* Registry publishes through `platform/registry/src/application/gol/service.rs:538`
  and checks bindings in `gol/bindings.rs:124`. Reuse the compiled generation,
  CAS activation and exact dependencies. Authority to list a symbol cannot
  stand in for access to an instance. A tenant can contain multiple different
  owners, workspaces, installations and approved purposes.
* [ESKG v1](eskg.md) uses directed structural endpoint pairs. GOL business
  relations already have role bindings. Reifying a business fact as several
  unrelated AGE edges would lose role identity, occurrence, simultaneous
  validity and the ability to retract exactly one assertion. A projection
  can address the same fact by reference without copying its payload.
* Under `services/gateway/src/application/usecases/gol/instances/knowledge/`,
  `live.rs:41,93,154` admits and rechecks, `solve.rs:52,101` constructs and
  executes on a complete observation partition, and `custody.rs:134,208`
  binds history. The [existing protocol](gol-knowledge.md) limits contiguous
  revisions to 16. Refusal to disclose a complete partition differs from a
  conclusion with no supporting or opposing evidence. Extending retention
  needs verifiable checkpoints and live dependence on earlier inputs.
* GOL `rust/src/rules/typing.rs:76–101` budgets the product of each
  predicate's domains and of each clause's variable domains before seeing
  facts. The two reachability rules already require 4,352 ground clauses
  for 16 constants against a 4,096 rule budget. This is a structural limit
  even for a sparse chain. `rust/src/deduction/engine.rs:48,112,180`
  exploits monotonicity on pure deletion, reschedules alternative causes,
  checks successor scope and verifies the new model. An optimized generator
  alone cannot change the dictionary or the verifier's closure scan.
  [Proof scope](https://github.com/Aeluin-Technologies/GOL/blob/aebe92f9320ba064c392c303b94651576a4e4e52/docs/knowledge-proofs.md)
  distinguishes executable predicates from collection models. Neither
  authenticates the completeness of a SQL query.

### Associative paths and counterfactual tests

Under `services/gateway/src/` the following are distinct journeys.

1. `application/usecases/documents/retrieval.rs:786–943` pins policy,
   acquires embedding and document candidates, recognizes facts, fuses ranks,
   expands links, reranks, limits per source and rechecks the publication.
   `adapters/outbound/database/document_index.rs:35,613–716` scopes by tenant,
   policy, checksum, revision, owner or project. The linked search constructor
   in `domain/document_retrieval.rs:105–119` forces isolation. Other searches
   can select corpus BM25 and approximate nearest neighbors when installed.
   **Test** two identical readable corpora with different unreadable term
   frequencies and vector neighborhoods. Compare the candidate set as well as
   rank. A row predicate by itself cannot prove independence of index state.
2. `document_index.rs:122–169` limits expansion at 257 rows and links at 1,025,
   rejecting an overflow. The caller at `documents/retrieval.rs:694–738`
   checks entity state and event permissions after fetching those links.
   An overflow can select the warning and fallback at lines 882–890 before
   a denied link is dropped. Test 1,024 visible links plus one otherwise
   matching but denied link. The extra row must not change the execution path
   visible to the reader. Increasing either limit leaves this dependency.
3. `application/usecases/evidence.rs:100–301` scans up to 256 raw rows,
   counts offsets before event admission, ranks the admitted page and then
   removes newly denied rows. The ranker already consumed the removed rows.
   With an adversarial test double, make the order of two retained hits
   depend on a third hit, then revoke only the third during ranking. Reject
   the whole stale ranking, including its cursor and diagnostics. Separately
   compare pages with denied rows interleaved before and across page breaks.
4. `application/usecases/instances/graph_search.rs:187–214` embeds groups of
   labels per approved space and combines ballots. It is a different query
   from the model context passed to Scribe. Check that the same instance
   revision resolves identically through both APIs when their grants match.

Vision `platform/vision/src/galadril_vision/adapters/memory.py:499–535`
adds GOL values, receipts, instance bindings and provenance to pipeline
metadata. Gateway `adapters/outbound/database/search.rs:236–257` includes
raw metadata in matching and projection. The dynamic GraphQL resolver
at `adapters/inbound/graphql/schema.rs:2750–2786` serializes the page.
Restrict matching and serialization to typed source descriptors before
ranking. Vary only the custody fields and require identical results for both
chronology and search. A public descriptor projection alone does not establish
live field permission or validate a receipt.

Under `machine-learning/scribe/python/galadril_scribe/`,
`retrieval_runtime.py:228,268,555` separates instance and document ranking,
including a dense fallback. `instance_retrieval.py:70,92` projects instances.
`official_hipporag.py:189,287,310,394` builds an upstream view, extends it
with passage–event–entity links, maps returned text to aliases and caches
a fingerprinted view. Text equality is useful for encoding reuse. Two
identical passages can have different revisions, source rights, timestamps
and graph neighbors. Exercise that case with different reachable answers.
Keep the upstream graph as a controlled comparator during cutover.

### Resolution, causality and consumers

* In `platform/vision/src/galadril_vision/connectors/postgres/vector.py:682–790`
  the catalogue size guard precedes authorization. Similarity scoring is
  inside authorized reads. Retain the catalogue revision check, execution
  fencing and idempotent outcomes (`platform/vision/rust/src/adapters/postgres/identity_ownership.rs:9–118`).
  Test a denied prototype at the catalogue boundary separately from a
  changed visible prototype during commit.
* Vision `identity/licorne.py:440–600` serializes calls, rejects a shared
  ledger root, creates a provider per payload, submits one observation,
  flushes, validates exactly one ticket and drains the native scheduler
  on cancellation. In LI-ESKG `crates/li-runtime/src/pipeline.rs:405–548`
  already processes batches. `crates/li-inference/src/solver.rs:175–231`
  distinguishes tree marginals, loopy convergence and iteration exhaustion.
  `crates/li-storage/src/ledger.rs:287–442` supports durable replay.
  At this pin `crates/li-factors/src/provider.rs:214` rejects nonfinite
  potentials, including log zero. `BatchPosterior` at `solver.rs:140` gives
  marginals and diagnostics. The runtime at `pipeline.rs:472,598–607,690`
  persists observations, decides per marginal and commits. Expose a pure solve
  before joint policy, with explicit support masks or bounded feasible enumeration. Merely
  submitting more tickets to an asynchronous queue gives no atomic
  component boundary, no cross-observation factors and no IFC history.
* Amarth `platform/amarth/src/amarth/observations.py:54,102,129` validates
  a time window and buckets observations. `causal/alignment.py:53,88`
  aligns grids. Gateway `application/usecases/causal.rs:267,308,329`
  handles receipt replay and admission. Preserve the existing endpoint
  convention with an explicit conversion, including an observation on the
  last bucket. An empty slice, missing authorization and measured zero are
  different outcomes. Measure lag separately from scientific window lengths.
  Do not reinterpret a discovered link or a ranking score as an intervention.
* Pengolo's GraphQL context and evidence types
  (`services/gateway/src/adapters/inbound/graphql/pengolo.rs:120–152`),
  Studio's `front/dashboard/app/components/Extension/ContextSearch.vue:45`
  and `Knowledge.vue:89`, and the [plugin SDK](../../../platform/plugin_sdk/README.md)
  expose distinct operations. A shared reference needs to preserve these
  distinctions across GraphQL, generated clients and browser state. Test
  concurrent access changes, late responses, replay and explanation display.

These are code-level observations and regression hypotheses. Real-service
policy behavior, query plans, pool reuse, operational limits and timing
isolation require independent measurement.

## Research decisions and alternatives

### Associative recall and temporal memory

[HippoRAG 2, ICML 2025](https://proceedings.mlr.press/v267/gutierrez25a.html)
uses a query to select facts, recognizes relevant candidates and combines
phrase and passage seeds in personalized PageRank. In the vendored
`HippoRAG.py:1278,2008–2113`, synonym edges, phrase selection and scaled
passage scores have separate effects. Measure each by ablation. Freeze
extraction, recognized fact identifiers, passage vectors and graph direction
when comparing the walk. For parity use exactly the same transition matrix,
seed vector and restart probability. The vendored code at lines 2064–2072,
2091–2102 and 2202–2211 discounts phrases by passage count, averages repeated
contributions, combines scaled min-max passage weights with phrase weights
and runs an undirected walk. Test damping 0.85 against restart 0.15, since
0.5 hides a swap. Compare changes to those policies on quality separately.
Then measure extraction and reranking separately.
A walk can carry evidence to a relevant passage whose text barely overlaps
the question. It can also amplify a high-degree ambiguous name. Preserve
distinct occurrences and inspect both uniform and degree-corrected weights.
[Zhang, Lofgren and Goel](https://arxiv.org/abs/1603.07796) maintain residual
invariants for dynamic personalized PageRank. Their update bounds depend on
graph and sampling assumptions. An arbitrary permission change can invalidate
an entire transition matrix. Start with a sparse recomputation oracle, then
compare incremental maintenance on exactly the same visible projection.

[Graphiti and Zep](https://arxiv.org/abs/2501.13956) offer a useful
episode-to-fact model. The implementation separates
[validity and expiry](https://github.com/getzep/graphiti/blob/main/graphiti_core/edges.py)
and uses a [group-scoped hybrid search](https://github.com/getzep/graphiti/blob/main/graphiti_core/search/search.py).
The separation matches the [temporal database vocabulary](https://rts.cs.arizona.edu/pubs/1993_jensenITDw.pdf).
A source can report on Friday that Tuesday's state ended on Wednesday.
The valid-time result for Thursday then differs between Thursday's and
Friday's snapshots. Two sources can also disagree on Wednesday. Expiring
one as a side effect of ingesting the other would erase the conflict.
Group filters alone cannot express a per-field transfer permission.

[GraphRAG](https://arxiv.org/abs/2404.16130) organizes global questions
around a hierarchy of communities. The [global query implementation guide](https://github.com/microsoft/graphrag/blob/main/docs/query/global_search.md)
uses map and reduce over reports at a selected level. This amortizes
synthesis across broad queries at the cost of report generation and
invalidation. One revoked input can change community membership even
when its words are absent from a report. Evaluate broad synthesis as a
derived artifact with membership lineage. Measure recomputation tokens,
community churn and answer stability after a single correction.

[DyG-RAG](https://arxiv.org/abs/2507.13396) anchors events in text and
uses temporal reasoning at query time. Its [repository](https://github.com/RingBDStack/DyG-RAG)
includes a TimeQA example. [TG-RAG](https://arxiv.org/abs/2510.13590)
combines timestamped relations with a hierarchy of times and summaries.
Its [implementation](https://github.com/hanjiale/Temporal-GraphRAG)
separates corpus construction from query modes and exposes ECT-QA data.
Test event units for ordering questions, time buckets for trend questions
and an interval index for exact overlap. A bucket lookup can return false
positives near boundaries. Retain the original interval and recheck it.
A late correction may invalidate every ancestor summary in its time path.
None of these choices establishes the system-time visibility of a correction.

[HyperTSRAG](https://www.nature.com/articles/s41598-026-63525-9) explores
incidences by best-first traversal with temporal, spatial and semantic
signals. The published comparison includes a projected binary control.
For an event with k participants an incidence list uses k entries, whereas
a clique adds k(k−1)/2 edges before representing role or order. A clique
also admits spurious combinations across events sharing two participants.
Use best-first search as a distinct bounded retrieval baseline. Its pruning
does not certify a complete logical answer. Spatial overlap only has meaning
for compatible frames of reference, calibrated units and accessible regions.
The publisher's indexed text was available for this review. A runnable
reference implementation was not verified.

### Identity and epistemic uncertainty

[Sadinle](https://arxiv.org/abs/1601.06630) puts uncertainty on a matching
for two duplicate-free files and derives decisions from loss. This avoids
mutually incompatible high-scoring pairs. Multiple observations of a
single event violate that one-to-one premise. [Aleshin-Guendel and
Sadinle](https://arxiv.org/abs/2110.03839) instead place a structured prior
on partitions with duplicate records and overlapping files. Use the
sampling process to justify a constraint, such as exclusivity within a
deduplicated source. Keep a distinct alternative for a new identity and
one for noise. Measure errors in the candidate gate separately, since no
conditional posterior can rescue a missing candidate.

[Bhattacharya and Getoor](https://users.soe.ucsc.edu/~getoor/Papers/bhattacharya-tkdd07.pdf)
use relationships to resolve references jointly. This motivates shared
factors for independently observed co-participation. Reusing an extracted
fact and its paraphrase as independent likelihoods overstates confidence.
Record the observation family and compare duplicated evidence against a
single-source control. Compare the joint solver to enumeration on small
components, including the partition function and feasible assignments.
For larger components measure sensitivity to blocking, priors, cycles,
damping, abstention cost and a missing modality. A small message residual
does not bound calibration error. Evaluate calibration on later held-out
identities and retain uncertainty for Amarth instead of forcing a merge.

### Increments, provenance and proof

[Green, Karvounarakis and Tannen](https://www.cs.ucdavis.edu/~green/papers/pods07.pdf)
give a useful algebra for alternatives and joint premises. A sum of two
derivations sharing a leaf cannot generally be interpreted as a sum of
probabilities. Recursive explanations can be infinite even for a finite
set of true facts. Store enabled supports as a finite dependency relation
and produce a well-founded witness for disclosure. Test withdrawal of a
sole external root from a cycle and withdrawal of one of two independent
roots. Compare enabled supports even when the truth value stays fixed.

[Motik et al.](https://www.cs.ox.ac.uk/boris.motik/pubs/mnph15incremental-BF.pdf)
seek surviving proofs before deleting large consequences.
[Hu, Motik and Horrocks](https://www.cs.ox.ac.uk/boris.motik/pubs/hmh18optimised-maintenance.pdf)
distinguish recursive and nonrecursive support in counting variants.
Compare overdeletion plus rederivation, backward checks and full closure
on chains, dense cycles, diamonds and simultaneous insert/delete batches.
A count alone can preserve a self-supporting cycle. Backward checks can
also cost more than recomputing a sparse graph. Measure affected joins,
support records and verification work independently. [Leapfrog Triejoin](https://arxiv.org/abs/1210.0481)
offers an alternative to Cartesian grounding for multiway joins. The
verifier must still establish that no enabled substitution was omitted.

[McSherry et al.](https://www.cidrdb.org/cidr2013/Papers/CIDR13_Paper111.pdf)
separate updates at partially ordered times, including nested iteration.
The Rust [arrangement implementation](https://github.com/TimelyDataflow/differential-dataflow/blob/master/differential-dataflow/src/operators/arrange/arrangement.rs)
shares an indexed trace across readers. [DBSP](https://arxiv.org/abs/2203.16684)
provides an algebraic route to incrementalizing richer relational programs.
Use deltas and indexed joins where they reduce work. A progress frontier
describes completed computation, distinct from business validity, a
revocation barrier and retention for historical queries. Shared arrangements
need independent admission before any consolidation that changes a reader's
output. Track live trace bytes, compaction lag, peak state at a permission
split and full recovery time. Prefer bounded in-process maintenance until
a distributed trace demonstrates an advantage including verification cost.

### Evidence for adoption

Use the [PostgreSQL RLS contract](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
to verify the actual service role, table ownership, forced policies and
transaction-local tenant on pooled connections. The [graph privacy study](https://arxiv.org/abs/2508.17222)
motivates checking disclosures beyond returned passages. Test equal visible
inputs with different hidden graphs through the full request, including
fallbacks, model inputs, cursors and cache reuse. Record timing and resource
contention separately. Do not infer constant-time behavior from output equality.

| Evaluation | Paired controls | Failure slices and measurements |
| --- | --- | --- |
| [LongMemEval](https://github.com/xiaowu0162/longmemeval) and [LoCoMo](https://arxiv.org/abs/2402.17753) | Chronological, lexical, dense, hybrid and full-context when feasible | Session and turn recall, update accuracy, stale answers, cross-session reasoning, temporal ordering, answerable coverage and false answers on abstention cases |
| [HippoRAG 2 tasks](https://github.com/OSU-NLP-Group/HippoRAG) | Pinned upstream, extracted kernel, Scribe and native walk over identical authorized inputs | MuSiQue, 2Wiki and HotpotQA support recall, all-hop coverage, nDCG, answer F1, seed quality and fallback frequency |
| TimeQA and ECT-QA | Event-only, time hierarchy and bitemporal reads | Boundary queries, future leakage, corrections arriving out of order, stable unaffected results, new and invalidated supports |
| [M3-Bench](https://github.com/ByteDance-Seed/m3-agent) and separately annotated identity fixtures | Per-modality, unary Licorne, joint, exact enumeration on tiny components | Cross-modal QA, evidence interval overlap, pair and B³ precision/recall, false merges and splits, Brier score and risk at fixed coverage. Video QA labels alone cannot score identity partitions |
| GOL, Gateway and Vision lifecycle | Independent full replay at every revision | Alternate proofs, conflict, missing authority, cancellation, crash recovery, idempotency, fresh and stale binding, revocation during ranking |

Freeze content digests, licenses, train/development/test partitions, parser,
model, seeds, token budget, hardware and code before scoring. Preserve
missing data and failures in denominators. Compute paired intervals by
resampling independent histories or entities, not individual correlated
turns. Report per-task distributions and costs with concurrency and
warm/cold cache state. Include ingestion, authorization, revalidation,
serialization and recovery. Public paper figures cannot substitute for
this experiment. A harness check, a small reference run and a full
qualification are different evidence levels.

## Existing benchmark boundaries

The [retail fixture](../../../tests/e2e/fixtures/RETRIEVAL.md) already
separates upstream retrieval from extraction. Its 32 questions share eight
customer clusters and 24 passages. Pair observations by customer. The
[HotpotQA fixture](../../../tests/e2e/fixtures/HOTPOTQA.md) freezes 20 hard
bridge and 20 hard comparison questions with ten contexts each. It omits
answer strings. Keep the existing Recall@5 endpoint and report recovery of
both supports separately. It cannot establish full-corpus QA performance.
Retain the original attribution and selection rule. Add a native arm to
the same frozen inputs before separately measuring larger external splits.
