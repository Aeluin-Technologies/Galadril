# Valdorne qualification

The manual test drives the existing Pipeline E2E deployment. Only Pengolo can
submit the final ordered identifiers, dated assertions, grounds and pleading.
There is no answer import, retry with corrected labels, or fallback model.
A malformed, partial or unsupported generation is a failed trial.

## Presubmit

Run on BuildBuddy with the repository's CI configuration.

```sh
bazel test --config=ci --config=ci-test --config=release \
  //tests/e2e:business_benchmark_test //tests/e2e:retrieval_benchmark_test \
  //tests/e2e:e2e_support_test //plugins/tests:utils_e2e_test \
  //plugins/tests:utils_security_test //plugins/tests:pleadings_test \
  //tests/e2e/law_document:pdf_test
```

These tests use independent, disposable data. They exercise IMAP replay and
access control, evidence limits, scoring, tamper detection and the sandboxed
compiler. Neither the recorded retrieval vectors nor the fixture chat service
can qualify a trial.

## Explicit real-model run

Use an isolated BuildBuddy Linux x86-64 runner with Docker, glibc 2.35, enough
space for the OCI layers and 4.3 GB of public model files. The runner must own
its Docker daemon and bind mounts. The benchmark is manual, uncached and
runs inside that runner. Never mount a home directory, evaluator directory,
model credentials or the correction archive. Keep test outputs private.

Stage only the original SHA256SUMS, mission_agent.md and the files listed by
the manifest under library, mailboxes/traverses/INBOX, mailboxes/traverses/Sent
and mailboxes/levant/INBOX. The loader pins the manifest and verifies every
byte. Do not copy previews, seed scripts or expected results. Provide three
absolute paths on the runner.

* GALADRIL_PUBLIC_CORPUS points to that input tree.
* GALADRIL_LOCAL_WEIGHTS contains Qwen3-Embedding-0.6B-Q8_0.gguf from
  Qwen/Qwen3-Embedding-0.6B-GGUF revision 370f27d7550e0def9b39c1f16d3fbaa13aa67728
  and Qwen3-4B.gguf, the Q4_K_M release of Qwen/Qwen3-4B-GGUF at
  bc640142c66e1fdd12af0bd68f40445458f3869b.
* GALADRIL_LOCAL_REDACTION contains the five files installed by
  `uv run --no-project machine-learning/scribe/tools/install_private_model.py`.
  File digests are checked before the services start. Allow the service users
  to read the public weights through their read-only mounts.

```sh
docker pull ghcr.io/ggml-org/llama.cpp@sha256:5fc51507788384a3ff965ce5a9e970a26e6d2d8a869c10447834c320018f5f2a
bazel test --config=ci --config=ci-test --config=release \
  --strategy=TestRunner=local --noremote_upload_local_results \
  --test_env=GALADRIL_PUBLIC_CORPUS --test_env=GALADRIL_LOCAL_WEIGHTS \
  --test_env=GALADRIL_LOCAL_REDACTION --test_timeout=14400 \
  //tests/e2e:valdorne_test
```

The same logical user ID in two independently provisioned tenants stresses
tenant scoping. The secondary mailbox stays in the isolated Utils store.
A random control file exercises the secondary Library and warms its search
caches. No live mailbox, SMTP dispatch or judicial submission is used.

The host indexes the primary mailbox using Utils and Scribe extraction. BM25
and reciprocal rank fusion preselect at most 120 distinct mail projections
from the mission, attachments and threads. The admission counter measures
what can be disclosed to the solving project. It excludes index construction,
which reads the entire primary mailbox. The 10 separate Library inputs do
not count as mail. A private specialist project receives text through the
pseudonymization pipeline. The ordinary owner-only project holds synthetic
originals and provides the raw search baselines and GOL evidence bindings.

The generated ranking is limited to 50 unique admitted identifiers, each
the SHA-256 of the parsed Message-ID. A timeline or ground referencing
unselected evidence fails. The Gateway allocates GOL identities, the operator
grants scoped transfer permission, and a fresh conversation receives only
the explicitly selected title after consent. The test removes the grants and
requires a fresh denial. The compiler uses a synthetic late-binding authority
for signature and address fields. The native worker and TeX isolation are real.

## Separate evaluation

Stop the deployment before grading. Move only complete trial directories to a
separate, trusted evaluator. Each trial holds the raw answer, generation
receipt, proposed ranking, chronology, evidence and grounds, search results,
GOL records, document projection, PDF and page renders. The browser suite
writes the Studio and Pengolo screenshots under results. A missing journey.json
marks an incomplete trial. Hashes detect unintended mutation within a trusted
run. They are not signatures or proof against a malicious producer.

Choose the two integer cutoffs from the evaluation protocol before grading.
Keep the reference ZIP outside the trial tree. On the evaluator only, run

```sh
docker pull python@sha256:b47659d21a60135f52f162f9a9234784dcef99bdbaf6cd57c8486bfd0eddb29d
bash tests/e2e/score_business.sh "$RUNS" "$REFERENCE_ZIP" \
  "$RELEVANT_GRADE" "$CRITICAL_GRADE" > comparison.json
```

The read-only, network-disabled judge accepts three distinct chat receipts
for one mission. It returns aggregate metrics only. Exit 0 requires at least
85% recall in every trial. The target is 90%. Precision, F1, average precision,
binary nDCG@50 and critical recall use the full relevant pool. The sixteen
service probes return up to 20 hits each. Their metrics describe restricted
search results and cannot replace the final ranking. Compare actual engine,
fallback warnings, graph scores and ESKG links before interpreting a mode.

A source date match is a diagnostic only. Review event chronology, attachment
support, missing or contradicted facts, preservation of procedural roles,
serious and alternative grounds, objections and remedies separately. Check
the full official decision or article, the applicable version, quotation and
scope for each authority. The isolated test forwards no provider credentials.
A tool invocation alone does not establish verification. Record unavailable
providers, missing evidence and unresolved issues explicitly. Inspect every
page render and both screenshots before accepting legal or visual quality.
CPU and memory are Docker samples after generation. They do not measure peak usage.
Token counters are deltas from the deployed inference server. Local model
fees are zero. Infrastructure cost remains unknown without billing data.
