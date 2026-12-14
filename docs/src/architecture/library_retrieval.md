# Document retrieval and ESKG

Document search is a separate, rebuildable projection of authorized evidence. ESKG
continues to model entities, states, events and causal relationships. Document
chunks and extracted relationships never enter `entity_embeddings`, entity
resolution, Vision sinks or their ingestion topics.

## Authority and lifecycle

Gateway owns source records, S3 access and authorization. A durable Pengolo upload
atomically queues indexing; temporary uploads are excluded. Existing durable files
are queued during migration. The same `DocumentRetrieval` application port serves
GraphQL, chat tools and future plugin integrations.

Three tenant-protected tables hold units, features and indexing jobs. Units retain
the immutable source checksum, parser location, revision and extracted relationships.
Deleting or expiring the authoritative file removes access immediately. Database
foreign keys cascade cleanup when the source is deleted. Published results must
still match the current file checksum and published revision.

Workers claim jobs with `SKIP LOCKED`, renew the five-minute lease every 30 seconds,
and reject stale publication. Indexing and renewal remain independently polled:
a renewal waiting for a job-row lock must not suspend the transaction that owns
that lock. Renewal failure cancels indexing; the job deadline cancels both futures.
Indexing has a fifteen-minute job deadline, bounded
input (25 MiB), text (1 MiB), pages (256), chunks (2048) and attempts (8). After parsing, all chunks are published for lexical search before
model loading and enrichment. This checkpoint keeps the active lease and reports
`enrichment_pending`; native inference failures cannot hide the extracted text.
Transient model failures are retried with backoff. Exhausted jobs expose a failed status when no usable revision
exists. Explicit reindex requests preserve an active lease for unchanged content and
restart an exhausted job once its lease has expired.

The work revision survives automatic retries independently from the fencing lease.
Each fully extracted and embedded passage is marked durably; subsequent attempts
reuse those facts, vectors and the parsed checkpoint instead of rereading S3 or
repeating OCR. Progress is monotonic within that work revision. Completing a passage
resets the consecutive-failure budget, so a large document can span several bounded
attempts. Explicit retries of exhausted jobs and replacement content start a new
work revision. The additive migration preserves existing projections; passages
created before completion markers existed are conservatively processed again.

Scribe receives bounded evidence over workload-authenticated private RPCs. It does
not receive S3 URLs, storage credentials, database credentials or tenant authority.
Project access is checked before embedding, recognition or candidate retrieval;
source access is checked again before returning evidence. Graph expansion uses
only the same authorized, live source scope.

## Parsing and local inference

Text and CSV parsing preserve character spans. PDFium extracts PDF text with page
numbers and serializes native calls. Structural chunking prefers paragraph,
line and sentence boundaries with bounded overlap. A missing parser or model
produces a visible warning.

Document workers index each compatible [Registry space](embedding-profiles.md).
An approved space pairs a text query encoder with a passage encoder.
Image indexing additionally requires support for image input. Scribe's
built-in Qwen3-VL-Embedding-2B adapter uses the Transformers backbone,
last-token pooling and normalized MRL vectors. The adapter rejects inputs
exceeding its 8192-token budget. Standalone images retain a searchable
visual unit even when OCR finds no text.

Native PDFium extraction retains PDF page numbers and source spans. Pages without
extractable text and PNG/JPEG/WebP images use RapidOCR with ONNX Runtime on CPU.
The pinned wheel includes the models. Images are bounded to
16 million input pixels and resized to at most 1600 pixels per side before OCR.
The native worker retains admission on cancellation until it releases model memory.
No OCR model is loaded for a PDF whose pages already contain text.

PNG/JPEG/WebP indexing sends checksum-verified image bytes from Gateway to Scribe
alongside OCR chunks. The embedding worker limits decoded inputs to 16 million
pixels and bounds visual preprocessing to 512 pixels per side. Text-only reranking
cannot erase a visual candidate's dense relevance solely because OCR is sparse.
Visual vectors are never cached as text-only phrase vectors. Scanned PDF pages
still use OCR text; page-image embedding is not yet implemented for PDFs.

