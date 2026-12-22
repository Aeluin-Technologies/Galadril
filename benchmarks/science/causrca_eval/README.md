# causRCA private scoring and offline controls

Keep this package outside model images, tenant mounts and transport payloads.
The scorer is trusted. The two fixed unsupervised controls reproduce the
full-channel protocol in [causRCA d932ab7](https://github.com/causalgraph/causRCA/tree/d932ab7ad91abe889b67e4d87186d0fccec7fbc1).
They do no fitting or tuning. Their scores describe the reference methods
alone. They carry no evidence of delivery, isolation between Galadril tenants,
or performance by Amarth.

## Reproduction

From the repository root, use the locked uv environment and a verified
[Zenodo archive](../causrca/lock.json) under a private directory in
`/private/tmp` for both ranking and graph grading. Use a regular file and
a direct path without symlinks or parent steps. The ranking command
requires macOS with sandbox-exec. Keep
the only copies of the archive and evaluator data in the denied directories.
The runner fails if a process under the inference profile can open the archive.

```sh
bash benchmarks/science/causrca_eval/official.sh "$ARCHIVE" > /tmp/causrca-scores.jsonl
diff -u benchmarks/science/causrca_eval/baseline.jsonl /tmp/causrca-scores.jsonl
```

[official.sh](official.sh) checks SHA-256 before assembling a temporary
runner from reviewed upstream definitions. The selected line ranges
retain the [two model implementations](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/src/causrca/rca_models/unsupervised_rca_models.py#L48-L222),
CSV loader, last-state helper, [hit and MAP helpers](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/eval/rca/helpers_rca_eval.py#L214-L292)
and gCastle 1.0.4 MetricsDAG. Upstream imports unrelated to these methods,
including training code and launchers, are omitted. Changing a pin requires
reviewing these ranges again. The runner needs curl, shasum and unzip.

For each model, system and partition a separate read-only process consumes
anonymous CSV files in a private directory. Each source row through the
inclusive diagnosis cutoff retains its time, value and type. Padded channel
aliases preserve lexical grouping order. The worker passes the last observed
timestamp to the upstream last-state filter. The autonomous model receives
only event streams. The expert model also receives the 104 edges of the full
expert graph. On this release the CSV edge set agreed exactly with the GML
edge set for the full graph and all three subsystems.

The [profile](inference.sb) denies network access, writes and reads from
the source archive tree, temporary files, external volumes and benchmark
tree, with a read exception for this worker's projection. Each worker gets
an empty environment and isolated Python. A separate probe runs under the
same profile and must fail opening the actual archive with PermissionError.
This is a scoped guard for these reviewed local programs. System files and
Python dependencies remain readable. It does not sandbox arbitrary workloads
or qualify production isolation. Only the scorer reads manipulatedVars after
predictions have been frozen.

## Measured controls

[Aggregate results](baseline.jsonl) cover all 100 digital twin runs and
the separately reported held-out scenarios from [the split](../causrca/README.md).
The full cohort includes the test subset. Comparing the two as independent
samples would be invalid. The effective unit for generalization is a scenario.
Each held-out slice contains a single scenario. No confidence interval over
independent scenarios or generalization claim follows from these slices.

| System | Runs | Autonomous Prec@1 | Expert Prec@1 | Held-out runs | Autonomous test Prec@1 | Expert test Prec@1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Coolant | 25 | 0.0800 | 0.9600 | 6 | 0 | 0.8333 |
| Hydraulics | 41 | 0.0244 | 0.7317 | 3 | 0 | 0.6667 |
| Probe | 34 | 0 | 0.4706 | 5 | 0 | 0 |

For m manipulated variables the upstream Prec@k credits a run only when
all m appear within the first m + k − 1 ranks. Average precision uses just
the first k ranks with denominator min(m,k). For two true causes ranked
first and third, Prec@1 is zero and AP@1 is one. An abstention counts as
a missed run for Prec and drops out of MAP. No abstentions occurred.
The scorer checks both metrics against independent code at k in 1, 3, 5.

All six full-cohort metrics matched the [published CSV](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/eval/rca/results/unsupervised_results.csv)
within a relative tolerance of 1e-9 for all expert runs and autonomous probe.
Autonomous coolant Prec@1 was 0.08 versus 0.04 published. Autonomous
hydraulics MAP@3 was 0.17954 versus 0.18360 published. The cause remains
unresolved. Tied event times, sorting and environment differences deserve
checking before claiming equality. The measured runtime used CPython
3.13.15, NumPy 2.5.4, pandas 3.1.0 and NetworkX 3.7 on macOS arm64.

## Discovery

Supply a frozen directed binary graph over the full predeclared channel
universe, including isolated nodes. Record any transformation from a lagged
graph separately. The scorer induces the full reference graph on this universe
and orders both matrices identically, as in [cd_eval.py](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/eval/cd/cd_eval.py#L364-L378).
gCastle treats reciprocal predictions as undirected, counts reversals once
for SHD and can return undefined precision or F1. Undefined values become
JSON null. A reference with no edges is rejected.

This hand-authored control contains one correct and one reversed edge.
It returned SHD 1, precision 0.5, recall 0.5 and F1 0.5. It tests the scorer
only. Never use these reference-informed channel choices for discovery.

```sh
printf '%s\n' '{"channels":["x5","x4","x11","x10"],"edges":[["x5","x4"],["x10","x11"]]}' |
  bash benchmarks/science/causrca_eval/official.sh "$ARCHIVE" --graph
```
