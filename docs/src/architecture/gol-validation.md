# Runtime invariant validation

A passing invariant is not authorization to modify an instance. The host must
still verify live SpiceDB and Cedar obligations, IFC dependencies and destination
constraints, tenant and generation pins, reference existence, authorized current
state, and the atomic effect boundary. A host must refuse missing bindings and
unsupported capabilities; it cannot convert an unavailable contract into an
unconditional acceptance.

These checks prove neither all GOL business rules nor non-interference of every
Galadril computation. External adapter comparisons, general functions, action
execution, recursive graph evaluation, and automatic reference traversal remain
outside this bounded kernel.

See the [pinned GOL specification](https://github.com/Aeluin-Technologies/GOL/blob/0e58f1990c6cb1f289719c079a64e4af8ea34a43/docs/gol-validation.md) for this contract.