The previous text-only profile remains solely for reproducing recorded benchmark
fixtures through `LegacyTextEmbeddings`; those fixtures do not measure the new
multimodal model. Existing documents need manual reindexing to use the new profile;
there is no automatic migration or fallback that mixes old and new vectors.
`//machine-learning/galadril-inference/tests/models:qwen_vl_embedding_live_test`
is an explicit, network-enabled smoke test using real weights and repository
images. Normal regression tests use small tensors and never download these weights.
The implementation follows the [official Qwen embedding reference](https://github.com/QwenLM/Qwen3-VL-Embedding).

Eru supplies the local knowledge projection:

1. Extract grounded mentions and merge source-local duplicates. Repair an incorrect
   offset only when the copied mention occurs once in the source.
2. Generate up to eight open-information triples in one relation pass, using either
   the remote backend or the local SLM. Additional explicitly mentioned entities
   may be supplied by that relation pass.
3. Require both endpoints in an exact supporting quote. Reject invented or duplicate
   edges and, when Registry supplies an ontology, reject incompatible predicates
   or endpoint types. Empty results do not trigger another local relation pass.

Native JSON grammar constrains generation; Pydantic validates the complete schema
including lengths afterwards. Expanding long bounded strings in repeated native
rules caused a real llama.cpp failure, so grammar compilation omits string-length
bounds while token budgets and output validation retain the limits. Contexts are
reset and serialized between requests. Telemetry records counts, stages and error
types without document contents.

For explicitly local extraction, Qwen3-0.6B Q8 is the default model; Qwen3-4B Q4_K_M is selectable locally.
Model artifacts use pinned revisions and local caching. Recognition first uses
specific named mentions with word boundaries; otherwise it invokes the local model.
Relation extraction prefers the configured service OpenAI model by default and
can be switched to the local model through the environment settings below.

## Search and ranking

The public query is `documentSearch(input: DocumentSearchInput!)`. Inputs include
project/file scope, MIME and date filters, mode, result count, cosine threshold and
reranker relevance threshold. `indexDocument(id: String!)` queues an authorized
source. The library UI displays excerpts, source locations, scores and warnings;
Scribe exposes the same search as `document_search`, including to specialist agents.

Lexical mode uses French BM25 through `pg_textsearch`. Plain PostgreSQL development
tests retain a text-search fallback. Semantic mode uses the exact embedding profile
and an explicit cosine threshold. Hybrid mode fuses lexical and dense ranks before
local reranking. Scores retain distinct meanings: cosine similarity, reranker
relevance and graph score are not calibrated probabilities of correctness.

The optional `embeddingProfile` selects one approved space. Without it
Gateway follows Registry preference order. Only features with the matching
space, index execution, dimension and authorized source revision participate.
Typed pgvector columns support exact cosine ranking at widths 1024, 2048,
2560 and 4096. Other widths use the exact SQL cosine function. Dimension-wide
DiskANN indexes are retired because their construction crosses spaces.

Associative mode runs the pinned official HippoRAG indexing and retrieval engine
with Galadril's grounded facts, local embeddings and recognition adapters. It uses
passage/phrase nodes, synonym edges, upstream seed weighting and personalized
PageRank over the authorized candidate view. Local reranking and graph ranks are
fused by rank rather than by adding incomparable raw scores. Failures retain useful
first-stage evidence with warnings.

Explicit source/checksum provenance connects document passages to actual ESKG
entities and source observations. Both state and event permissions are checked
before expansion and again before returning the ranking. Chat tools receive
`eskgRefs` and can explore further through authorized graph/causal tools; generation
provenance retains those permissions for later replay. Phrase strings remain
retrieval hypotheses, separate from canonical ESKG identities. Temporal propagation
and whole-corpus persistent HippoRAG indexing are outside this bounded integration.
See [the retrieval audit](retrieval_audit.md) for the exact scope and benchmarks.

## Searching evidence linked to a GOL root

The browser can supply `pluginContext` on `DocumentSearchInput`. It uses
the same `capabilityId`, `version`, activation `revision`, `workspaceId` and
`instanceId` as a scoped Pengolo run. Omit `fileIds` and `projectId`.
Gateway admits the active root, declared relationships and endpoints, checks
each Library link, and derives the distinct source IDs before querying the
index. An empty set, more than 128 files, conflicting filters or a refused
link fails the request. A personal workspace selects personal Library files.
A `project:<uuid>` selector additionally restricts the index to that project.
The bounded neighborhood can omit relations that exceed its node budget.

This path uses PostgreSQL text ranking within each document and exact cosine
distance within the approved embedding space. Global BM25 term statistics and
approximate neighbor selection could let unrelated files affect the order.
The ordinary Library search retains its existing backend choices. For
`mode: hipporag2`, the existing evidence engine checks ESKG event and entity
permissions before using document links, then rechecks them after ranking.
The private-project policy still forces lexical retrieval. Check `engine`,
`embeddingProfile` and `warnings` before interpreting a result. For source
attribution retain `sourceId`, `sourceChecksum`, `unitId`, page, offsets and
authorized `eskgRefs`.

Gateway checks every resulting source against the bound set and rebuilds
the admitted scope before returning the page. A changed installation,
instance revision, definition pin or link invalidates the search. These checks
span independent services and do not provide a distributed transaction.
This browser selection never extends a model tool's permissions or supplies
GOL field values to the ranker.

## Associative lookup of GOL instances

### Explicit multi-space ranking

The `pluginContext` GraphQL query accepts a JSON request with
`operation: "graph_search"`, an entity `instance_id`, a `query` of up to
2048 UTF-8 bytes, one or two distinct `space_ids`, and an optional `limit`
within the installation's node budget. Each ID must select a current
tenant-approved Registry space with 1024 dimensions and text support in
both encoders. Unknown or revoked spaces invalidate the whole request.
The host SDK exposes this operation as `graph_search(InstanceGraphSearch(...))`.

Gateway builds a fresh model-authorized projection. An entity label combines
its symbol with its incident relation symbols and roles. A relation label
combines its symbol with each role and the corresponding entity symbols.
Gateway sends the question to the pinned query encoder with purpose
`entity`. It sends distinct labels in batches of up to 32 to the pinned
index encoder with purpose `document`. Both use Scribe's authenticated
`/documents/embed` route. No images, durable IDs, field values, document
contents or cached vectors participate. The host checks both the exact graph
and the approved profiles before and after each call, then checks again
before releasing results.
Each response must match the requested encoder's execution identity, profile,
dimension, count and unit norm.

Gateway ranks by cosine distance or squared L2 within each space and sums
reciprocal ranks with constant 60. Equal distances share a position. UUIDs
break final ties deterministically. Each hit carries the same four reference
fields as the delegated lookup below. At most 64 labels require two batches
and one query call per space. A missing vector in any batch, a revocation or
expiry of the 30-second budget discards the entire ranking. The exact
`search` operation and ordinary context reads do not trigger inference.

### Delegated HippoRAG lookup

Gateway chooses the first eligible 1024-dimensional cosine profile in the
tenant's Registry order. Both encoders must accept text. The delegated
context binds the complete profile together with the graph so changing
either invalidates a prior selection.

Scribe's `DocumentRuntime.rank_instances` accepts a question, a root instance ID
and a host-owned loader for Gateway's `model_context` operation. The loader
must request the same delegated installation, workspace and root on every
call. A browser projection or a stored context cannot substitute for this call.
The SDK checks that up to 64 distinct instances share the actor, tenant,
installation, workspace and exact compiled ontology. Scribe requires an active
entity root in the first position and active participants for every projected
relation role. The separate `current_references()` tool reads the same live
binding without ranking. It returns IDs, revisions, immutable definition pins
and role bindings. Tenant, owner, installation and workspace coordinates,
business fields, documents, assertions and encoder profiles stay outside the
tool response.

When a user selects approved fields for a single generation, the separate
`current_facts()` tool reads that root under renewed GOL transfer checks.
Gateway compares the revision and definition digest with the user's selection.
A changed binding invalidates the run. Field values stay out of the embedding
projection and graph. The browser's linked document search accepts no field
consent and cannot supply file contents to this tool.

The local embedding model receives the query and synthetic text made from
symbol names, role names and temporary node numbers. The projection omits
business values, durable IDs and files. Each relation has its own node.
Role bindings join it to the corresponding entity nodes. The projection
allows eight triples per passage and 256 passages per request. Exceeding
either the graph budget or the 30-second operation deadline fails closed.
Local native work drains before the next request can use the engine.

After embedding, Scribe requests the live context again before building
the upstream HippoRAG graph and running personalized PageRank. The index
uses a fresh temporary directory and the operation bypasses both shared
document caches. A final live read must still match the whole projection.
Denial, revision drift, missing graph seeds or an incomplete ranking
discard the entire result. A hit contains only `instance_id`, `revision`,
`rank` and the marker `source: gol_association`. Ranking neither writes
GOL instances nor creates [ESKG events or structural edges](eskg.md).
Exact field queries and subsequent reads go back through Gateway.

The target `//machine-learning/scribe/tests:instance_retrieval_test` runs
the pinned graph implementation with synthetic local vectors and exercises
revocation at each admission point. It checks isolation and provenance.
It does not measure semantic relevance with deployed weights.

## Configuration and validation

Compose enables a persistent local model cache. With
`SCRIBE_DOCUMENT_REMOTE_RELATIONS=true` (the default), Scribe never constructs,
loads or downloads the local Eru generative model, including when credentials are
missing or a remote request fails. The configured provider extracts grounded
entities and relations in a single structured pass. An explicit
`SCRIBE_DOCUMENT_EXTRACTION_MODEL` may select either an OpenAI or vLLM catalog
alias; otherwise `SCRIBE_DOCUMENT_RELATION_MODEL` selects the OpenAI model.
Interactive ChatGPT credentials are not used for background extraction.
Unconfigured or failed extraction remains visible as a bounded warning while
lexical evidence stays available. Fully local extraction requires the explicit
`SCRIBE_DOCUMENT_REMOTE_RELATIONS=false` setting; its model tier is selected by
`SCRIBE_DOCUMENT_ERU_TIER` (`0.6b` or `4b`).

Embeddings, OCR and reranking run inside Scribe. The OCR adapter serializes calls
and reuses its CPU sessions. Embeddings, reranking and local Eru share a separate
native model slot that releases the previous weights when switching models.
Gateway processes at most two documents per tenant together. Native inference
favors bursts of up to four waiting calls on the current model, allowing documents
to share loaded weights without running two heavyweight models simultaneously.
Interactive embedding and ranking requests take priority between native calls.
The HTTP admission limit reserves capacity for interactive work while accepting
up to two background operations. This bounds resident weights at the cost of
checkpoint reloads when work alternates between OCR, embedding and ranking.
The [Scribe execution map](../../../machine-learning/scribe/README.md#provisioning)
defines the effective precision and instruction for each approved execution.
Quantization changes the execution fingerprint. Use `indexDocument` to
populate a new space for an existing file. Shared model workers retain no
text or image vector cache across requests.

The local Compose envelope defaults to 5 GiB without swap and three CPUs. Configure
`SCRIBE_MEMORY_LIMIT`, `SCRIBE_CPUS` and `SCRIBE_INFERENCE_THREADS` to fit the host;
BLAS and ONNX pools default to two threads to limit oversubscription. The envelope
protects the rest of the VM but cannot guarantee that every model combination
fits. Quantization quality, peak resident memory and latency require the live
model benchmark on the deployment architecture before changing the default.

Eru's `OpenInformationPipeline` supports open predicates for HippoRAG 2. A data-only
GOL authorized projection can accompany private extraction requests; pipeline
blocks consume the server-admitted generation projection. Binary relation
vocabulary uses canonical selectors and explicitly named `source` and `target`
roles. N-ary or differently named roles are not inferred from reference order.
Unlisted or ungrounded triples are rejected after generation. An explicitly empty
projection remains closed. Python performs no import resolution or semantic GOL
compilation, and extracted names do not establish ESKG identities. Runtime handles
and admissions are excluded from extraction payloads; Vision checks transfer
obligations before inference and write obligations before persistence.

The first local use downloads public weights; prewarm the cache for offline operation.
The embedding weights alone require approximately 4 GiB in BF16; provision additional
memory for loading, activations, extraction and reranking. Prewarm the new
`qwen3-vl` cache directory before offline indexing.
The default Kubernetes Scribe deployment leaves document models disabled; enabling
its cache requires provisioning storage and increasing its memory budget.

BGE v2-m3 ONNX int8 and Qwen3-Reranker-0.6B Q8 are interchangeable. Their cached
comparison uses identical query/document pairs and records profiles, elapsed time
and peak process RSS. CPU results for short documents do not predict GPU performance,
long-context performance or French legal quality.

The offline benchmark in `tests/e2e` uses attributed UCI Online Retail observations
already ingested by the ESKG lifecycle test. Twenty-four passages and eight questions
share customer IDs and source rows with that test. Real model outputs are cached,
so ordinary regression runs do not recompute embeddings. The live lifecycle test
uploads the corpus through S3, waits for indexing, searches all four modes through
GraphQL, checks Recall@5 and access isolation, then verifies that ESKG counts and
source identities remain unchanged.

Retrieval uses curated source-derived triples to isolate ranking quality. Eru's
actual cached extractions are evaluated separately for annotated-link recall and
latency; this distinction avoids attributing perfect extraction to the ranker.
See the fixture README for regeneration and measurement details.

The design is informed by [HippoRAG 2](https://arxiv.org/abs/2502.14802),
[Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval),
[late chunking](https://arxiv.org/abs/2409.04701) and
[MUVERA](https://research.google/blog/muvera-making-multi-vector-retrieval-as-fast-as-single-vector-search/).
Contextual prefix generation, adaptive semantic boundary models and multi-vector
MUVERA indexing are not enabled by this implementation.

## Indexing progress

The existing leased `retrieval_jobs` row holds a bounded stage and an estimated
percentage. Reading, parsing/chunking, fact extraction, embedding and publication
advance it from 0 to 95; successful publication removes the job and the ready
source projects 100%. These percentages describe processing work, not confidence
or remaining time. Early lexical publication remains available during enrichment.
Retries and exhausted jobs have distinct states instead of reporting completion.

Gateway projects progress with each authorized library page in the same SQL
statement. Updates validate the source checksum, expiry and current lease; a
stale worker cannot update another attempt or a deleted file. Integer estimates
bound progress writes independently of the number of chunks.

The visible library refreshes one page of at most 50 files every three seconds,
rotating across pending files already loaded by the user. Refreshes bypass cached
progress and retain pagination and previews. Hidden tabs, inactive library views,
terminal jobs and completed indexing stop issuing progress requests.

### Extraction credentials and retries

A provider HTTP 401 or 403 is published as `graph_extraction_unauthorized` alongside
`graph_extraction_unavailable`. Parsed passages and existing embeddings remain
searchable. The indexing job stops automatic retries and the library explains
that extraction credentials need attention. After correcting
`SCRIBE_OPENAI_API_KEY` (or the selected model's service credential), recreate
Scribe and use **Index** again; `indexDocument` reopens exhausted jobs.

Local entity proposals have a five-second wait budget and at most one outstanding
native operation per runtime. A failed or slow proposal does not prevent remote relation extraction:
the remote model may propose entities, and the same source grounding and Registry
constraints still validate its result. The warning `entity_extraction_skipped`
reports this fallback without scheduling redundant relation extraction.

Percentages retain their high-water mark across retries, while the stage tracks
the operation currently running. A retry therefore cannot remain labelled as
publishing merely because its previous attempt reached 95 percent.
