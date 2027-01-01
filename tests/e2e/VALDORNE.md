# Valdorne qualification

The manual test drives the existing Pipeline E2E deployment. Utils and the
test's lexical retrieval algorithm freeze the ranking before Pengolo starts.
Only the authenticated assistant may supply events, grounds, citations and
pleading text. There is no answer import, retry with corrected labels or model
fallback. A malformed, partial or unsupported generation fails the trial.

## Input identity

This revision uses the supplied Valdorne v2 scenario. Historical PR #204
receipts belong to a different corpus. Never pool them or reuse that
extraction snapshot. Resolve fixtures from [the host pins](../../build/modules/compatibility.MODULE.bazel).
The wheel version alone cannot identify a rehearsal. Record each source
revision and verify each SHA-256, including the shared contracts archive
and Utils. Keep the original pins for each recorded trial.

For a closed research stage, the host binds a `SourceRelease` to an approved
ordered packet of plain text, with an independent grant check and a fresh
online authorization callback for live records. It must include the principal,
tenant, proceeding, cutoff, purpose and admitted source versions in the pin.
Use a dedicated task graph and private checkpoint store. Validate primary
skill text against the cutoff and pass only approved extracts. The executor
limits access to the selected passages and explicit task inputs. This mode
does not discover new authorities or qualify the historical availability of
a source. The host must approve all legal sources before admission.

| Input | SHA-256 |
| --- | --- |
| Valdorne_v2_Corpus.zip | `2dafbb8f71e4f55d0d412d318339189828193613e647784c1d670fb042eb34e0` |
| Valdorne_v2_Oracle.zip | `c18e5992be2b08206c3d46427c757712ac99336b6e0be8fa76fc5330402fb81d` |
| Valdorne_v2_Generateur.zip | `cb7e109a926f17af38029a980ae0fe9911e82344e893fbee97d72979acb47092` |
| SHA256SUMS (335 entries) | `2d7f24db2f56507e11ff2c1ab7076a02e6fbc444ea2049774e8a9ba77f71fd96` |
| mission_agent.md | `5b5c0e52df776846a6dd42a26fdfbd7c96e8a03dc1859c268a810f6559518c05` |

Verify the archives on the operator host before staging. Keep the generator
and oracle on the evaluator side. The judge rejects a different oracle,
cutoffs or corpus. Keep all mail identities and outputs in private storage.

## Presubmit

Run on BuildBuddy with the repository's CI configuration.

```sh
bazel test --config=ci --config=release --config=ci-test \
  //tests/e2e:business_benchmark_test //tests/e2e:retrieval_benchmark_test \
  //tests/e2e:e2e_support_test //tests/e2e/law_document:pdf_test
# In the independent distributions repository
bazel test --config=ci //:test_utils_e2e //:test_utils_security //:test_pleadings
```

These tests use independent, disposable data. They exercise IMAP replay and
access control, evidence limits, scoring, tamper detection and the sandboxed
compiler. Neither the recorded retrieval vectors nor the fixture chat service
can qualify a trial.

## Optional trusted local extraction

With the reviewed Utils wheel and its locked dependencies installed in the development environment, use a private directory outside the tracked sources. This prepares only the primary account's attachments and the manifest's Library inputs. The command refuses to overwrite a previous snapshot.

```sh
umask 077
mkdir -p .local/qualification-cache
PYTHONPATH="$PWD:$PWD/platform/plugin_sdk/src:$PWD/platform/plugin_runtime/src:$PWD/platform/plugin_clients/src:$PWD/platform/pipeline/src:$PWD/machine-learning/scribe/python:$PWD/tests/e2e" \
  uv run --offline --no-project --python "${GALADRIL_PYTHON:-$PWD/.venv/bin/python}" \
  python tests/e2e/prepare_extraction.py "$GALADRIL_PUBLIC_CORPUS" \
  .local/qualification-cache/extraction.json > .local/qualification-cache/receipt.json
```

Treat the JSON as synthetic case material. Stage only extraction.json with the approved inputs. Set GALADRIL_EXTRACTION_FILE to the absolute runner path and GALADRIL_EXTRACTION_SHA256 to the independently retained receipt digest. Pass both variables using --test_env. Omitting both runs cold. The snapshot contains unranked text spans keyed by content digest and MIME. No actor, grant, mailbox, prompt, model answer or evaluation label is restored. The trial rechecks every source against the authenticated account and rejects additional or missing files. Changes to Scribe's parser, chunker, OCR or pinned native releases require a new snapshot.

