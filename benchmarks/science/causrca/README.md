# causRCA source boundary

[Mehling, Pieper and Lüke, Zenodo v1.0.0](https://doi.org/10.5281/zenodo.15876410)
publish 170 ordinary production runs and 100 hardware-in-the-loop fault
recordings of a CNC vertical lathe. The [pinned metadata](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/data/README_DATASET.md)
describe the clock as OPC UA publication time. It cannot establish the exact
order of physical transitions on different signals.

Use [lock.json](lock.json) in a private preparation environment. The 3,616,850
byte Apache-2.0 release matched Zenodo MD5
`5d57a40184697a4c2bf9eef7c385ebb5`. The loader checks SHA-256 on the very
bytes it opens in memory. It never extracts files. Keep the archive, selection
ledger, alias dictionary and evaluator outside the transport and engine mounts.

## Recording contract

`recordings(path)` returns deterministic, lexically ordered private selections.
Each selection names one original CSV archive member. The local generalization
protocol holds the last two experiment groups per subsystem for validation
and testing respectively, ordered numerically by experiment. Keep joint
scenario 2_3 together. Ordinary recordings use the last digit of the recording
identifier with 0–7 for training, 8 for validation and 9 for testing. These are
additional Galadril holdouts. Official all-run scores require their own protocol
and fresh engine state. Do not select settings on the all-run comparison.

| System | Train | Validation | Test | Changes | Through diagnosis |
| --- | ---: | ---: | ---: | ---: | ---: |
| Real operation | 145 | 11 | 14 | 402666 | n/a |
| Coolant | 13 | 6 (28) | 6 (35) | 29083 | 25678 |
| Hydraulics | 33 | 5 (18) | 3 (20) | 45226 | 42625 |
| Probe | 26 | 3 (6) | 5 (7) | 31491 | 26235 |

Parentheses identify held-out scenarios. The local source audit found 270
distinct recording SHA-256 values. Decoding the sparse projection recovered
every original timestamp, node, value and type in source order. These counts
measure source integrity only.

* `observations(path, selection)` retains the full recording. Each row has
  one populated cell and 95 unchanged cells represented by empty strings.
  The alias index is the position in the sorted observed signal vocabulary
  [channels.py](channels.py), derived without consulting graphs or annotations.
  Each signal has one fixed type. Ties remain separate. Alarm changes are
  actual observations. Fault descriptions and manipulated variables remain
  private. No event receives a label.
* `diagnostic_observations(path, selection)` emits only the prefix through
  the inclusive official diagnosis time, read privately from the run metadata.
  This is a timed diagnosis experiment with a supplied decision point. It
  cannot establish autonomous fault detection. Never replay a complete fault
  log before scoring that diagnosis in the same engine state.
* `regularize(rows, channels, step_ms=1000, cutoff=None)` is an explicit scientific
  transformation. It starts at the first zero-anchored grid point with all
  requested signals available, holds changes forward through the last
  publication by default, uses the last change for ties and encodes booleans as 0/1.
  For diagnosis, `diagnostic_window` supplies the private cutoff and prefix.
  Hold the final state through the last grid instant at or before the cutoff,
  even during a silence. A later input event invalidates the run.
  It rejects categorical channels. A derived lag counts grid intervals.
  Temporal dependencies may reflect publication or holding artifacts.
  Do not attribute this transformation to the official evaluator.
* Run causal discovery independently from diagnosis. Only the expert mode
  may mount the designated expert graph. The private scorer owns the mapping
  of frozen predictions back to the original vocabulary.

## Reproduce the source audit

Run from the repository root with the verified archive in the private cache.
Pass its path as the final argument to this host-only check.

```sh
PYTHONPATH=benchmarks uv run --no-sync python - "$ARCHIVE" <<'PY'
import csv, hashlib, io, sys
from collections import Counter
from pathlib import Path
from science.causrca import alias, diagnostic_observations, observations
from science.causrca import recordings, verified_archive
from science.causrca.channels import CHANNELS

path = Path(sys.argv[1])
ledger = recordings(path)
print(Counter((r.system, r.split) for r in ledger))
counts = Counter()
seen = set()
with verified_archive(path) as archive:
    for r in ledger:
        raw = archive.read(r.selection)
        pin = hashlib.sha256(raw).digest()
        assert pin not in seen
        seen.add(pin)
        table = csv.reader(io.StringIO(raw.decode()))
        next(table)
        rows = observations(path, r.selection)
        for i, ((t, k, v, kind), row) in enumerate(zip(table, rows, strict=True)):
            populated = [(name, s) for name, s in row.values if s]
            assert row.timestamp == t and row.index == i
            assert populated == [(alias(k), v)] and CHANNELS[k] == kind
            counts[r.system] += 1
        if r.run:
            prefix = diagnostic_observations(path, r.selection)
            counts["cut_" + r.system] += sum(1 for _ in prefix)
print(counts, len(seen))
PY
```

## Blind pilot registered from ordinary training logs

The following channel choices use observed name prefixes and changes in
ordinary training logs only. They are a supplemental pilot, separate from
the official subsystem graphs. Freeze the panels before scoring. The
discovery channels varied in at least two of the 145 ordinary training
recordings. Include axis positions as hydraulic context because the
hydraulic valve command alone satisfied that frequency rule among observed
hydraulic channels. The additional ranking channels may be constant in
training. Zero reference variance precludes an ordinary z-score.

| Panel | Discovery and ranking | Extra ranking channels |
| --- | --- | --- |
| Coolant | x14, x34, x37, x78, x79 | x5, x7, x11, x13, x33, x36 |
| Hydraulics | x31, x72, x73, x74 | x22, x23, x24, x26, x27, x28, x29, x30 |
| Probe | x42 through x50 inclusive | None |

Use the first 1024 observations on a 250 ms grid from
`real_op/dataset_real_op_31410.csv`, from 0 to 255.75 seconds. It is the
first lexical ordinary training member with a full prefix in which every
discovery channel varies. This activity-conditioned sample cannot estimate
prevalence or average performance across idle and active periods. Compute
reference statistics only on this frozen prefix. For a diagnostic contrast
use the trailing 20 seconds through the supplied decision time, without
future samples. Report missing channels explicitly. A cause outside the
candidate vocabulary is a coverage limitation and must remain in the
denominator. Shared operation schedules and the zero-order hold can induce
spurious edges. This reference has no privileged information about the
digital twin graph and cannot demonstrate a successful real-world transfer.
