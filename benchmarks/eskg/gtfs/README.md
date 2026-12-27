# Madrid public baseline

[Powered by CRTM](https://www.crtm.es/). Historical, derived transport data.
Preserve the [CRTM terms](https://www.crtm.es/licencia-de-uso/), original
dates and notices. No endorsement or current timetable is implied.

This harness prepares the [frozen study](../../../docs/src/architecture/eskg-research/benchmarks.md).
It inventories [Chaves-Fraga et al., GTFS-Madrid-Bench](https://github.com/oeg-upm/gtfs-bench/tree/f391cf3d3594eb1671ae6f85e619036cdab3915c)
(Apache-2.0 code). The 43 records in `source.tsv` are Git object names,
byte sizes and paths from the [pinned public tree](https://api.github.com/repos/oeg-upm/gtfs-bench/git/trees/f391cf3d3594eb1671ae6f85e619036cdab3915c?recursive=1).
They include the SQL seed, composer and header metadata, schema files,
mapping set, 12 simple and 18 complex queries. For the raw input targets, no script, jar or SQL
statement from that archive runs. The tests read explicit named members
only. A changed or missing Git object fails acquisition.

## Execution

Use BuildBuddy Linux x86-64 on a recorded clean revision. Keep both
external-data targets on the disposable Firecracker image pinned in
`../worker.bzl`. The external network is needed for public GitHub and PyPI
assets. Do not mount operator secrets, private fixtures or working copies in
these actions. Keep invocation, action IDs, actual CPU, memory, I/O, image
and output records under the study's evidence policy.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/gtfs:source_test //benchmarks/eskg/gtfs:scenarios_test \
  //benchmarks/eskg/gtfs:materialize_test //benchmarks/eskg/gtfs:successor_test \
  //benchmarks/eskg/gtfs:inventory \
  //benchmarks/eskg/gtfs:madrid
```

`inventory` reports the archive SHA-256, verified object count, query
roster size, planned matrix size and native wheel identity. `madrid` uses
[PyOxigraph 0.5.14](https://pypi.org/project/pyoxigraph/0.5.14/) from
[Oxigraph](https://github.com/oxigraph/oxigraph/tree/v0.5.14), available
under MIT or Apache-2.0. It accepts a single CPython 3.13 GNU/Linux x86-64
wheel with the exact PyPI URL, size and SHA-256 pinned in `inventory.py`.
Only the checked native extension is loaded in the isolated action.
No installation, dependency resolution, entry points or upstream Python
startup hooks are needed. Keep upstream notices in any authorized redistribution.

## Interpretation

* The SQL seed predates VIG expansion and generator cleaning. This is a
  separate raw input baseline. It cannot certify generated GTFS-1, 10 or
  100, source adapter interchangeability or an ESKG implementation.
* Apply the frozen CSV RML templates to the raw named columns. Retain SQL
  nulls separately from lexical values. An equality join can yield multiple
  distinct parent subjects. The 85 predicate-object maps produce 86 rules
  because the trip service predicate has two parent mappings.
  Collapse repeated child subject and join keys per rule before expanding
  parent subjects. This retains RDF set semantics for the 58,540 SHAPES
  records. It cannot certify occurrence-level lineage or duplicate counts.
  Oxigraph reads the Turtle mapping and evaluates
  SPARQL on the emitted RDF. This closed projection needs independent
  validation against RMLMapper and Jena before becoming an answer oracle.
* Read the root query templates directly, including q12 in the simple
  directory. Parameter choices belong to this study. Use the first lexical
  agency and route keys, one day after the earliest calendar start, 40.4
  for both latitude thresholds, the pattern `a` and 1900–2100 as date
  bounds. Retain actual bound query digests, variable order, binding counts,
  bag and ordered digests, first answer time and elapsed enumeration time.
  Bag commitments preserve unbound columns and duplicates. Absolute order
  may vary within ties. No observed process timing is an acceptance score.
  Per-phase process counters report cumulative user and system CPU time,
  Linux peak RSS, block operations and scratch capacity. These include
  preparation and cannot stand in for per-query attribution.
* `matrix()` enumerates 2,520 intended cells over three scales, ten
  distributions, seven rates, four operations and three feed contracts.
  The executable change control projects the route key, service key and
  Monday bit, and trip/route/service binding. It tests snapshot detection,
  signed row application and partial upserts followed by a complete
  checkpoint. Ranking uses the length-prefixed UTF-8 seed `eskg-study-v1`,
  population, operation and key. Zero-based residues 0, 1, 2 clone, edit and
  delete respectively. A shared edited calendar splits only once when an
  unedited trip still references it. A mixed cohort smaller than three is
  labelled degenerate. The successor expansion follows stop times, frequencies,
  calendar exceptions, shapes and parent stations. This source-level control
  cannot establish full successor materialization. Upstream positive-rate
  selection overshoots by one on integral products. At 100% its distinct
  selection loops for delete and modify cannot terminate. Preserve that
  upstream limitation separately from the deterministic extension.

## Publisher generation and successor replay

Use the same remote-only flags above, with explicit targets. Start with
`//benchmarks/eskg/gtfs:generated_test`, `:control_test` and `:generate_1`.
Run `:generate_10` and `:generate_100` separately. The inventory targets
check the ten CSV members and count rows without accumulating the whole
scale in memory. They do not measure SPARQL.

The [publisher's Docker repository](https://hub.docker.com/r/oegdataintegration/gtfs-bench)
and [GitHub generator](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/generation/generate.sh)
are separate trust inputs. The pinned amd64 image digest is
`sha256:f7b93f4491de1dfc58d4d86d1bbf61137046aea3a2e2b78c098fed35e6d8b460`.
The worker pulls this immutable image. Inside a network-disabled container
with no host mounts, verify the embedded commit and clean generator tree,
start the image's seeded MySQL service, run VIG 1.8.1 with the selected
scale, then run the official cleanup and header scripts. The wrapper
checks failures at each step and bypasses the interactive composer.
These steps use the image's original dependencies. The container does
not receive credentials or the private repository. Digest checks ensure
artifact identity but do not prove upstream publisher signatures.
Keep generated files in disposable worker scratch. Compare each CSV hash
before comparing runs, since the VIG scale is not a content identity.

Run `:raw_replay` for the unscaled seed and `:scale_1_replay` for the
generated scale-1 CSV when its generation checks pass. The latter runs
the generator within the same action. It interprets empty CSV fields
as absent, preserving row multiplicity. Fail on missing keys or invalid
references. The existing `:madrid` action remains the original raw
baseline with its own emission order.

For each replay, freeze parameters on the original input, evaluate the
base and 28 single-step successors and run 30 SELECTs per graph. Repeated
zero-change cases and edits that round down stay in the report. Each
case produces a JSON Lines file in the test's undeclared outputs with
query identities, variable names, binding commitments, counts and times.
The summary logs the number of reconstructed and retained map outputs.
The three delivery modes are verified on the change projection. The
full RDF rebuild happens once per successor, never counted three times.

The reference path re-evaluates all 86 object rules against complete
source rows and loads a new graph in Oxigraph. A second implementation
uses in-memory SQLite equality joins and separate term rendering for the
initial population and every rule whose source or parent table changed.
It reuses immutable commitments from the original baseline for all other
rules. Compare the number and SHA-256 of sorted distinct N-Triples per
rule before any query. This detects dirty-map omissions, join and output
differences under the shared parsed mapping. It cannot test the shared
mapping parser, independent SPARQL semantics, engine integration or
durable incremental performance. The source change generator and
independent control do not alter any Galadril production path.

## Scale 10 and scale 100

Run `:scale_10_base` first, then the independent `:scale_10_create`,
`:scale_10_modify`, `:scale_10_delete` and `:scale_10_mixed` shards.
Each operation regenerates and checks the same base before its seven
successors. Count the repeated bases only as reproducibility checks.
All ten CSV hashes per scale are fixed in `generated.py`. Each replay
at this scale requires at least 8 GiB of free scratch. It bulk loads
each graph into a fresh Oxigraph store and spills sorted answer
runs at 128 MiB of serialized bindings, up to 384 runs. The merge retains
duplicate rows and the in-memory digest convention. The source rows and
distinct triples for one mapping rule still use memory.

The `:scale_10_memory` calibration requests six compute units
and bulk-loads into an in-memory Oxigraph store while retaining the same
bounded external sort. The scale-10 operation shards and format runs use
this mode. Compare result commitments with the `:scale_10_base` disk control.
Keep storage modes and resource classes explicit in performance reports.

Run `:formats_test`, then `:scale_100_sql` and `:scale_100_mixed` as
separate remote actions. Both regenerate all ten CSVs, verify the scale-100
content hashes in the container and run the [publisher's MySQL loader](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/utils/mysql5.sql).
The script's hard-coded directory `/data/datasets/sql/1` and database
`gtfs1` contain only verified scale-100 files and their import. Require
all ten row counts and a grouped count of stop visits for each route
through TRIPS and STOPS to match a separate CSV computation. This does
not verify SQL coercions outside these keys, including decimal and date
conversion or exception-type normalization.

The mixed action tests the four-table projection of rotation offset 4.
Use ROUTES from MySQL, TRIPS from XML, STOPS from CSV and STOP_TIMES from
JSON. Run the [composer converters](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/composer/app.py#L455-L476)
in the same pinned image. To bound parser memory the JSON source is
split before conversion into 20,000-line parts with repeated headers.
This requires single-line STOP_TIMES rows in the frozen input. No payload
is extracted into the working tree. Verify parent keys and grouped counts.
This is a base transport comparison only. It does not cover the other
six tables in the rotation, MongoDB, complete field equivalence, all
format profiles, scale-100 RDF generation, edits or SPARQL.

## Converted input materialization

At scales 1 and 10, run `:distribution_test` first and request each
profile explicitly. For example, on a remote Bash client use the same
remote-only flags with these targets.

```sh
//benchmarks/eskg/gtfs:scale_{1,10}_{json,xml,sql,rotation_0,rotation_1,rotation_2,rotation_3,rotation_4}
```

These actions build the complete base graph only. Every action generates
ten CSV files and checks them against the frozen hashes. In the disposable
publisher image, run `csv2all` for JSON arrays and `di-csv2xml` for
`Category/Record` documents in 20,000-line parts. Use the same fixed
MySQL import path described above for SQL sources. Select all columns
of each required table from the local service. Read batch-mode escaped
text with its header and interpret the MySQL client sentinel `NULL` as
absent. This is specific to the locked fixture and cannot distinguish a
literal string of that spelling. Record each converted artifact's digest.
For file conversions require the same row order and values as CSV,
treating empty fields as absent. Preserve the actual SQL values after
import, including date and decimal lexical changes. SQL comparisons
require cardinality and independent mapping checks but do not assume
CSV-equivalent answers.

Read the matching pinned `gtfs-{csv,json,xml,rdb}.rml.ttl` rules for
each source, combining by table within a rotation. The SQL source
projection recognizes the publisher's `SELECT * FROM TABLE` forms.
Neither mapping text nor credentials in the mapping configure a network
connection. Both renderers must agree on each rule before the same
30 SELECTs execute. Preserve the graph and result commitments for
cross-profile comparisons. A successful execution alone does not
establish cross-profile equality.

Run `:sql_audit_test`, then `:scale_{1,10}_sql_audit` for a source-level
diagnostic independent of query execution. Compare the compiled rule
multisets for CSV, SQL, XML and JSON. Pair the SQL import with the same
CSV export on exact keys for SHAPES, STOPS and STOP_TIMES. Reject missing
or duplicate keys and differences beyond the six DECIMAL(18,15) columns.
Check complete row multisets for all other tables. Each `sql_values`
record distinguishes changes in spelling at equal decimal value, rounding
to 15 fractional digits, saturation and other differences. Binary64 changes
are an overlapping diagnostic count. Preserve all original RDF terms
and result commitments, even where numbers compare equal.

Each `rotation_N` uses the table order and offset in `profiles()`. For
the two MongoDB slots it reads the composer's JSON transport with the JSON
mapping. These auxiliary four-format rotations do not implement xR2RML,
live MongoDB joins or the complete five-format cells of the study.

## Networkless MongoDB input

Run `:mongo_test`, then `:scale_1_mongo` and `:scale_1_live_4`. The
`:scale_{1,10}_mongo` actions read all tables from MongoDB. The
`:scale_{1,10}_live_{0,1,2,3,4}` actions use the five original source
assignments with two live MongoDB tables per rotation. Keep them separate
from the `rotation_N` file controls.

The original control attempted the historical [Docker Official Image for mongo 3.6.7](https://hub.docker.com/v2/repositories/library/mongo/tags/3.6.7)
for Linux amd64, digest
`sha256:4ec86590eb438d37ab62fb09fffd7de4b98b4c78a80aafb2e7838c15e3b871ba`.
The modern worker rejected that historical image manifest. Use the same
pinned GTFS container as the generator and pass the vendor Linux x86-64
3.6.7 archive through stdin. Verify its [published SHA-256](https://fastdl.mongodb.org/linux/mongodb-linux-x86_64-3.6.7.tgz.sha256)
`590fb74dc25963136f6120c156b7b6ca31b4c3a082d02ab3056823a7e2d5af38`
before extracting just `mongod`, `mongoimport` and `mongoexport`.
This unmodified [AGPLv3 release](https://github.com/mongodb/mongo/blob/r3.6.7/GNU-AGPL-3.0.txt)
predates the [October 2018 change](https://investors.mongodb.com/news-releases/news-release-details/mongodb-issues-new-server-side-public-license-mongodb-community).
It is obsolete. Use only in a disposable, isolated test worker with the
public fixture. The second container disables external networking, binds
only its private loopback, runs without root privileges or capabilities,
exposes no port and receives no credentials, mounts or application code.
It checks the binary version and accepts the verified archive and selected JSON parts
through stdin. No server, database or production dependency persists.

Verify the published collection and key selectors in [gtfs.xr2rml.ttl](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/mappings/gtfs.xr2rml.ttl).
Execute the corresponding field existence filters using `mongoexport`.
Validate and remove only generated ObjectIds. Compare every remaining
field and duplicate count using SHA-256 commitments to the normalized
row multiset, then use the returned documents for materialization. The
controlled comparison keeps the JSON RML templates for those documents.
Full xR2RML semantics remain separate, including differences in the
publisher's shape and calendar-date subject templates.

One upstream wheelchair boarding predicate also puts an IRI template
inside `xrr:reference` rather than a JSONPath selector. Do not silently
rewrite that term or equate these controlled joins with the unmodified
xR2RML engine output.

## Partitioned CSV controls

Run `:partition_test` and `:scale_1_partitioned` before `:scale_10_partitioned`
or `:scale_100_base`. The unpartitioned and partitioned scale-1 reference
must agree on per-rule output and all binding bags. Request each changed
graph separately with the same remote-only flags and an explicitly recorded
test timeout. For example, the following Bash expansion identifies 56
independent actions. Schedule according to measured capacity.

```sh
//benchmarks/eskg/gtfs:scale_{10,100}_{create,modify,delete,mixed}_{0,1,5,25,50,75,100}
```

Every action checks all ten CSV identities. It retains one key per shape for
reachability and trip joins, and writes every shape point into one of 128
scratch files by the first 32 bits of SHA-256 of the UTF-8 shape ID modulo
128. A file over 200,000 rows rejects the run. Only equality joins on
shape identifiers are supported across this boundary. A trip may reference
a shape subject built from its identifier alone. Shape-point joins see every
row of the same shape. A deleted shape loses all its points. Render and
compare each partition independently using indexed joins and SQLite, then
merge sorted distinct triples per rule and emit a single complete graph.
Each of the other rules also receives two full evaluations. A fresh Oxigraph
store evaluates the full 30-query roster without partitioning the queries.

This is a full recomputation control for one requested successor, with
all three delivery checks on the edit projection. It does not time
incremental maintenance, and the separate actions do not reuse prior
answers. Scale 100 requests 8 compute units and 60 GB of scratch. Record
actual allocation, terminations, exhausted budgets and completed cells
individually. Never infer a successful run from target availability.

The scale-1 SQL action also materializes the same verified CSVs separately,
checks that both runs use identical queries and writes `csv-reference.jsonl`.
The `sql_difference` event lists per-column multiset deficits, zero-based
changed rule indices, changed SELECT bags and changed SELECT counts.
Column deficits measure lexical frequencies only and cannot locate row
permutations. The second graph is a diagnostic control outside the SQL
sample. No answer is normalized to make these comparisons pass.

## Scale-100 multi-source actions

Start with `:scale_1_partitioned_live_4` to exercise the partitioned
MongoDB adapter. Then request one of
`:scale_100_rdf_{json,xml,sql,mongo,live_0,live_1,live_2,live_3,live_4}`.
The `rdf_` prefix distinguishes full materialization from the four-table
base transport projection. The 100x generator can use three-digit chunk
indices. Each converted member has a 1 GiB limit and the archive permits
400 members. The complete input CSV and one converted member can be in
memory during decoding. The decoder sends shape records directly into
partitions. For live SHAPES, compare independent partitions of JSON and
returned MongoDB documents as multisets before using the latter. Keep
the MongoDB mapping deviation described above.

For any single base profile, pass one optional Bazel test argument such as
`--test_arg=modify-5`. Allowed values combine one of create, modify, delete,
mixed with one of 0, 1, 5, 25, 50, 75, 100 separated by a hyphen. This
schedules one full verification and query pass per changed graph. It edits
the decoded source rows after reading the original distribution. It does
not measure issuing updates to a database service or regenerating files
in a different source encoding.

## Paired segment maintenance

Run `:maintenance_test`, then `:scale_1_maintenance` or
`:scale_10_maintenance`. Retain one immutable sorted N-Triples file per
rule for the base. For each of 28 successors the candidate compares all
source tables and replaces every file whose rule reads a changed child
or parent. It reuses the other base files by reference. The full peer
replaces every file. Both use the same renderer, compression policy
(uncompressed), file and directory fsyncs, retained base and in-memory
manifest. Compare all bytes including retained segments after each pair.
Delete successor files between pairs. Alternate measurement order.

Each measured region includes the new manifest, segment generation and
flushes. The candidate pays snapshot change detection. Exclude generation
of the successor, feed reconciliation, correctness reads and cleanup.
Report process CPU time, elapsed time, logical segment bytes, number of
segment files written and Linux process output blocks separately. These
blocks are kernel accounting, not device telemetry. Empty segments count
as files. This is a one-pass maintenance diagnostic without durable
manifest recovery, cumulative history retention or SPARQL index updates.
Do not score these samples as the repeated study or production runtime.

Run `:scale_1_maintenance_partitioned` before `:scale_100_maintenance`.
These two actions accept a single operation-rate test argument and default
to `modify-5`. For a nonempty scale-1 diagnostic use
`--test_arg=delete-50`. Each action retains all immutable shape points
on disk, recomputes point inclusion from surviving shape IDs, and merges
sorted runs of every affected shape rule. The full peer runs the same
merge for every shape rule. This is valid for this frozen change family,
which can remove whole shapes but cannot modify individual shape points.
Staging the immutable source partitions is outside both timed regions.
Intermediate sort writes contribute to process output blocks. Logical
segment bytes measure final files only.

## Repeated segment controls

The original `maintenance` and partitioned actions retain their one-pass
selection and scope. Run `:trials_test`, `:scenarios_test` and
`:maintenance_test` before the new `gtfs-segments-v2` series. Use the same
remote-only flags with this Bash expansion for scale 1.

```sh
//benchmarks/eskg/gtfs:scale_1_segments_{explicit,implicit,partial}_{create,modify,delete,mixed}
```

Scale 10 uses the same suffixes. Scale 100 keeps its independent one-pair
diagnostics and has no implicit tenfold repeat. Each new target measures
one operation and one feed over seven rate cells. Before measuring, it
records the exact pair order. Sort the ten indices by SHA-256 of the
study's length-prefixed UTF-8 fields, with suite `gtfs-segments-v2-SCALE`,
zero-based case number in feed/operation/rate order, index and operation
index 0. Indices 0 through 4 give candidate first and 5 through 9 give
full first. These ten pairs repeat the same history.

Keep the nearest-integer population count as `frozen_selected`. For
positive rates rounded to zero and a nonempty population, this new series
separately marks `supplement=true` and selects the first ranked key.
This means one of five calendar keys for scale-1 modify at nominal 5%,
a realized 20%. Never interpret supplemental results as evidence for
the nominal positive-rate cell. Every positive nonempty treatment requires
a nonempty event trace. Record actual key count, denominator, percentage,
signed event count and mixed degeneracy. Exactly 0% remains unchanged.

For each pair the retained pre-state and segment files are immutable.
Each side independently reconciles the supplied route/calendar/trip
projection, including explicit signed updates, implicit comparison or
partial upserts plus checkpoint, then expands dependent rows. Shared
unchanged dictionaries are copied so table comparison cannot skip them
by object identity. Both sides pay these costs at every rate, including
0%. The candidate additionally compares every source table to discover
dirty rules. The full side rewrites every segment regardless of dirtiness.
Both write to fresh directories with identical file and directory flushes.
Check every output byte before accepting the pair.

The `replay_check=separate-two-cut` cohort prepares each receipt before
timing. The explicit path receives only signed events. The implicit path
reads its complete snapshot. The partial path applies positive upserts,
retains immutable rows before the checkpoint, then reconciles against
the complete snapshot. After timing, check the retained rows against the
successor plus original rows whose keys are absent in the successor.
Check the final projection independently for all feeds. This catches
premature deletions and omitted upserts even when a checkpoint repairs
the result. Keep earlier runs without this marker separate because they
included reference checks in admission.

`wall_ns` and `cpu_ns` span projection reconciliation through the segment
manifest return. `admission_ns` measures projection replay and validation.
`expansion_ns` includes dependent rows and copies. `segments_ns` and
`segments_cpu_ns` cover only the segment stage. Candidate `detection_ns`
is nested inside segment time. Report logical output bytes and segment
count, kernel output blocks, and Linux process `syscw` and `write_bytes`
deltas where available. Missing or decreasing counters remain unknown.
The process counters do not establish device I/O. Summary triples give
minimum, median and maximum of paired candidate-minus-full differences
and candidate/full ratios. A zero denominator suppresses the ratio.

These controls exclude input synthesis, initial checkpoint construction,
post-pair byte checks and cleanup. They do not measure an external queue,
authorization, a recoverable publication, index maintenance, SPARQL
execution or storage over a retained history. Preserve all raw records
and failed actions. Score no incomplete cell or end-to-end threshold
from these segment diagnostics.

## Private Rust Journal control

Run `:journal_test`, then `:scale_{1,10,100}_journal` on remote Linux
workers with the same Docker and uncached test settings. Each action
generates and verifies all ten CSV inputs once. It uses every column
of ROUTES, CALENDAR and TRIPS, the three tables representing route
families, service changes and trip reassignments. The other tables,
RDF triples, index maintenance and SPARQL are outside this control.

Each operation and frozen rate is replayed independently through the
explicit, implicit and partial projection contracts. Keep sub-row cases
unchanged. This yields 28 cells and 84 fresh histories per scale. The
adapter joins each reconciled projection to the original row fields.
The Rust driver compares those complete row maps by table and primary
key. It issues create, replace and retire edits to the real
`eskg_core::Journal`. A 0% or rounded-away change records no empty
batch. Larger changes use ordered batches of up to 4,096 edits. No
atomicity across those batches is claimed.

Use private tenant `fixture`, domain and issuer `madrid`, kind `State`,
and opaque keys `TABLE/primary-key`. The valid point 1, recording clocks
9 and 19, and publication clocks 10 and 20 are synthetic lifecycle
markers unrelated to transit dates. Revisions v1 and v2 refer to the
base and successor respectively. An unchanged head keeps its original
reference. An inserted v2 has no predecessor. The driver owns a separate
immutable map from exact references to canonical JSON bytes. Journal
stores structural edits and metadata, not the row bodies.

Before publication, read the complete visible prefix. After publication,
read both the earlier cut and the current cut using audit and live
selection for every key in the union. Check issuance, extent, complete
references, predecessor, clocks and tombstone exclusion. The Python
oracle derives expected rows separately by overlaying frozen projection
fields on original rows by key, resolving cloned keys to their originals.
Compare the entire ordered export byte for byte, then compare the three
feed commitments. Reject extra or missing records, substituted revisions
or payloads, and incorrect batch counts.

Journal initialization, successor recording and successor publication
timers enclose only the indicated Rust calls. Subprocess time includes
those calls, input parsing, diff construction, the payload map, reads,
serialization and transfer. Projection and oracle timings are separate.
In the `separate-two-cut` cohort, the adapter checks replay observations
after projection timing and before launching the driver. Only the final
projection reaches the Journal. The intermediate check covers source
reconciliation and does not constitute a third published history.
Do not add nested times. These runs exercise private in-memory row
history. They do not establish persistent recovery, authorized service
publication, RDF equivalence or end-to-end update performance.
