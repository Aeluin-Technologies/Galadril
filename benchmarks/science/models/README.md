# Reviewed scientific deployments

This package supplies reviewable publication inputs. It has no tenant credentials,
authority configuration, installation hook or source activation side effects.
Use a fresh disposable tenant for each deployment. The model worker needs the
`observer` target, the application inference runtime and its usual authenticated
command envelope. Import `science.models.observer` before model discovery in
the private worker image. Restrict its allowed models to the approved entry
below and bind the image digest and pipeline revision in the run plan.

| Dataset | GOL package | Model | Observer window | Bucket |
| --- | --- | --- | --- | --- |
| causRCA | science.machine | science_machine | 15 minutes | 1 second |
| CausalRivers | science.river | science_river | 7 days | 15 minutes |

The GOL source shares the storage and effect fields of the
[existing Vision publication fixture](../../../tests/e2e/pipeline_publication.py).
The generator uses separate module identities, with the original sample index
and exact coordinate on each Measurement. Each declaration requests explicit
relationship and Cedar checks for read, write, describe, transfer and execute.
The deployment authority, group classification floors and user grants remain
operator responsibilities. No expert graph or labels appear in these bundles.
For Restricted measurements, require storage floors preserving the source
classification and every applicable compartment, destination and purpose.
The disposable operator profile supplies Restricted floors for both modules.
A Public baseline alone refuses the first derived prototype write. See the
[decision record](../../OPERATIONS.md) before deploying any projection.

## Render and review

Run commands in a pinned BuildBuddy workspace. Substitute the actual approved
tenant names. The redirections below contain only prospective authoring inputs.

```sh
bazel run --config=ci //benchmarks/science/models:render -- causrca tenant_a science_machine /models/v1 gol > machine.gol
bazel run --config=ci //benchmarks/science/models:render -- causrca tenant_a science_machine /models/v1 json > machine.json
bazel run --config=ci //benchmarks/science/models:render -- rivers tenant_b science_river /models/v1 gol > river.gol
bazel run --config=ci //benchmarks/science/models:render -- rivers tenant_b science_river /models/v1 json > river.json
```

[deploy](publication.py) accepts a session permanently bound to verified tenant
claims and an asynchronous review callback. Its execute method must use the
real Gateway, reject HTTP and GraphQL errors and return only the data object.
Review the complete immutable bundle, action and expected revision before
approving each write. Approval does not confer any Gateway permission.

1. Save a new main.gol, validate the resulting source revision and activate
   only if the expected generation is absent. Stop on invalid or pending GOL.
2. Create pipeline `observations` and bind `infer`, `resolve`, `sink` and
   `discover` separately. Use the latest returned head for every mutation.
3. Approve, publish and deploy. Retain all four identifiers from the receipt.
   Configure acquisition against `revision`, never the authoring `head`.
   Check the live active generation and deployed bindings before replay.
4. Use the [Gateway acquisition controller](../../../tests/e2e/scientific/gateway.py)
   with source `samples`, group `science`, symbol `Subject`, file `samples.csv`
   and content type `text/csv`. Use a separate worker, route and authenticated
   principal per tenant. The local names deliberately coincide. The private
   Kafka topic is `<tenant>.raw.samples`. The match pattern requires the
   32-character lowercase hexadecimal object component under the tenant group.

No multi-resource publication transaction exists. A timeout, denied review,
stale revision or uncertain write stops the sequence. Reconcile through the
Gateway before further writes. Do not retry publication blindly or promote
an unverified head. Never reuse this fresh-publication routine to edit an
existing release.

## Disposable Vision setup

The test-only native image imports the SDK observers through the isolated
interpreter's startup hook. Local and managed Ray use the same release marker
in the normal Vision artifact store. The marker pins the ontology and version
in the resolved cache directory. It contains no observations or weights.
No production worker gains an additional native model binding.

The operational fixture passes a fixed `OperationalWindow` through draft
review and publication. Both deployments use one-second receipt-time
buckets. The original `QUARTER_HOUR` and supplementary `HOUR` profiles
have separate commitments. Only the duration of the analysis and its
lookback differ between their definitions. Each run keeps its profile
throughout. Without an operational profile the river draft retains
fifteen-minute buckets and a seven-day window. These are execution settings.

## What the observer measures

Use [transport chunks](../transport/batches.py) with `envelope=True` and
a maximum of 1,048,576 bytes per object. Preserve each canonical projection
and its hash separately. The CSV parser emits one `text.avsc` record per
row. Each content field carries a JSON object with an unsigned sample index,
a timestamp string and opaque channels x0 through x95.

Observer 1.0.1 retains a numeric index in the input envelope and emits an
exact decimal string in the GOL event proposal. The worker contract requires
this representation for every u64, including zero. The [wire-contract
test](publication_test.rs) checks both declarations under worker JSON
options. An old release marker is invalid for this model.

