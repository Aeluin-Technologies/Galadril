# Finite identification replay, receipt profile 1

Use the five-variable protocol in docs/src/science/amarth/identification.md
at 4a4f8b6fa250387890666d57b69df454f22e5260. The independent reference
is the finite_test output of BuildBuddy 4fc5da0f-a6ae-4931-a0af-96f1b2256db5.
Commit to all 12,288 rows, including 2,048 primary questions and 10,240
additional checks. Each graph has two 64-byte observational tables in
offset order 2, 3. Each table contains 32 unsigned little-endian 16-bit
counts over B, C, D, X, Y with Y fastest. Select every table in ascending
mask and offset order. Hash the ASCII domain amarth.finite.v1/table/
followed by the zero-based big-endian u32 table index and all 64 bytes.
The table index is twice the mask plus offset minus two.

The source is finite-input.bin and the archive is finite-observed.tsv.
The independent exact oracle in finite-exact.tsv is part of this plan,
with SHA-256 69bb1c2249b4d0f1f5aa4ec9a4e763e4f6ee73f936f7561466db83ec91411267.
The numerical gate compares the two Y probabilities and event mass for
each functional with absolute error strictly below 1e-10. Obstructions
require the matching verdict. Conditioning uses one binary baseline C.
This profile covers the specified graph family and question set only.

The Identification role describes the complete replay, including negative
results. It never asserts that every query is identifiable. The GOL read
checks the bound receipt and the controlled obligations. Scientific replay
is checked separately. No proof of empirical truth, operational authority,
publication or permission to act follows.
