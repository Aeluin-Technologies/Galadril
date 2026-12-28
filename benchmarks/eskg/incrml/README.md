# IncRML version replay

The public release is [Van Assche et al., IncRML 1.0.0](https://zenodo.org/records/10171157)
under CC BY 4.0 as declared in its [catalogue](https://zenodo.org/api/records/10171157).
Keep the authors' attribution and upstream source conditions. This harness
projects the supplied sources into keyed observations for a separate control.
It never executes code, mappings, commands or tools found in archives. Do not
redistribute inputs or treat the release license as permission for another use.

## Worker procedure

Run on BuildBuddy Linux x86-64 only from a clean, recorded Git revision.
Use the same flags for each target and retain invocation, action IDs, actual
executor identity, image digest, CPU, memory, filesystem and I/O evidence.
Use a fresh worker for independent timings. Explicit target names are required
for the external-data actions.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/incrml:baseline_test \
  //benchmarks/eskg/incrml:source_test \
  //benchmarks/eskg/incrml:controls_test \
  //benchmarks/eskg/incrml:materialize_test
```

Replace the labels with one of `//benchmarks/eskg/incrml:bluebike_inventory`,
`:nmbs_inventory`, `:vvc_inventory` or `:kmi_inventory` for catalogue capture.
`:gtfs_inventory` inspects the Madrid scale-1 ALL release separately.
Confirm access rights, licensing and worker budget in advance. For each
archive retain the published size and MD5, measured SHA-256 and structural
inventory. Verify the SHA-256 independently before pinning for replay.
Any network denial, malformed member, truncated release or missing digest
makes that capture unavailable. Never substitute generated samples.

| Population | Releases | Change semantics to preserve |
| --- | ---: | --- |
| BlueBike | 1,440 | Latest station state. Detect available-bike changes and missing stations. |
| NMBS | 7 | Latest GTFS tables. Composite record keys, modifications and withdrawals by comparison. |
| VVC | 28,761 | New message instances. An out-of-service board signals deletion. |
| KMI | 144 | Historical sensor measurements identified at creation. No inferred deletion from missing history. |

[The paper, §6.1.3](https://www.semantic-web-journal.net/system/files/swj3674.pdf#page=17)
describes the source semantics. Keep the 30,352 releases in four independent
series. The first is the base in each series and the other 30,348 positions
are updates, including genuine repeats. Report base, updates and total
separately. Never identify the authors' CHANGE archive with a raw change log.

## Bind a source projection

The worker writes a JSONL inventory per archive under
`TEST_UNDECLARED_OUTPUTS_DIR`. Each row contains the member path, size and
SHA-256 of its full uncompressed content. Use only a successful capture.
Cross-check those identities and the authors' source schedules against both
archives before approving any plan. Physical TAR order and modification times
cannot establish a publication sequence. Check that the selected records
represent complete, scope-matched snapshots. A reused body at a later instant
must occupy its own position in the schedule. Different archive paths are
allowed when the selected source bytes match exactly.

[release.py](release.py) binds each admitted population to the two archive
SHA-256 values and a fixed projection. The worker verifies published MD5, size
and SHA-256 before opening the TAR stream. Release positions are sorted by
the producers’ local timestamp labels, without assuming a UTC offset. Require
one mapping per timestamp and compare the resulting roster with the exact
ordered mapping basenames in metadata.json. Read the mapping names only.
The independently captured ALL and CHANGE sequences must match on every
timestamp, selected table and SHA-256 of the entire selected member, before
timing any replay. The evidence includes a canonical manifest digest.

* BlueBike uses all 1,440 JSON releases and observes bikes_available by id.
* NMBS covers the seven daily GTFS releases. It projects trips, routes,
  stops and service calendars under table-qualified primary keys. It excludes
  stop times, overrides, transfers, exceptions, translations and agency rows.

* VVC selects the confirmed publication timestamp on each in-service board.
  The XML control requires a fixed board roster and explicit service flags.
  The projection observes publication identity and service, omitting message text.
* KMI expects immutable observation IDs. Only the SHA-256 digest of the
  NUL-delimited ten non-FID fields is journaled alongside each station and timestamp pair. Missing
  historical measurements invalidate a full-history projection.

The compact profile reader caps projected rows across releases at 20 million
for BlueBike and NMBS and 100 million for VVC. KMI admits up to two million distinct station and timestamp pairs. It accepts up to
256 MiB per weather source and 128 MiB for other members. The alternative generic plan reader supports independently enumerated
member rosters in `<prefix>.plan.json`. Its contract is in [source.py](source.py).

* Set `record` to 10171157 and `prefix` to the selected population.
* List the complete projection in `tables`. Each entry has a unique `name`,
  a `kind` of `csv` or `json`, ordered `keys` for identity and ordered `values`
  for observed fields. CSV uses a header and optional `delimiter` of comma,
  semicolon or tab. JSON uses a `collection` array of property names leading to
  the row array. Dotted selectors descend through JSON objects to scalars.
* Supply `all_versions` and `changes`, each with the compressed archive
  `sha256` and chronological `members`. For every position, list one member
  per table in the same table order on both sides. Supply `member`, its
  uncompressed `sha256`, integer `version` starting at zero or one,
  `instant_us` in UTC microseconds and `table`. Instants increase strictly
  across positions and match within each position.

For a generic plan both histories are validated and projected in memory before timing. Each
selected member is limited to 128 MiB and each history to five million rows
across releases. The parser accepts complete CSV or JSON snapshots only.
If an archive uses XML, nested archives, sparse events, different framing or
larger sources, that arm stays unavailable until a reviewed adapter can
preserve its semantics and fit the worker's resource envelope. In particular,
a VVC board's explicit withdrawal requires source evidence. The operation
class checks alone cannot validate that signal.

## Read the evidence

Each replay writes separate JSONL files for the natural series and 28
synthetic controls. The latter rank copied first-release keys by SHA-256 of
length-prefixed seed `incrml-projection-v1`, population, operation and key,
breaking ties by key. Select 0, 1, 5, 25, 50, 75 or 100% of rows rounded to
nearest with ties up. Insert clones a value under a fresh identity, modify
tags the old value, delete drops the key and mixed cycles through those
operations in order. Rates apply to projected records. Fewer than three edits
give partial mixed coverage. Each release row reports the changed and prior
counts. Additions can make the ratio exceed one. It is undefined on an empty
prior state.

The three fixed-policy journals store complete source projections, inferred deltas and
explicit deltas derived independently from adjacent projections. Each release
flushes and synchronizes its journal, including no-op versions. The runner
checks both reconstructed states and exact edit sets against the full source.
Retain the per-position evidence and final initial, update and combined
summaries. The generation cost of explicit edits appears separately and in
the inclusive total. Logical bytes count cumulative framed journal data.
Linux process I/O deltas include writeback accounting and write calls, with
unknown counters recorded as null. Peak RSS is cumulative across the process.
Preparation is timed separately. Prefix comparison occurs outside arm timers.

These single-pass controls qualify only keyed source processing. They cannot
establish engine speedups, isolated arm memory use, device writes, database
durability, authorization, semantic equivalence of RDF datasets or native
change detection. Scored paired trials, original IncRML mapping and LDES
execution, the authors' tool and JAR, and the five-pass replication remain
separate requirements under the
[benchmark protocol](../../../docs/src/architecture/eskg-research/benchmarks.md).

## Availability

Initial archive requests returned HTTP 403. The worker now identifies the
benchmark client to Zenodo. The successful inventories for BlueBike and
NMBS establish source pins. Network status and admission of additional
series remain independent of successful replay and qualification.

## Source-only diagnostics and evidence boundaries

Use `:vvc_probe` or `:kmi_probe` for field names and format diagnostics on
the CHANGE carrier. The separate `:kmi_prefix` diagnostic only requests
the first 32 MiB over HTTPS. It requires the exact published total size in
the range response. A large results file before the first source can make
the prefix insufficient. No range observation can qualify an archive.

The large carriers over 256 MiB use four parallel HTTPS requests over
disjoint 128 MiB spans. The client checks status, byte range and length
on every reply, then verifies the complete file before publication.
`:vvc_all_inventory` and `:kmi_all_inventory` compute the ALL file digest
for independent review after verifying the published size and MD5.
They perform no semantic validation on the archive contents.

The distinct `:vvc_source_replay` and `:kmi_source_replay` targets admit
only the independently pinned complete CHANGE carrier. They apply the
same three journal controls over its original source files and report
`paired=false`. Without the ALL archive they provide no evidence that a
corresponding ALL experiment used those same inputs. They never treat
generated RDF as a raw source or an explicit edit log. Full paired targets
fail closed if the independent ALL pin is absent.

The [preliminary paired source run](https://app.buildbuddy.io/invocation/a55263bc-4f5e-431a-b369-e7a6dee9ef42)
matched selected source members at every timestamp before the additional
ordered metadata check was introduced. The following observations cover
only the natural projections in that run, including the initial load.

| Population | Versions | Creates | Updates | Deletes | Full logical bytes | Delta logical bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BlueBike | 1,440 | 117 | 1,117 | 0 | 4,919,497 | 61,952 |
| NMBS | 7 | 51,066 | 208,324 | 6,713 | 30,079,810 | 34,825,626 |

The NMBS delta journal **grew** versus complete snapshots. A changed record
retains its previous and new value in the delta journal. This result rules
out assuming a storage improvement for all observed histories.

## Timing scopes for actual editions

Each natural history reports three additive scopes. `combined` measures
every publication from already projected records, including the initial
load. `project_and_publish` also charges decompression, validation and
projection of the source carrier. `acquire_verify_and_publish` adds the
entire admission stage to publication instead, including downloads, transport
checks, projection, scheduled source checks and the second carrier when
paired. These two broader scopes each charge common work exactly once.
They include independent explicit-edit generation in the explicit path.
Logical storage counts journal bytes alone. Process counters in the broadest
scope also include temporary carrier writes. Timing sums exclude independent
post-publication equality checks, harness startup and report construction.
Synthetic controls reuse a prepared baseline and report publication only.

## Online choice for complete releases

`adaptive.bin` always appends a first complete image. At a later release
the adapter may inspect only its prior committed snapshot and the new
complete snapshot. It compares current membership independently of both
raw controls and the explicit change oracle. The selector minimizes logical
frame bytes. Time and physical I/O may increase, especially when it both
detects a large change and publishes an image. Report these costs even
when the frame is smaller. This rule must never infer a complete deletion
from an empty partial feed.

Each frame starts with the version in four bytes and an eight-byte
unsigned count. The high bit of the count marks an image. Record fields
use one byte for absence, or five bytes plus the present payload. The
selector sums these exact widths. A complete image encodes every present
key with an absent predecessor. On equal sizes a subsequent delta wins.
A complete withdrawal needs just an image header and no per-key detection.
A repeated empty version uses a zero-length edit list. Neither case
truncates previous history.

`adaptive` includes the independently measured selection cost, encoding,
flush and fsync. `adaptive_select_wall_ns` and `adaptive_select_cpu_ns`
are nested within it. `adaptive_restore` measures a separate reader
advancing through the retained file one frame at a time. Images reset
the recovered state and deltas validate predecessors. Check equality at
every prefix and require the precise encoded length of the smaller raw
alternative after publication. This oracle check cannot affect selection.
The restoration measurement is sequential replay with warm caches.
Crash recovery, corruption resistance and random-access lookup remain
outside the evidence.

## Paired timing protocol

The initial BlueBike and NMBS timings included hashing the reference
snapshot inside the full arm. Discard those timings for comparisons.
The revised run computes the common snapshot commitment once outside
all publication timers. Each report row records its publication order.

For every population, run `<key>_replay`, `<key>_repeat_1`,
`<key>_repeat_2` and `<key>_repeat_3` on separate fresh workers with
the same images and flags. These four passes begin with the same
deterministic permutation for each version, ranking arm names by SHA-256
of UTF-8 `incrml-v1/{version}/{name}`. Rotate that permutation by the
trial number, starting at zero. Each method occupies every rank once.
Keep per-trial observations paired and retain any failed or incomplete
runs. These are balanced timing controls. The paper's separate five-pass
replication still requires its original environment.

## Weather identity and staging

[The worker diagnostic](https://app.buildbuddy.io/invocation/f263912a-b128-4836-bfbf-b68198d9a640)
found 591,532, 591,558 and 591,568 rows in its three complete physical
samples. Adjacent samples shared no FIDs. Every station and timestamp
pair from the smaller sample occurred unchanged in the next. The
diagnostic sampled TAR order and makes no chronological claim.
The KMI projection therefore checks FID uniqueness within a release,
then keys by `(code, timestamp)` and compares the SHA-256 of all ten
non-FID CSV fields in source order. NUL separates fields and is forbidden
inside them. Reject conflicting identities, duplicate observations and
unexplained disappearance. Preserve source-member digests, including FIDs.

The named chronology can differ from TAR order. Stage compressed CSV bodies
in temporary storage by content digest, verifying each digest again on
read. Replay one complete current projection at a time in manifest order.
Charge staging and chronological decoding to both inclusive timing scopes.
Only the initial projection for controls, the active states, the bounded
interned observation index and aggregate measurements survive each step.

Each range has at most four attempts for HTTP 429, 500, 502, 503 or 504,
HTTPX timeouts and read errors. Delays are at least 2, 4 and 8 seconds.
A valid Retry-After header may increase a delay to 90 seconds. Longer
requests abort the acquisition. Each retry
starts at the same offset and rewrites the entire span. Other failures
and response validation errors fail immediately. The digest check still
covers the complete assembled archive.

## Certified cohort control

Run `:bridge_test`, `:bluebike_certified` and `:nmbs_certified` on
BuildBuddy. The latter two first require the same paired source admission
as the corresponding raw replay. Sort first-release projected keys by
SHA-256 of `incrml-gol-v1`, one NUL byte and the encoded key. Assign the
first 16 to fixed slots A through P. The Rust executable receives their
digests and the per-release projected value digests or explicit absence.
No later key may enter the cohort. Python independently computes presence
and difference masks directly from the original projected bytes.

For each selected key, a present original value supports Matches. A present
different value explicitly refutes Matches. Omission supplies neither sign.
Two positive and explicitly refuted rules propagate these signs to Original.
A change between two different non-original values can preserve both atom
sets while changing the evidence. The issuer binds the key and value digests
to source, activity, observation, assertion and justification references.
The test-only pin commits the selection, both compressed archive digests,
the revision and the projected frame. This reuses the benchmark tenant
only within one fresh installation per run.

At every position compare certified atoms to the independent masks,
support sets and canonical manifest, output, postings and certificate to
a fresh rebuild with proof order reversed. Compare adjacent set differences,
require the revision strategy for every successor, check each cited source's
consequences and recover the state from the certificate. Report the number
of checked occurrences, revisions and transitions with logical changes,
and a cumulative commitment digest.

This control covers the first 16 selected keys only. It excludes later
arrivals, all other initial keys, unprojected attributes and source-native
RDF semantics. It checks component evaluation and provenance under fixture
pins. It does not validate production admission, bitemporal journal history,
authorization, activation, distributed durability or end-to-end performance.

## VVC population correction

The published expectation of 28,760 positions did not cover the complete
CHANGE carrier. The [first complete scan](https://app.buildbuddy.io/invocation/a952e25d-8216-4fd8-b312-5cb120a13600)
rejected the planned count after seeing 28,761 distinct source labels
and 28,761 distinct mapping labels. The corrected target includes all
28,761 positions with 28,760 adjacent transitions. It still requires
exact pairing by timestamp and ordered manifest, and both carrier digests
for a paired run. That initial rejection alone establishes neither exact
pairing nor replay equivalence. Retain the original expectation separately
when comparing reported population sizes. Do not silently drop either end.

## Source-only certification cohorts

`:kmi_source_certified` and `:vvc_source_certified` each bind the actual
CHANGE archive digest together with the verified chronological source
manifest digest. They do not claim independent ALL agreement. As in the
paired cohort experiment, report the baseline denominator, 16 selected keys,
the SHA-256 of their ordered key digests and the ordered result commitment.

* KMI uses the verified complete measurement stream and selects the latest
  timestamped measurement per station at each release. The reader compares
  parsed event times within that release, irrespective of CSV row order.
  The selected keys are stations present at the initial release. The
  station comparison excludes all but its current measurement.
* VVC uses the validated roster and service flags. The key is the board
  name and the observed value is its confirmed publication timestamp.
  Only initially in-service boards are eligible. Explicit removal from
  service yields absence. The selected cohort cannot describe all messages.

An update can replace evidence without changing the Boolean answer about
the initial value. Count logical transitions separately from the number
of checked occurrences. The benchmark checks each release, including a
repeat, under its distinct raw commitment.

## Journal verification

The three fixed-policy streams have independent readers and recovered states.
Read every frame after synchronization, outside the publication timer.
Reject unexpected image tags, invalid frames, stale predecessors, partial
reads, offset discrepancies and state disagreement. The full reader
replaces its state at each version. The implicit and explicit readers
apply each delta to their own preceding decoded snapshot. Separate
`fixed_restore` counters mirror `adaptive_restore`.

## Independent ALL source agreement

`:vvc_all_prefix` and `:kmi_all_prefix` are header diagnostics only.
The initial 1 MiB probes identified metrics at the archive root, leaving
the source layout unknown. The strict paired reader found no timestamped
VVC inputs or mappings in its expected `data/shared` directory. That
outcome alone cannot establish that the producer omitted those files.

`:vvc_all_agreement` and `:kmi_all_agreement` verify each pinned ALL
archive and inspect its contents independently. They require a single
timestamped source and matching mapping outside `results` at each
manifest position. Their commitment is SHA-256 over compact JSON triples
of timestamp label, table and SHA-256 of the entire uncompressed source
body. Ordered labels include genuine repetitions. The frozen CHANGE
commitments came from [28,761 VVC releases](https://app.buildbuddy.io/invocation/d7da1dc3-cb04-4e3e-9ed8-cd3fdfe4b36e)
and [144 KMI releases](https://app.buildbuddy.io/invocation/32cbac64-82ba-42f2-b6fd-5b0708d6aca6).
A match establishes selected input agreement only. Output files, mappings,
RDF terms and their semantics are outside this comparison.
