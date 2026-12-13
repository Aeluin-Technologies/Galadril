# Review an evidence candidate

`recours_contentieux_administratif` 0.4.0 exposes two isolated Vision algorithms. Both consume the same
operator-approved projection, `record.raw_payload.review`. Neither can
choose a case, tenant, principal, instance UUID, revision, GOL generation,
network destination or storage location.

| Capability | Result under `algorithm_results` | Use |
| --- | --- | --- |
| `recours_contentieux_administratif.algorithm.review_evidence` | `review` | Compare page-local excerpts, dates, missing headings and opposing readings. |
| `recours_contentieux_administratif.algorithm.propose_evidence` | `evidence` | Submit one `EvidenceCandidate` for independent approval. |

## Publication

1. Build the isolated `//plugins:proposal_linux` image and verify its OCI
   manifest digest. Run `//plugins:administrative_approval` with `--image-digest` and
   the reviewed `sha256:` digest. Use `--existing-catalog` with the current
   catalog on standard input to preserve other approvals. The generator
   refuses changes to a pinned version. Inspect the output before installation.
   Activate `law.algorithm.open_case` 0.4.0 and publish `law.socle` 0.6.0
   before activating both algorithms for the tenant.
   Only the proposal capability carries the Studio application descriptor.
2. Supply a dedicated, authorized JSON source for pseudonymized pages. Mount
   [review.avsc](review.avsc) in the native Intake schema directory alongside
   the host `authz.avsc` and `observation_context.avsc` dependencies. This
   schema uses named references for the host envelope. Intake resolves them
   at startup. A separately approved plugin source would need its own
   self-contained Avro release. No dedicated collector is required.
   The existing Avro namespace `galadril_plugins.law` and fingerprint domain
   `law.evidence.v1` preserve wire compatibility and evidence replay keys.
3. Build the draft from a host-owned source and an approved Scribe alias.
   Configure a dedicated group, topic and tenant-specific source selector.
   Keep the selector, model alias and approval digest out of the input record.

   ```python
   from galadril_plugins.recours_contentieux_administratif.pipelines.triage import (
       review_pipeline,
   )

   draft = review_pipeline(source, classifier=approved_alias)
   definition = draft.model_dump_json(exclude_none=True, exclude_unset=True)
   ```

   Bind every step to the authorized `law.socle` generation in Registry.
   Review the artifact pins and output keys in the compiled definition.
   Equip Vision with isolated workers for `ground` and `propose`, a native
   SLM route for `classify` and a forwarding step for `hold`. Publish through
   the usual Gateway checks. A valid draft alone cannot grant transfer rights.

## Input and interpretation

The trusted producer must first check the actor's current access to the exact
Library document version and the right to transfer the page to this workflow.
Retain the immutable version, original file digest, extraction revision and
authorization provenance in the host evidence record. Use only a reviewed
pseudonymized text projection. A digest supplied alongside text establishes
internal consistency only. The worker cannot verify the original file or
establish that a page belongs to a document.

The following synthetic example produces one input for the native JSON parser.

```python
from hashlib import sha256

text = "Notification du 03/06/2026"
record = {
    "review": {
        "source": {
            "document": document_id,
            "page": 1,
            "text": text,
            "source_digest": sha256(text.encode("utf-8")).hexdigest(),
        },
        "candidate": {
            "kind": "notification",
            "passage": text,
            "start_offset": 0,
        },
    },
}
```

The Library identifier has 32 lowercase hexadecimal characters. Page numbers
start at one. Offsets count Unicode scalar values from zero in the exact page
text, including original line endings. The end is exclusive. A page allows
65,536 characters, a passage 2,048 and a topic 128. A review rejects more
than 64 distinct readings, including detected headings.

For standalone deterministic review, supply `source` and an optional
`annotations` array instead of a selected `candidate`. An annotation uses
the same shape as a candidate. Its optional `topic` must occur literally
in the passage and accompany a `stance` of `alleged`, `disputed`,
`documented`, `corroborated`, `inferred` or `judicial_finding`. These
remain suggested readings. Even a judicial finding requires examination of
the relevant decision and a distinct authorized fact assessment.

The reviewer detects French line headings for courts, references, parties,
filings, notifications, events, potential deadlines, exhibits, grounds,
claims, decisions and facts. It preserves conflicting readings and groups
opposed positions by exact topic. A missing heading is a page-level prompt
to check the dossier. It cannot establish an omission in a complete case.
The chronology orders only single valid dates written as `DD/MM/YYYY` or
`YYYY-MM-DD`. Invalid or multiple dates remain undated. A date mention never
determines a procedural deadline. Use an identified applicable rule version,
dated triggering facts and explicit assumptions for that separate assessment.

## Decisions and recovery

The [optional model-assisted graph](triage.py) requires exactly one selected
candidate. The first step verifies the page digest and quote. Scribe receives
only the quoted passage and its suggested kind under the current GOL transfer
permit. Fallback is disabled. A `consistent` result triggers a second grounding
check and a proposal. An `uncertain` result terminates with the review report.
No branch approves a write.

| Condition | Owner and recovery |
| --- | --- |
| Unknown binding, missing projection, invalid quote or excess budget | Vision rejects the step. Correct and re-admit the input. |
| Revoked transfer, timeout or unknown model decision | The native route fails closed. Inspect authorized execution metadata before retrying. |
| Completed replay | Vision reuses its recorded branch and model provenance. Identical candidate data produces the same key. |
| Uncertain write outcome | The trusted host reuses the same request ID, target, pin, body and expected revision. A different body needs fresh approval. |

The host independently checks the selected page and Library permissions,
obtains the exact `EvidenceCandidate` pin and constructs an `InstanceCommit`.
Submit it via `commit_proposal` with the reviewed Vision output and key
`evidence`. The deterministic key covers the document, page digest, position,
passage and reading. Different interpretations can coexist. Attach a reviewed
candidate to an authorized case through a separate `CaseEvidence` relation.
That link can also identify the proceeding and exhibit. The candidate itself
grants no access to those participants.

`//plugins/tests:law_evidence_test` exercises the generated approval catalog,
actual proposal worker and routing table with synthetic inputs. These tests
do not establish live inference accuracy, a deployed Vision run, a trusted
page extractor or successful persistent writes.