The report separates reused files from new parser calls. Gateway still checks and indexes the originals. The private projection, live model calls and authorization decisions are never replayed.

## Independent mail selection diagnostic

To measure the frozen ranking without Scribe generation or a deployed stack,
run //tests/e2e:valdorne_selection_test on the same isolated runner using
the public corpus and both extraction flags. The only required environment
variables are GALADRIL_PUBLIC_CORPUS, GALADRIL_EXTRACTION_FILE and
GALADRIL_EXTRACTION_SHA256. Disable remote upload of local test results.
The replay uses Utils IMAP and the same MailIndex search as ingestion.
Keep selection.json private and encrypted in transit. Stop the runner,
then run the isolated evaluator against its separate reference archive.

    bash tests/e2e/score_business.sh --selection-only "$SELECTION_DIRECTORY" "$REFERENCE_ZIP" 1 2

The evaluator reads only the root qrels.json for relevance. Grades at least
one are relevant, and grades at least two are critical. The mail_selection_only
report contains no IDs or labels. It cannot satisfy the three-trial gate.
Never adjust the ranking on the basis of individual evaluation labels.

## Lexical preflight

Use the same isolated BuildBuddy runner and input paths as the full run.
Apply ci-test after release to end with --nostamp. Keep the release compiler
settings and avoid including unrelated commit metadata in the cache keys.
Warm the OCI build outputs on the same revision before measuring the journey.
Keep the actual test uncached.
Omit all credentials and model aliases. Set the following flags in place of
the drafting model and credential flags. The extraction cache is optional.

    --test_env=GALADRIL_LEXICAL_PREFLIGHT=1
    --test_env=GALADRIL_TRIAL_NUMBER=1

The preflight loads the real privacy worker with an empty Scribe model catalog.
Both lexical and drafting modes install the test-only local CPU OCR engine
in the Scribe image for image files and scanned PDF pages. Preparing a
snapshot does not configure the server. The Registry path keeps its broker.
It checks both tenants, imports messages and Library originals, verifies every
index receipt and runs the lexical owner and denial probes. The same
principal needs a separate GOL ingestion publication in the second tenant
before uploading its random marker. Both research and drafting specialist
sets must be discoverable before leaving the preflight. It stops before
generation and records preflight.json with complete set to false. It cannot
be graded. Its success cannot establish recall or writing quality.

## Explicit real-model run

Use an isolated BuildBuddy Linux x86-64 runner with Docker and the native
compiler. Run the test inside that runner with an isolated Docker daemon.
Keep test outputs private. Never mount a home directory, evaluator directory
or correction archive. A public source checkout and the redaction weights
can be reused across runs. Recreate both tenants and all mutable state.

Stage only the original SHA256SUMS, mission_agent.md and manifest entries
under library, mailboxes/traverses/INBOX, mailboxes/traverses/Sent and
mailboxes/levant/INBOX. The loader pins the manifest and verifies each file.
Exclude previews, seed scripts and expected results.

* GALADRIL_PUBLIC_CORPUS points to the verified input tree.
* GALADRIL_LOCAL_REDACTION contains the five pinned files installed by
  `uv run --no-project machine-learning/scribe/tools/install_private_model.py`.
* GALADRIL_DRAFT_MODEL selects a GPT model supported by Scribe's official
  OpenAI Responses provider with Gateway's medium reasoning effort. Use one pinned model
  for all three trials. There is no local chat server, encoder or reranker.
* GALADRIL_OPENAI_KEY_FILE is an absolute path to a fresh read-only file
  provisioned by the trusted runner's secret manager outside the checkout
  and all result directories. Only Scribe mounts it. Never pass the key
  value to Bazel, source patches, Docker CLI arguments, logs or fixtures.
  Remove the file when the runner is destroyed. When using BuildBuddy Secrets,
  check for a nonempty SCRIBE_OPENAI_API_KEY before staging inputs. Provision
  the file in a private temporary directory with tracing disabled. Unset the
  secret variable before launching Bazel. Use the runner secret injection
  option only for the live run. Never enable secret injection for a preflight.
  Request specific names with --runner_exec_properties=env-secrets=SCRIBE_OPENAI_API_KEY
  and disable automatic retries with --disable_retry for metered work.
