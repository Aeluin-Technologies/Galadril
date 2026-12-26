# Private PCMCI+ tensor adapter

This Rust boundary accepts labelled Tigramite 5.2.10.1 worker frames for
analytic ParCorr on real-valued regular series. It has no Python runtime,
release port or integration with the existing PCMCI router. The legacy
positive-lag projection drops self-history, selects a single lag and places
one corrected value in both significance fields. It cannot supply this
profile. Replay from admitted evidence is required.

The caller authenticates the isolated worker and immutable protocol before
import. Pin its artifact, sample and mask, column map, assumptions, alpha,
collider and conflict policies, history and conditioning limits, correction,
phase, execution status and test receipts. Label cells at extraction.
The decoder compares those labels with an independently supplied ordered
manifest. Numeric values transposed before labelling, a falsely attested
correction or a forged worker identity cannot be detected from numbers
alone. Require byte and allocation ceilings before transport decoding,
fresh admission and a fenced release at the host.

In Tigramite 5.2.10.1 the return from `_pcalg_skeleton` precedes correction.
The enclosing `_pcmciplus_mci_skeleton_phase` applies BH before returning.
Both boundaries carry the same interim marks. On the fixture below the
lag-one value for the first self-history changed from 0.19435590530913824
to 0.31096944849462116. An interim frame cannot attest which boundary
produced its matrix, so only runs configured with `fdr_method="none"`
qualify for skeleton import. Final frames retain both correction profiles.

The frame holds graph strings, p_matrix, val_matrix, sepsets and ordered
ambiguous triples. This profile requires conf_matrix to be absent or None.
Each cell carries the source at minus lag and the target at tick zero.
The adapter preserves all cells and never selects strongest lags. Zero-lag
mirrors retain both entries. Its directed contemporaneous subset passes
the shared DAG validator independently of unresolved, conflict and interim
codes. This check grants no causal interpretation. Matrix values need
separate test receipts to establish which hypotheses were tested. The
decoder caps cells and ambiguous triples at 65,536 each and separator
occurrences at 262,144. The index takes O(c log c) time and O(c) space
for c cells. The caller budgets input and output storage separately.

## Differential replay

The two reference matrices in src/tests.rs were captured with the locked
Tigramite version and the following generator. The worker default excludes
contemporaneous entries from BH. Both outputs preserve the same arrow at
zero and two positive lags on the same pair, plus a self-history at lag two.
The fixture tests conversion only. The worker's finite-sample findings do
not establish recovery of the data-generating process.

```python
import numpy as np
from tigramite import data_processing as pp
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.pcmci import PCMCI

rng = np.random.default_rng(42)
data = rng.normal(size=(500, 2))
for t in range(2, len(data)):
    data[t, 0] += 0.5 * data[t - 1, 0]
    data[t, 1] += (
        0.8 * data[t - 1, 0] - 0.7 * data[t - 2, 0] + 0.6 * data[t, 0]
    )
for fdr in ["none", "fdr_bh"]:
    result = PCMCI(
        dataframe=pp.DataFrame(data),
        cond_ind_test=ParCorr(significance="analytic"),
    ).run_pcmciplus(
        tau_min=0,
        tau_max=2,
        pc_alpha=0.01,
        fdr_method=fdr,
        contemp_collider_rule="conservative",
        conflict_resolution=True,
        reset_lagged_links=True,
    )
    for key, value in result.items():
        print(key, repr(value.tolist() if isinstance(value, np.ndarray) else value))
```

Run the independent Bazel target
`//platform/amarth/adapters/discovery:pcmci_plus_test` with the repository's
remote configuration. It uses captured vectors and synthetic rejection cases.
