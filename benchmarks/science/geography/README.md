# CausalRivers coordinate-only control

This separate offline experiment uses raw coordinate pairs as the only
station features. It has no observation history. The blind Amarth pilot
uses discharge histories and receives no coordinates. Keep both out of
any claim about deployed identity resolution or end-to-end performance.

## Reproduce

From the repository on macOS, with a verified [release cache](../rivers/README.md)
and [private evaluator files](../river_eval/README.md), use absolute paths
under /private/tmp and a new output directory.

```sh
bash benchmarks/science/geography/study.sh "$CACHE" "$MODEL" "$OUTPUT"
cmp "$OUTPUT/metrics.json" benchmarks/science/geography/metrics.json
```

The coordinator selects two complete station rosters in numeric ID order.
The isolated [worker](method.py) reads only ordered pairs from stdin, with
no IDs, labels, graph, subgraph membership or measurements. The
[pilot sandbox](../pilot/method.sb) disables the network. The script tests
denial of access to the release, inputs on disk, scorer and project lock.
It freezes the outputs and checks file hashes before loading graphs.
The reported input hash covers canonical JSON without its framing newline.
Two independent runs reproduced the [metrics](metrics.json) byte for byte.

## Results

Across 666 East and 42 flood records, exact equality of both raw coordinates
recovered all 42 co-identity pairs without false positives. Ground truth
joins provider and original station ID. The negative control joins each
roster's local zero-based index, producing 42 false matches, 42 misses and
zero correct pairs. Repeated coordinates in this release make the task
easy. Small coordinate perturbations can break equality. No robustness to
survey error, alias drift or co-located instruments is established.

For each pair the proximity score is the reciprocal of Euclidean distance
in the released coordinate plane, with a floor of 1e-8 on distance. This
symmetric ranking is invariant to swapping the ambiguous axes and cannot
orient an edge. On all 129 connected triples shared between East and flood,
the official pooled AUROC was 0.5010 and oracle maximum F1 was 0.5181
against null 0.5000 and 0.5000 respectively. Both regions produced the
same scores. Overlap and identical coordinates preclude independent
replication. This static approach cannot detect a flood or propagation lag.

| Frozen pilot graph | XY AUROC | Blind Amarth AUROC at longest available window | Rows |
| --- | ---: | ---: | ---: |
| east:confounder_3:0 | 0.25 | unavailable | 0 |
| east:random_3:0 | 0.50 | 0.75 | 361 |
| flood:confounder_3:0 | 0.25 | 0.75 | 126 |
| flood:random_3:0 | 0.75 | 0.50 | 126 |
| east:random_3:68 | 0.75 | 0.625 | 126 |

The comparison uses the [blind pilot](../pilot/study.sh) river.json with
SHA-256 `d060c841f271c71e165ebdb12ca608e7f875f7cf6b0daa5a8b07f95ac7e7b03e`.
Each triple has only six directed candidates after diagonal exclusion.
Blind binary decisions tie often. The two methods have different
information and operating points. Neither test-optimized thresholds nor
these overlapping panels justify a deployment rule or superiority claim.