* For live legal verification, pass --test_env=GALADRIL_LIBREJUSTICE_FILE
  and --test_env=GALADRIL_PISTE_FILE together. The former contains only the
  LibreJustice token. The latter is a PISTE JSON object with client_id and
  client_secret. Request the corresponding authorized secrets by name only.
  Provision separate private files readable by the MCP service user (UID
  1000 by default), mode 0400. Remove secret values from the environment
  before invoking Bazel. Only MCP receives these read-only mounts.
  Without both files this setup has no authenticated legal providers.
  A tool attempt alone proves no legal citation. Record verification
  failures separately from retrieval and drafting performance.

```sh
bazel test --config=ci --config=release --config=ci-test \
  --strategy=TestRunner=local --noremote_upload_local_results \
  --bes_backend= --nocache_test_results --flaky_test_attempts=1 \
  --test_env=GALADRIL_PUBLIC_CORPUS --test_env=GALADRIL_DRAFT_MODEL \
  --test_env=GALADRIL_LOCAL_REDACTION --test_env=GALADRIL_OPENAI_KEY_FILE \
  --test_env=GALADRIL_TRIAL_NUMBER=1 --test_timeout=1800 \
  //tests/e2e:valdorne_test
```

Keep remote execution enabled on the isolated BuildBuddy runner. Disable
the inner journey's build event stream as shown above. Disabling result
caching alone can still publish test logs and undeclared outputs. Verify
the output path with a disposable probe first. Before the runner is
destroyed, encrypt the trial directory and log to the evaluator's public
key. Export only ciphertext, byte length, digest and bounded counters.

If the runner hosting Docker lacks native sandbox support, use a disposable
BuildBuddy Linux checkout with a separate Firecracker compiler. Prefix the
Bazel command with `bash tests/e2e/law_document/with_renderer.sh` and add
`--test_env=GALADRIL_RENDER_DIR`. The wrapper handles one explicit trial.
The forwarded spool enables a background build of the compiler target while
the client is working. The checkout must initially contain no render input.
Pass the pinned artifacts as an absolute `--distdir=/path/to/dist` argument.
No other client flags are forwarded. The test only runs after a projection
arrives, with its own single-use receipt. A preparation failure fails the
wrapper even if the client returns success. Lexical-only preflights omit
the spool flag and skip preparation. Include the overlapping work in the
journey clock and measure request-to-receipt latency separately.
The synthetic projection test can also submit a companion motion through a
separate, single-use directory with its own receipt. A retry cannot use the
first job's directory, PDF or hashes. Use only with approved synthetic inputs.
Bazel sends the public projection
and retrieves the rendered PDF through its action store. The dedicated test
has networking disabled and receives no provider secrets or model answers
apart from the rendered public fields. The caller checks both hashes and
inspects every page again. A timeout or refusal ends the trial.

Run three isolated jobs, replacing the trial number with 2 and then 3 after
the first job succeeds. Preserve the original
trial directory names. A single job never qualifies a run. With no selector,
the target runs the three fresh deployments in sequence.

The same logical user ID in two independently provisioned tenants stresses
tenant scoping. The secondary mailbox stays in the isolated Utils store.
A random control file exercises the secondary Library and warms its search
caches. No live mailbox, SMTP dispatch or judicial submission is used.

## Time and disclosure budgets

The user-facing stopwatch starts when the deployment is ready. Track runner
queueing, image transfer and deployment separately. Elapsed time is recorded as a
positive integer in milliseconds. The initial qualification ceiling is 600,000 ms per trial, including rendering and revocation. A longer run can retain its evidence as a diagnostic.
Require the complete evidence chain, PDF checks and access revocation
regardless of duration. Infrastructure watchdogs still terminate stalled
jobs. The encrypted mail.json
records source instants and message identities before drafting. Unknown
time zones stay undated. This is a mail chronology, distinct from facts
inferred from documents and linked to the filing. Scribe has up to
12 model requests, 64 tool calls, USD 1.00 and a 480-second drafting watchdog per generation. The metered drafting
overlay reserves 250,000 tokens for analysis and another 250,000 for writing
and verification, including repeated instructions and tool responses. All
workers compete for reservations within their current generation. Unused
capacity returns to that generation. Neither phase can borrow from the other. The title lookup retains its 90,000 token
chat ceiling. Scribe forecasts the next request, reserves a closing
turn, then checks provider usage after each response. Estimates can differ
from billed usage. Do not waive a provider-side overshoot. Neither ceiling changes the number
of messages or document excerpts exposed to the writer. The test records
the original mission digest separately from the format and tool protocol.
A separate, isolated title lookup has a 210-second polling limit including
repeated live GOL authorization checks. The attempt after revocation
must fail before inference. Usage and cost come from
Scribe's cumulative activity records. Unknown charges remain null.

