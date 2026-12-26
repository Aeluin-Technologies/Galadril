# Offline static discovery

Use [fit_static](src/amarth/discovery/constraint.py) only on an authorized,
single-scope projection. A `StaticDesign` pins the method and column order.
The caller supplies 256–4,096 independent rows with three or four complete
continuous variables. The provider receives anonymous columns. Retain the
returned design and matrix together under the same access restrictions.
There is no service entry point, GOL release receipt or graph write.

The design requires independent sampling units, an acyclic faithful linear
Gaussian generating model and absence of selection bias. These declarations
are study assumptions. The adapter checks shape, finiteness and numerical
rank of the covariance matrix. It cannot verify the sampling plan. Windows
from one series, pooled environments and dependent identity partitions are
outside this profile.

| Method in causal-learn 0.1.4.8 | Additional assumption | Candidate and retained evidence |
|---|---|---|
| Stable PC, Fisher Z at 0.01 | Causal sufficiency | CPDAG marks, ordered separator reports and a separate exhaustive CI replay table. The latter does not trace which tests the search performed. |
| FCI, Fisher Z at 0.01, unrestricted depth and path length | Hidden common causes permitted | PAG marks, companion edges and provider properties. The public result lacks separator reports. No inference uses the property labels. |
| GES, Gaussian local BIC with penalty coefficient 0.5 | Causal sufficiency | CPDAG marks and the provider score. Compare BIC only under the same data, variables and score convention. |

Entry `[i][j]` describes the mark at i. Zero denotes absence, −1 a tail,
1 an arrowhead and 2 a circle. Circles and double heads are rejected for
the CPDAG profile. Class names describe the expected family. An independent
whole-class check is still required before certification. No mark identifies
an intervention effect or supplies a named missing variable. Unsupported
methods, including RFCI, fail at admission. No substitute method is run.

## Regression protocol

Run `//platform/amarth/tests:test_static` on BuildBuddy. The
[fixtures](tests/test_static.py) preserve the earlier four-column design
with independent standard Gaussian noise and seeds 41, 42 and 43. Each
method sees exactly the same 2,048 rows per seed. The test compares the full
native matrix with the expected equivalence class for X → Y ← Z and Y → W.
All nine matrices matched in the initial run. This small, strong-signal
regression gives no population error rate, calibration or ranking of methods.

Two additional projections hide a generated common cause. In
X → Y ← U → Z ← W the two unshielded colliders compel heads at Y and Z.
In X ← U → Y with an independent Z, FCI leaves X and Y unresolved. Both
direct orientations and a shared cause remain possible. A randomized
intervention on X with measured Y could distinguish an effect of X from
the other two explanations under valid intervention assumptions. A null
result alone would still leave the reverse direction and confounding open.

Retain failures as well as successes. Broader qualification needs weak and
near-singular signals, misspecification, oracle class checks, independent
datasets, costs and abstention rates. None of these fixtures authorizes
promotion to an ESKG assertion.
