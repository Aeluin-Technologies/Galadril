# Read an admitted study receipt

This private host adapter narrows the immutable GOL scientific read to a
single nominal record. It does not publish claims. The input is a small
study with a frozen protocol, an original source and a provider replay
archive. Keep the three original byte strings, including any floating point
formatting. Version 1 accepts one byte through one MiB per string.

An issuer assigns distinct SHA-256 commitments to the physical occurrences.
The study protocol must specify the position and content binding, order of
all roots, and the role of each selected position. Each receipt records
SHA-256 of the three byte strings and of each of the two sequences of
concatenated 32-byte commitments. Both orders matter. Selection is nonempty
and without replacement. The 1–4,096 bound on the full roster follows GOL.
Unselected rows can influence selection, so they remain dependencies.

## Trust boundaries

1. A trusted host preauthorizes ingress and lookup in the same tenant and
   snapshot. It accounts for the presented data's own IFC and provenance in
   gate control, including malformed requests. It authenticates the exact
   schema, contracts and their definitions, route and issuer independently.
2. Admission verifies the provider replay, positions, population, assumptions
   and scientific meaning. It seals the resulting record with the run,
   result kind, subject, versions, all guards, aliases, roots and permission
   history. Different result kinds need distinct declarations and seals.
   The same archive may support several readings of a single experiment.
   Counting those readings as independent samples would reuse evidence.
3. The consumer presents original bytes, occurrence commitments, contract
   references, run and scope. GOL checks the flow before the live read.
   After approval the adapter verifies the selection, exact record and root
   order. GOL checks the interned handles, run and producer and repeats
   authorization for release. Failure invalidates the computation.
4. Only the original reviewed manifest is returned. Its obligations survive
   the read. Every later effect requires fresh authorization. A digest is
   neither an authority credential nor proof of scientific validity.

The boundary tests use GOL with a controlled authorization callback.
No operational IAM, ESKG persistence or Vision integration is exercised.