The deterministic encoder has no weights. It emits three components per
channel in numeric alias order. Missing values map to three zeros, categorical
values (including boolean text) to presence only, and numeric values to
presence, numeric indicator and arctangent of the measurement. Category
identity stays in the source envelope. Numeric scalar evidence uses the
original finite values without the arctangent transformation. An all-empty
row, non-finite numeric input or more than 16 numeric fields fails closed.
Preserve any such failure as a counterexample. Vision's
[scalar projection](../../../platform/vision/src/galadril_vision/compute/helpers.py)
limits the number of scalar properties. No confidence is invented.

The resolver threshold 0.85 is a fixed smoke configuration. A vector represents
a multichannel observation. Similar vectors can belong to distinct subjects.
This projection cannot establish station identity or provide an official
identity score. Use an independently verified station-level representation
for that task. The default causal draft targets x0. The operational
machine probe targets x59 because the pinned machine prefix contains only a
boolean for x0. Its first 32 records have no numeric channels. Neither actor
imputes numeric values for these records. The on-demand causal step has zero
neighborhood hops and caps its event and state reads at 1024 each.
These choices cannot establish complete graph recovery.

The [Bronze layer](../../../platform/ingestion/bronze/src/application/layers.rs)
uses receipt time when no numeric outer timestamp is present. The original
coordinate in the event stays separate. Establish event-time alignment,
missingness, cadence and complete replay before attributing any scientific
delay or forecast metric to the online path. Never use these infrastructure
windows as official splits. A successful compilation, model test or
publication receipt alone cannot establish runtime or Studio isolation.

## Checks

```sh
bazel test --config=ci --config=ci-test //benchmarks/science/models:all
bazel build --config=ci --config=engineering-rust //benchmarks/science/models:publication_test
```

The Rust check compiles both generated packages using the repository host
profile and applies Registry's binding and ingestion validators. Python
tests exercise the public route table, SDK model and scripted CAS protocol.
The scripted client supplies no live deployment evidence.

## Offline transport-to-SDK counterexample

This local audit calls the adapter directly using the first 96 observations
of the first training recording per machine system (lexical release order)
and the first connected three-station group of each region. It runs in the
private preparation process. Only each content string reaches the encoder.
This checks format compatibility, with no learner, ground-truth score,
Gateway, Camel, Bronze, service deployment or performance measurement.

| Selection | With numeric evidence | Presence only | Rejected | Envelope SHA-256 |
| --- | ---: | ---: | ---: | --- |
| coolant | 20 | 76 | 0 | `2a71d3bc77cbdf5dc4a38d885fadf89e71b052cbbfb1533aa7ffad83f8b152df` |
| hydraulics | 30 | 66 | 0 | `91d132da45b833a607810e2a616797c517d98efb47f9c340e12c2615cfa2a65b` |
| probe | 41 | 55 | 0 | `61cba12929d20b53ef26c396c71ab5a3de8580e22bc1664147e1401719306b11` |
| east | 96 | 0 | 0 | `7a02a08b0e0c7001ded3481f6a43b6ab4adb795b9cdd873a55537141f9fddfbe` |
| bav | 95 | 0 | 1 | `7dfbe5744f6572f0f0e917fb5c187cae7a99ba1525ec1d6f53d3b336fa65504f` |
| flood | 96 | 0 | 0 | `c05c93d934428d2ef7e7c7b0ceba44f493dbbc5f5595d180de7ccbe1fb2c4457` |

Bavaria index zero has three missing cells. The observer rejects that row
because there is no evidence for a vector. This is a material obstacle to
full online replay. Record the rejection and keep the original sequence.
The other 95 rows were probed individually. Their acceptance does not prove
that a streaming consumer can commit or recover this object. The large
categorical fraction also prevents a scalar-only industrial model from
representing all state changes.

Reproduce from the repository root with the pinned archives and the project
environment. The columns follow the table above.

```sh
PYTHONPATH=benchmarks:platform/pipeline/src:machine-learning/galadril-inference/src uv run --offline --no-sync python - "$MACHINE_ARCHIVE" "$RIVER_ARCHIVE" <<'PY'
import csv
import io
import sys
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from galadril_inference.common.types import PredictionRequest
from science import causrca, rivers
from science.models.observer import MachineObserver, RiverObserver
from science.transport import Chunk

def check(label, observer, rows):
    chunk = Chunk(tuple(islice(rows, 96)), envelope=True)
    records = csv.DictReader(io.StringIO(chunk.payload.decode()))
    with TemporaryDirectory() as directory:
        observer.download(directory)
        observer.load(directory)
    counts = [0, 0, 0]
    for item in records:
        try:
            result = observer.predict(PredictionRequest(
                model_name=observer.meta().name, features={"data":item["content"]}
            ))
        except ValueError:
            counts[2] += 1
        else:
            counts[int("scalar_evidence" not in result.prediction)] += 1
    observer.cleanup()
    print(label, *counts, chunk.sha256)

machine, river = map(Path, sys.argv[1:])
for system in ("coolant", "hydraulics", "probe"):
    selected = next(r for r in causrca.recordings(machine)
                    if r.system == system and r.split == "train")
    check(system, MachineObserver(), causrca.observations(machine, selected.selection))
for area in ("east", "bav", "flood"):
    check(area, RiverObserver(), rivers.observations(river, area + ":random_3:0"))
PY
```