Only the live fixture exports numeric context samples. Each `ctx budget`
line lists estimated instruction, Skill, tool, history, evidence and media
tokens, the calibrated forecast including headroom, cumulative cache reads,
reserved tokens, output allowance and a final-turn flag. Each `ctx totals`
line reports actual input, output, cached input and elapsed milliseconds.
Keep the analysis, drafting and title lookup counters separate. Cached input is a subset
of input. Never sum cumulative snapshots. The attribution measures visible
payloads before provider framing. Specialist missions count as Skill text.
Use the same model, effort, mission, protocol, retrieval settings and limits
for paired comparisons. Keep a failed baseline in the report and distinguish
failure time from successful delivery latency. A recorded search tool call
alone does not demonstrate a verified citation.

### Closed-record comparison

The Scribe workflow test has a separate, explicitly billable mode. Build
`//machine-learning/scribe/tests:workflows_test` in the isolated runner with
`--remote_download_outputs=all`. Only after the build, stream the private
OpenAI key file into the executable's standard input with `--live-pair`.
Never pass the key as a command argument or Bazel setting. Ordinary tests
use a deterministic function model and do not read credentials.

Both arms run the same synthetic packet and final criterion with
`gpt-5.4-mini`, medium effort, eight calls and 32,000 total tokens per arm.
One arm makes a direct assessment. The other requests parallel factual
and adversarial reviews, then releases those two findings to the assessor.
Order alternates between packets. The comparison measures this particular
delegation decision. It does not evaluate autonomous task selection, source
discovery, GOL persistence, legal drafting or PDF production.

Each PAIR line gives case, distributed flag, requests, input, cached input,
output, reported USD cost, elapsed milliseconds, strict conclusion and format
match, correct citations, distinct citations and expected citations. The
scorer sees only the final report. The model receives neither the expected
answer nor the list of expected identifiers. Raw responses are not exported.

The coordinator stores completed question keys in dependency order. A resumed
run reads the corresponding generation-scoped checkpoints and rechecks the
role binding, inputs and report identity before admitting a finding. Reopening
uses a new question key. Invalidated descendants remain in the audit history.
An absent or changed checkpoint stops recovery.

The disposable qualification also reports provider counters (exact-read
attempt, rate limited, unavailable or rate limited) and selected-fact latency
in milliseconds followed by an outcome code. Codes 0–6 mean verified, timeout,
transport failure, access denied, other HTTP failure, invalid response and
revision, digest or field mismatch, respectively. All failures leave the
selected value unavailable. Never infer absence of supporting law from a
rate limit or an unverified shortlist.

### Evidence retrieval

The host searches all authenticated primary mail using normalized headers,
unquoted body, attachment names and extracted spans. Utils computes BM25
on this account only. The optional Library expansion uses documents with at
least two query terms (one for a single-term query). It selects at most
256 additional terms by document relevance and inverse mail frequency.
Two distinct expansion terms must match before a mail receives indirect
credit. Its score includes half the indirect score and at most half the
best original score of another message in its thread. This is a single
pass, so repeated replies cannot recursively amplify one another.
The related-mail v1 Utils fixture adds a separate, one-hop contribution when
thread ranking is enabled. Up to eight directly matching conversations supply
terms from subjects and unquoted bodies and addresses from From, To and Cc.
A distinct conversation can qualify through shared distinctive vocabulary,
selective participants or both. Library hits, attachment-only matches and
newly discovered conversations cannot seed further expansion. The host builds
the signals from the authorized primary account for each query. The direct
BM25 inputs, Library weighting, admission limits and scoring rules are unchanged.
Historical runs retain their original wheel and rankings. The synthetic
cross-thread regression does not establish recall on Valdorne.

