# Scientific benchmark packages

The [v1 contract](../CONTRACT.md) separates asset preparation, experimental
inputs, method execution and private grading. Only the operator can grant
a capture. No artifact URL, method output or proof record is authority.

Use one private, operator-owned cache with no concurrent untrusted writers.
A lock records the release, origin, licence, byte count and reviewed SHA-256
of each object. HTTPS redirects are restricted to reviewed hosts. Downloads
stream into a private temporary file, verify before atomic publication by
hard link, and recheck the winning regular file on every read. A corrupt
object, symlink, short body, excessive response or unsupported origin is
an error. A new release requires a separately reviewed manifest and a new
experiment ledger. Preserve the old digest to replay prior runs.

For another dataset supply a package alongside the existing adapters with the following artifacts.

1. A versioned manifest and deterministic selection grammar. Define per-case
   identifiers, release attribution, time semantics, independent split units,
   holdouts, missing cells and any conversion to an ordered observation.
2. A private projection for discovery or forecasting. Keep selection names,
   fault cutoffs, target values, station identities and reference graphs in
   the private coordinator. Publish only inputs permitted for the chosen role.
3. An independent reference adapter with pinned code, known-answer controls,
   a frozen prediction schema, denominator and explicit refusal accounting.
4. A reviewed deployment package and tests for authority, replay, cross-tenant
   negatives, provenance and operating limits. Register explicit CLI choices
   and Bazel dependencies. Never import an adapter in the service domain.

RCAEval remains a future adapter. First identify independent incidents and
services, the point of diagnosis, native metric/event/log formats, allowed
topology inputs and the official ranking evaluator. Do not mix incidents
across splits or let filenames disclose root causes. No RCAEval data or
execution is included.
