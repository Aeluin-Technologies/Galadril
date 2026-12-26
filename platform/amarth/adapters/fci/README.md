# Static discovery matrix import

This standalone adapter accepts an authenticated, already decoded endpoint
matrix and its ordered variable manifest. It preserves the input frame,
including isolates, worker decorations, conflicting proposals, unavailable
separator logs, repeated observations and ambiguous triples. There is no
worker launch, graph publication, identification or permission grant here.

The host binds the immutable protocol to the exact artifact, sample and mask,
CI method, selection event, orientation policy, limits, termination and test
log. Validate admission before worker access, enforce allocation limits before
wire decoding, then recheck authority and inherited restrictions at release.
A falsely attested column mapping cannot be detected from numbers alone.
The FCI frame additionally requires the parallel worker edge list resolved
independently against the same manifest. A disagreement rejects the frame.

## Algorithms and evidence

- The [causal-learn FCI interface](https://causal-learn.readthedocs.io/en/latest/search_methods_index/Constraint-based%20causal%20discovery%20methods/FCI.html)
  supports depth and discriminating path limits. The pinned
  [0.1.4.8 release](https://pypi.org/project/causal-learn/0.1.4.8/) was
  inspected at `graph/Endpoint.py`, `graph/GeneralGraph.py` and
  `search/ConstraintBased/FCI.py`. Entry (i,j) describes the endpoint at i.
  Zero is absence, −1 a tail, 1 a head and 2 a circle. The importer refuses
  composite endpoints. It retains the worker's dd/pd and nl/pl labels
  without promoting them to extra causal conclusions. The FCI public return
  lacks the internal separator table. Its absence is retained.
- Stable [PC](https://causal-learn.readthedocs.io/en/latest/search_methods_index/Constraint-based%20causal%20discovery%20methods/PC.html)
  needs sufficiency and no selection. A double head in this profile causes
  abstention. Circles are invalid. PC uses D1 CPDAG reconstruction and FCI
  uses D1 PAG reconstruction. This checks only the structural class.
- [pcalg](https://rdrr.io/cran/pcalg/) 2.7-11 uses the
  [amat.pag convention](https://rdrr.io/cran/pcalg/man/amatType.html) with
  the endpoint at j, circle 1, head 2 and tail 3. The RFCI test transcribes
  the four-variable [published oracle example](https://rdrr.io/cran/pcalg/man/rfci.html)
  for format comparison. R was unavailable for a live replay.
  [Colombo et al., §3.3, Figures 2 and 3](https://arxiv.org/pdf/1104.5617)
  explain why an RFCI result can retain extra adjacencies. Every RFCI
  import remains explicitly tagged and abstains from unrestricted PAG
  promotion. A capped FCI run keeps its FCI identity.

Worker failure, missing evidence and malformed responses return no report.
A structurally readable result can abstain because of a cap, ambiguity,
conflict, background restrictions, RFCI semantics or failed class validation.
The class receipt's complete separation vector checks any supplied separator
under D1's [canonical pair and conditioning-mask order](../../native/graph/src/classes.rs).
The decoder accepts up to 256 variables, 65,536 reports of each kind and
262,144 conditioning occurrences. D1 has a separate exhaustive work ceiling.
Requalify the receipt decoder if the signature order or eight-variable
class profile changes.

## Reproducing the causal-learn cases

The test vectors were captured from 0.1.4.8 using its d-separation oracle.
The data array supplies the shape only. The first DAG has observed nodes
0 through 3. The second additionally has a hidden parent numbered 4.
Use a fresh worker per call. For PC retain all ordered separator records,
including both copies of identical tests.

```python
import networkx as nx
import numpy as np
from causallearn.search.ConstraintBased.FCI import fci
from causallearn.search.ConstraintBased.PC import pc

data = np.zeros((10, 4))
observed = nx.DiGraph([(0, 1), (2, 1), (1, 3)])
hidden = nx.DiGraph([(4, 0), (4, 1), (0, 2), (1, 2), (2, 3)])
for dag in (observed, hidden):
    graph, edges = fci(
        data, independence_test_method="d_separation", true_dag=dag,
        alpha=0.05, depth=-1, max_path_length=-1, show_progress=False,
    )
    print(graph.graph.tolist())
    print([(str(e), [p.name for p in e.properties]) for e in edges])
result = pc(
    data, indep_test="d_separation", true_dag=observed, alpha=0.05,
    stable=True, show_progress=False,
)
print(result.G.graph.tolist(), result.sepset.tolist())
```

The test target `//platform/amarth/adapters/fci:fci_test` uses recorded
vectors. It does not run either external library. The fixtures qualify
neither empirical CI tests nor the full FCI/RFCI algorithm comparison.