The budget counts all admitted messages, including those never returned
to the model. Freeze the first 50 results for scoring. Later questions can
search all authorized messages and original attachments. Meter at most 120
distinct disclosed messages across all requests. New identifiers are appended
after the initial ranking. The judge rejects changes to that ranking.
The ownership project retains originals and separate mail records. Integrity
and replay probes run once per project and MIME type, plus the foreign marker.
Every upload still uses signed staging, checksums and commit verification.

The isolated writing project contains a maximum of 200 subject characters
and 800 body characters per selected message, its date and short references.
It excludes sender and recipient fields, message identifiers and thread IDs.
BM25 selects at most two matching spans of 1,200 characters per document,
up to twelve documents for the initial window. On follow-up, interleave the
questions across the full index. Project up to 24 matching originals per
window and check matching mail passages beyond the initial prefix, including
previously seen messages. Only this project exposes pseudonymized text through
document_search. No raw file tool is available in this context. Each published
private batch must carry the pseudonymization receipt. The GLiNER worker
runs locally on the executor. Indexing has no inference provider, embedding
catalog entries, graph extraction or retry for missing vectors.

The original comparison used 250,000 tokens and 8,192 per request. Keep
that baseline separate from the intermediate 300,000-token profile and
the pooled profile. For gpt-5.4-mini, the pooled profile enforces the
[provider limits](https://developers.openai.com/api/docs/models/gpt-5.4-mini)
of 400,000 tokens in context and 128,000 generated per response. No smaller
fixed output allowance applies to this project's structured research.
Never infer spend from these ceilings. Consult the observed totals.

The live profile opts into structured output reservation. Research and
review use medium effort. Only a reserved final synthesis can use low effort.
Check for `ctx reservation 1` before attributing a result to this change.
The `ctx reasoning` counter is a subset of output. Keep this variant separate
from the constant-medium comparison and check evidence before scoring.

The writing project declares an application/json output shape containing
field types only. The trial records its digest separately. It supplies no
example answers, source choices or conclusions. A provider schema cannot
replace validation by business_submission, business_references and the
independent evaluator. Never complete or repair a partial generation by hand.

### Case and document ownership

The court and two parties are operator-confirmed test inputs. Court selection
is not independently scored. The simulated day comes from the pinned input
manifest's mission. An ambiguous date fails before inference. The harness
opens the Case and Proceeding, links the Court, parties, capacities and
appearances and reads those exact revisions again before saving the filing.
The case label describes the exercise. The subject prefixes the designation of
the contested act with the requested remedy. The trial omits the unsupported municipal street address. The owner provides the representatives. The Party and Appearance records hold the
public seat, capacity and representative. The vault fixture supplies the
claimant's raw address at binding time. The owner selects the party kinds
and confirms the place of signature. An omitted place produces the date alone.
The test signer is a late-bound fixture in the isolated renderer.

The harness selects the installed writing and case-law specialists. Scribe
applies their permitted instructions to the final structured response. Sealed
instructions remain private to the reviewer. Dated events are private assessments with original provenance.
The author supplies a separate narrative with a page citation in each paragraph.
A search receipt only binds a page when its excerpt is unambiguous in the
original. This checks transport of the marked passage. It does not show
that a reader saw the entire page or correctly interpreted its contents. Admissibility and at least one supported branch of the merits
are required for this annulment trial. The renderer omits unused branches.
Each supported ground has its own heading and reasoning. The conclusions
are an ordered list of requests, numbered by the class. These constraints do not determine
which arguments succeed or whether any legal proposition is correct.

The host binds referenced documents to their authorized Library originals.
The structured answer must supply one descriptive caption per cited original.
An explicit production decision and reason accompany every caption. Only filed originals are numbered. A caption cannot add a source or change its position. Raw file names stay
in the receipt and never act as fallback titles. Reject missing, duplicate,
unbound or technical captions. Number exhibits by first citation across
events and grounds. The writer cannot change the party and court fields.
No working aliases may enter public prose. Validate each request separately
before rendering. The first request in this protocol seeks annulment.
Reject unspecified fees and never fill in a missing sum. The evaluator repeats
this transformation from the raw answer and frozen receipt. Message references
retain their original links independently from the document inventory.

Only timeline entries and exhibits related to the selected filing enter the
private projection. The trusted compiler fills `pieces.tex` with escaped text.
The class prints the explicit page callouts in the authored paragraphs.
Filing.body stores the canonical law.prose/1 representation with typed
references. Reopen it with the same page pins to compare rendered variables.
Keep reasons for exhibit decisions in private Positions outside this filing.
The trial uploads up to four independent messages at a time and binds aliases
in admission order after the group completes. A failed upload stops the group.
A fresh trial never inherits a previous ranking, receipt, chat or GOL graph.
The test reads the PDF back and checks the order of its main sections,
the requested discussion headings, evidence callouts and continuous pagination.
For numbered pleadings it also compares every item between the relief formula
and the signature against the ordered public GOL projection. An item repeated
in the discussion cannot compensate for a missing request. Keep the mandate
check upstream, since a PDF can faithfully reproduce an incomplete draft.
Check pagination on the original pages before excluding a matching running
footer from the prose comparison. Preserve numbers, deadlines and conditions.
It renders before the isolated title lookup so a late failure leaves a
diagnostic PDF. Only a complete sealed journey is eligible for grading.

Keep the initial ranking frozen. M01 and D01 denote the first admitted
message and document. Both the solver and offline evaluator resolve the
same short references using the ordered receipt. The writer cannot reorder
results, add evidence or choose raw source IDs. GOL creation resolves document
links against authorized originals. A separate conversation uses an explicit
per-revision transfer of the title alone. The isolated external test sink
admits the Legal compartment for extraction only and excludes Mailbox.
The test revokes grants and checks that a second request is refused.
The compiler uses a synthetic late-binding authority for signature and
address fields. The native worker and TeX isolation are real.

## Knowledge and delegation

Both phases use the REP and procedure specialists. Research additionally
selects facts, statutes, case law and objections. Drafting selects writing.
A selected specialist does not prove that a worker ran. The sealed defense
and independent review require their own execution evidence.

Run a fresh isolated stack for each architecture with
`--test_env=GALADRIL_RESEARCH_ARCHITECTURE=single` (default) or
`--test_env=GALADRIL_RESEARCH_ARCHITECTURE=adaptive`. The latter enables
delegation for independent, specialist or adversarial work. An unavailable provider suspends a delegated question and its dependents. Resubmit the same scope after the retry time to resume. Completed sibling checkpoints retain consumption and findings. Record actual worker phases. Do not compare
a run without delegation as evidence of multiple agents. Match the provider,
model, date, limits, mission, schema and protocol hashes. No oracle, grading
outputs, conversation history or previous answers are mounted.

The inquiry links positions to conditions, contrary documents and open
questions via CaseFacts and to versioned ResearchNote records via CaseResearch.
Each question has its own projection. Recheck access and revisions for its participants before indexing the bounded proposal under private processing. Only closed validation codes and aggregate counts may enter diagnostics. No private GOL
record is copied into a prompt. The model consults the original evidence by
asking for another scoped search.

Indices count distinct messages and extracted originals. Retrieved counts
cover authorized projection candidates. A transmitted source needs a random
marker inside an actual search hit in a completed provider request. This is
a lower bound on transmission, never a claim about comprehension. Exploited
sources are the union of provenance links from propositions, grounds and
events. Count filed exhibits separately. Authority receipts bind a successful
official lookup and the stated validity interval. They do not prove the
material applicability of the holding or the accuracy of paraphrased prose.

A search can open the first canonical Légifrance hit through the same
delegated MCP authorization. The child consultation is counted in MCP
attempts. A model tool invocation includes at most one such extra read.
In the disposable live service, only public version metadata enters the
temporary catalog. The host checks catalog fingerprints against the set
of consultation receipts before binding identifiers. The model supplies
no official labels or validity intervals. Missing or out-of-period leads
cannot be cited. An inquiry with no verified basis stops before drafting.

Each issue stores an original once. When the same document appears on
both sides of an issue, the supporting and opposing assessments each
retain their link. Every alias still requires a delivery receipt.

The temporary title lookup polls less frequently because each read
rebuilds the authorized projection. Its 210-second observation limit
is independent of the total journey time.

## Separate evaluation

Stop the deployment before grading. Move only complete trial directories to a
separate, trusted evaluator. Each trial holds the raw answer, generation
receipt, proposed ranking, chronology, evidence and grounds, search results,
GOL records, document projection, PDF and page renders. The browser suite
writes the Studio and Pengolo screenshots under results. A missing journey.json
marks an incomplete trial. Hashes detect unintended mutation within a trusted
run. They are not signatures or proof against a malicious producer.

Set RELEVANT_GRADE=1 and CRITICAL_GRADE=2 for the v2 protocol.
Keep the reference ZIP outside the trial tree. On the evaluator only, run

```sh
docker pull python@sha256:b47659d21a60135f52f162f9a9234784dcef99bdbaf6cd57c8486bfd0eddb29d
bash tests/e2e/score_business.sh "$RUNS" "$REFERENCE_ZIP" \
  "$RELEVANT_GRADE" "$CRITICAL_GRADE" > comparison.json
```

The read-only, network-disabled judge accepts three distinct chat receipts
for one mission and one architecture. It requires the same packaged
skill fingerprint, phase assignments, schemas, model, effort policy
and limits across all three. Fingerprints identify installed inputs.
Actual instructions, model cache reads and delegation require separate
observations. Shorter or mixed runs can only be reported as diagnostics.
The judge returns aggregate metrics only. Exit 0 requires at least
85% recall and a complete initial journey within 600 seconds in every trial. The target is 90%. Precision, F1, average precision,
binary nDCG@50 and critical recall use the full relevant pool. The two lexical
service probes return up to 20 hits each. Their metrics describe restricted
search results and cannot replace the final ranking. Compare the original
and GOL-linked scopes.
ESKG expansion only runs in the associative search path. Vector, hybrid and
associative comparisons are unavailable in this deployment.

Facts and grounds can cite either authorized mail or selected originals.
A document reference never enters mail ranking. All dated citations remain
in the denominator. The judge reports document citations separately, giving
them no credit in the reference mail date comparison.
A source date match is a diagnostic only. Review event chronology, attachment
support, missing or contradicted facts, preservation of procedural roles,
serious and alternative grounds, objections and remedies separately. Check
the full official decision or article, the applicable version, quotation and
scope for each authority. The runner must provision the optional legal provider credentials.
A tool invocation alone does not establish verification. Record unavailable
providers, missing evidence and unresolved issues explicitly. Inspect every
page render and both screenshots before accepting legal or visual quality.
CPU and memory are Docker samples after generation. They do not measure peak usage.
Report both generation usage receipts. Infrastructure cost remains unknown
without billing data.

## Review and adversarial qualification

The public mission determines an ordered list of owner objectives. The
model cannot replace this list. Each decision retains a numbered request
or records a motivated dismissal or deferral. Surface all unresolved
objectives to the owner. The judge independently pins the list, replays
the binding, and checks the ordered disposition against the GOL projection.
No automated check decides whether a legal justification is persuasive.

Fact status, reason, date, service and timeline kind come from distinct
validated fields. Evidence assertions name the supported field. Internal
positions carry issue, objection, gaps and assessment. Their authority
edges follow the explicit paragraph and the writer's verified citations.
The single position of the filing indexes the printed sources for the
renderer. It does not assert that every source supports every request.
The current fixture uses law.core 0.10.0. Preserve earlier installations under
their own pins. Do not copy a linked filing or a receipt across installations.

On restart, pass the ordered private assessment IDs from the authorized
delivery journal to Cabinet.restore_history with the original party scope
and an aware observation time. Feed its result to Incoming.history. Pass
only the selected relevant prior assessment IDs in Incoming.previous.
For judgments, include the separate receipts of the submissions for review.
Each receipt is bound to the exact filing, request and decision roles.
The monitor reauthorizes the series and reconstructs its calendar before
returning. It rejects a missing intermediate event even if no deadline
changed. The caller must pin the latest known tail. An earlier valid prefix
cannot prove that a later act never occurred. Reviews predating history
digests remain readable and require independent verification for resumption.

The synthetic pleading_projection_test exercises this restart on actual
records with scripted specialist responses. The private position, its
history digest and proposed actions stay outside the court packet.

The private v3 schedule is never mounted in a worker. Advance the court
at each notice and submission, export only the authenticated side's packet
and keep an append-only history. The operator verifies every pin. Future
notices, private analysis, and independent grading stay outside the packet.
Use the separate 3.1 schedule to distinguish limited production and general
reopening. A simulation yields mutation plans. Live persistence requires
a separately authorized session and a successful revision readback.

The deterministic targets are business_review_test, valdorne_court_test,
valdorne_exchange_test, valdorne_history_test, valdorne_incidents_test and
valdorne_incident_history_test. Keep v2 historical results in their original
scope. A three-by-three experiment additionally requires identical opposition,
three distinct trials per arm, and independent legal review.
