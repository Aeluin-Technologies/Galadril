# Controlled HippoRAG 2 retrieval

This arm exercises the [vendored upstream implementation](../../../../third_party/hipporag/upstream/hipporag/HippoRAG.py)
at `d5c8329422e0a0b834a15874545cb6a74b4f9b26` through the
[Scribe adapter](../../../../machine-learning/scribe/python/galadril_scribe/official_hipporag.py).
The worker checks the module name and SHA-256
`3935854368bb11e960323c31fb3cc67bee9e393079ce522711586d5e643bdb46`.
The supervisor must independently pin the complete runtime and inputs.

Upstream performs indexing, candidate linking (five), graph construction and
retrieval. Scribe provides precomputed embeddings, supplied triples and local
recognition approving the supplied inventory. No ESKG identity links enter
this arm. Independent end-to-end LLM extraction and recognition would require
separate model, prompt, compute and permission commitments.

## Boundary

Use a fresh supervised process for each authorized history and method. The
worker requires its own empty disposable working directory, read-only module
roots and a supervisor that denies access to source, grader and sibling files.
The three path probes alone cannot enforce isolation. Expose this directory on
the Python module path directly to avoid shadowing the upstream package.

1. Pass the supervisor's three distinct probe paths as arguments. Wait for
   `DENIED` before sending data. Never forward diagnostics.
2. Compute `official_client.auxiliary(texts, facts)` before encoding. The
   planner deduplicates extra inputs within this scope only. The worker
   checks the exact ordered plan against Scribe before indexing. Send
   `documents(texts, facts, vectors, extras, profile)` once. Each document
   occurrence has one vector and each unique auxiliary input has one extra
   vector. Each vector carries 1,024 binary64 values in little-endian Base64.
3. Wait for `SEALED`, send `question(query, vector)` once and close stdin.
   Both request constructors include LF. The terminal response is a single
   LF-terminated line. Parse the content without LF via `ranking(result)`.
   Any refusal before sealing ends the attempt without exposing the query.
4. Check the returned permutation length, alias count and graph-use flag
   against the original view. Keep the upstream ordering private. The
   matched ordering sorts equal finite scores by occurrence ordinal before
   any session collapse. An empty inventory exercises ordinary dense
   fallback. Report graph and fallback coverage separately. Charge every
   refusal, including hidden upstream errors and unexpected seed loss, to
   the failed denominator. No repair, retries or partial history.

Scribe limits a view to 256 passages of 16,384 characters each and eight
facts per passage with 256 characters per field. The protocol permits at
most 6,144 additional embeddings. The supervisor owns authentication,
resource accounting, token budgets, cleanup and evidence mapping. Synthetic
tests demonstrate transport and retrieval behavior only. They provide no
LongMemEval score, production sandbox qualification or evidence of
superiority.
