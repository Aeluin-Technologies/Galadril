# Matched recursive comparison

This private harness supplies a synthetic, finite, single-tenant workload.
It changes no serving code and admits no plugin rules. See the
[reviewed contract](../../../docs/src/architecture/eskg-research/incremental.md)
and [GOL baseline](../reasoning/README.md).

## Oracle

All adapters invoke the same pinned Rust GOL binary with `--corpus`. The
binary emits a prefix only after full evaluation, revision, canonical
encoding, byte equality and independent checking. It also checks the
one-to-one correspondence between the two seed rule support sets and
their signed inputs. For each enabled recursive grounding it reads the
actual GOL origin and complete substitution. The expected recursive
groundings never come from the engine being evaluated.

The [initial matched Soufflé run](https://app.buildbuddy.io/invocation/345d4b39-e3fb-4ba5-bd7c-ce7ab64855ee)
established [the full CSV digest](oracle.sha256). All adapters require this
digest before evaluating the signed inputs. The corpus contains
80,000 rows sorted by zero-based seed, then one-based transition.
A row contains seed, step, positive Edge, opposing Edge, positive Reach,
opposing Reach and enabled recursive extensions. For A through D numbered
0 through 3, a pair (x,y) sets bit 4x+y. A step binding (x,y,z) sets bit
16x+4y+z. The 64th bit is meaningful. PostgreSQL reinterprets the two's
complement BIGINT mask without a lossy numeric conversion.

Each challenger receives only positions and extensional inputs. Compare
exact signed closure and all enabled step, positive seed and negative
groundings. Require an explicit result context even for empty closures.
A single missing alternative, duplicate result, unexpected sign, gap,
missing row or changed answer fails the run. Membership agreement alone
does not check support equality. External engines do not return verified
GOLE certificates or authorization decisions in this experiment.

## Engines and capability boundaries

| Adapter | Work done for each change | Unavailable or outside this trial |
| --- | --- | --- |
| Pinned GOL | Reference plus verify and verified revision on the identical successor. Recover a canonical proof after step four. | Changed program pins require independent admission and fresh evaluation. |
| [Soufflé 2.5](https://github.com/souffle-lang/souffle/releases/tag/2.5) | Stock interpreter, one batch of disjoint contexts with set recursion in `paths.dl`. A withdrawal is represented by its complete successor. | No retained cross-prefix state. No incremental deletion claim. |
| PostgreSQL | Existing isolated [storage fixture](../storage/README.md), recursive UNION and grounding joins over batches of at most 1,024 independent snapshots. | No incremental closure or storage performance claim. |
| [Feldera](https://docs.feldera.com/sql/recursion/) implementing [DBSP](https://arxiv.org/abs/2203.16684) | One live pipeline and 10,000 independent contexts. Withdraw old signed tuples before inserting replacements. Wait for all submitted records to complete at each step. Read materialized witnesses through the [query API](https://docs.feldera.com/sql/ad-hoc/). | The no-op step rechecks identical data. No crash, release or transactional visibility guarantee follows from an input counter. |
| [Differential Dataflow](https://github.com/TimelyDataflow/differential-dataflow) | A single persistent iterative join with set thresholding receives the same signed edits as Feldera. A Timely probe closes each of eight epochs. | One worker, bounded synthetic histories, no durability or distributed frontier claim. |
| [RDFox](https://docs.oxfordsemantic.tech/features-and-requirements.html) | Unmeasured. No authorized server license fixture was provided. | No attempt to provision a key or send data to a third party. |

All executed comparisons use explicit signs, positive recursion and pure
set membership with alternative groundings. Negation by failure, general
aggregation, duplicate source citations, changing ontologies, independent
proof export from challengers, permission changes and bitemporal reads
are outside this common profile. Do not mark those cells as passed.
The GOL-only tests include refusal under changed rules and replay after
logical recovery. The challengers see the same post-recovery facts.
No assumption of backend restart is justified.

## Reproduction on BuildBuddy

Use Linux with a pinned worker image. Preserve Git SHA, GOL pin, engine
digests, corpus hash, invocation, worker resource envelope, failure output
and separate timing scopes. Do not run these commands against local workers.

```sh
bazel test --config=ci --nocache_test_results --spawn_strategy=remote \
  --strategy=TestRunner=remote --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/reasoning:baseline_test \
  //benchmarks/eskg/comparison:corpus_test \
  //benchmarks/eskg/comparison:deltas_test \
  //benchmarks/eskg/comparison:release_test \
  //benchmarks/eskg/comparison:inventory \
  //benchmarks/eskg/comparison:souffle \
  //benchmarks/eskg/comparison:postgres_test \
  //benchmarks/eskg/comparison:feldera \
  //benchmarks/eskg/comparison:differential_test
```

The interpreter archive is checked against the observed SHA-256 and
[upstream SHA-512 manifest](https://github.com/souffle-lang/souffle/releases/download/2.5/sha512sum.txt)
before unpacking into disposable storage. No installer is run. Feldera
uses the Linux amd64 child digest of the official GHCR pipeline-manager
0.399.0 image, recorded in `feldera.py`. The container uses an internal
Docker network, no host mounts, its bundled SQL compiler and Cargo offline.
Missing runtime or compiler dependencies abort the experiment. No external
plugin, user input, credential or private dataset is part of this harness.

The PostgreSQL timer includes SQL execution, binding and fetching rows.
The Soufflé timer includes process launch, fact loading and result files.
Feldera timers cover change submission and settlement, excluding compilation
and the subsequent exhaustive reads. Timings are diagnostics across
different boundaries. They cannot establish a relative speedup, a density
threshold or qualification of a production backend.

## Differential Dataflow isolation

The [standalone manifest](differential/Cargo.toml) and [lock](differential/Cargo.lock)
scope Differential Dataflow 0.13.7 and Timely 0.19.0 to this experiment.
The lock pins the contemporary `columnar_derive` 0.2.2 for `columnar` 0.3.0.
With 0.2.7 the generated Timely code references unavailable container methods.
The test copies just four source and manifest files to a disposable
Linux amd64 Rust 1.94.0 slim Bookworm container pinned by digest in
[differential.py](differential.py). Only `cargo fetch --locked` uses
the container network. After disconnecting the network, Cargo tests and
builds with `--frozen` and two jobs. The container receives synthetic
edits on standard input and has no access to the oracle file.

A Timely timestamp covers one edit batch across all 10,000 contexts.
The seed is part of every join key. The output log consolidates signed
changes only after the probe has advanced beyond that timestamp.
Reject stale updates and any net change that violates set weights.
The timer covers input updates through probe progress, including collection
of changes. Consolidation, output serialization and comparison are outside
the timer. The unoptimized build serves as a semantic control only.
