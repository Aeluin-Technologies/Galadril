# Amarth structural kernel

The standalone crate consumes a host-resolved, immutable study manifest.
A scope represents tenant, issuer, workspace and collection. The trusted
host injectively interns owner system and installation into the issuer
handle, object kind and key into the revision handle, and complete deployed
variable definition, measurement, scale and perspective into each study
key. Each handle must resolve to one immutable payload with all security
obligations. Kernel equality checks cannot authenticate those bindings.
An edge premise references a manifest including evidence, assumptions,
uncertainty and revision dependencies. The host checks expiry, scope,
invalidation and authority before work and at a fenced release. There is
no storage, cross-request cache, inference or release port in this crate.

## Structural limits

- Sparse assembly sorts variables and canonical endpoint pairs. Checking
  membership, directed order and the independent rank certificate uses
  ordered maps. Time is O((V + E) log(V + E)) and space is O(V + E).
  Admission defaults to 4,096 vertices and 65,536 edges. Absolute caps
  are 65,536 and 262,144. A DAG may retain hidden nodes. ID ADMGs retain
  bows and reject explicit hidden, noise and selection vertices.
- Reference d/m-separation traverses simple paths on at most 63 vertices.
  Active path witnesses index the checked graph's canonical edges.
  An exhausted search yields an error. Class validation covers at most
  eight static variables, 65,536 assignments and eight million signature
  entries across assignments. It enumerates the entire skeleton, checks
  ancestry and maximality, groups exact separation signatures and compares
  every proposed mark. The default budget of one million exhaustive work
  units is capped at fifty million. Each assignment, query and scanned
  path or ancestry edge spends one unit. Signature bits follow ascending
  vertex pairs then ascending conditioning masks excluding both endpoints.
- Finite expansion uses a single regime and explicit historical occurrences.
  The kernel binds transitions and innovation references without executing
  them. Linear blocks check exact rational contraction and residual bounds
  for integer proposals under hard clamps. The original matrix norm bounds
  all principal submatrices. Arbitrary nonlinear equations are unsupported.
- Relational grounding covers a single bipartite one-hop rule with distinct
  entity occurrences, typed attributes and optional singleton or many
  cardinalities. Evidence applies only to the supplied skeleton.

## Verification

Run the Bazel target `//platform/amarth/native/graph:graph_test` through
BuildBuddy. From this directory run `verus --crate-type=lib src/rank.rs`
for the production predicate and path lemma. The predicate implies both
endpoint ranks are in range and strictly increasing. Induction excludes
a directed closed walk of positive length. The proof assumes a stable
one-to-one mapping from vertices to ranks and complete edge traversal.
The Rust verifier checks these premises by permutation equality, map
lookup and iteration over the canonical edges. Map semantics, traversal,
class reconstruction and the surrounding host are outside the proof.

## Separation lookup by occurrence

Use `CheckedGraph::signature_separated` for static checked MAG, CPDAG
and PAG queries on resolved variable IDs. This reads the complete
signature without orienting edges or narrowing the model class. Lookup
ranks the unordered pair in the strict upper triangle and removes the
two endpoint bits from the conditioning mask. Generation still enumerates
all legal subsets independently. The typed lookup cannot establish an
extra restriction such as absence of selection in a relational design.

The Verus check in `src/rank.rs` also covers the executable signature
index arithmetic. For pair ordinals below 28, widths up to 64 and
subset ranks below the width, the resulting index is in that pair's row
and below 1,792. Rust checks the actual receipt length. Rank construction
and mask compression are outside this proof. Differential tests compare
all 1,792 queries in both endpoint orders against direct path search on
an eight-vertex MAG.
