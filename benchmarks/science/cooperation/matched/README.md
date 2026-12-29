# Ancillary pre-outcome score comparison

Frozen rationale on exposed synthetic data. This diagnostic leaves both
earlier pilots and their interpretation unchanged. It asks which numerical
differences remain when all paths share a single ordered, externally trusted
batch of 24 T1 requests. It has no authorization, linkage calibration,
causal identification or production acceptance role.

The caller supplies requests reconstructed from admitted measurements and
the frozen logistic model, independently of the LI response. The caller
must bind the roster, model, authorization, scope, revision and complete
response to an independently sealed exchange. No algorithm accepting just
these three arguments can authenticate a jointly substituted transcript.
Require receipt.verify on every batch and reject any mismatch as a whole.
Never use hidden labels, outcomes, new covariates, fitted adjustments,
resampling, post-selection or fallback.

For each booking let a, b and c denote odds for 01, 02 and 12 under the
same balanced two-record logistic model. Report four ordered outputs.

* Direct retains the 01 probability unchanged. It intentionally ignores
  the two bridge scores. Comparing it with a joint computation changes
  evidence use even though the input budget is shared.
* Flat integrates all five admissible states under the same fixed
  Ewens–Pitman (1, 0) prior. In order 000, 001, 010, 011, 012 the relative
  masses are 2abc, a, b, c and 1. Only 000 and 001 join 01. The resulting
  probability is (2abc + a)/(2abc + a + b + c + 1).
* Empirical counts 000 and 001 among all 128 retained LI draws with
  repetitions. No log-target weighting, deduplication or tie breaking.
* Exact sums LI's first two exact state masses. Require agreement with flat
  within absolute 1e-12 per booking, without relative tolerance. Any failure
  rejects the batch. Numerical equivalence is expected by construction.

An empirical deviation measures the realized finite-draw discrepancy.
It cannot establish that the identity model is correct or that correlated
draws are independent. Exact agreement supplies no evidence for a scientific
advantage of one representation over the other.

The controlled regression uses the first development environment of
[BuildBuddy e0ad315e](https://app.buildbuddy.io/invocation/e0ad315e-aacf-45a5-8a40-d0c7edbabbb7),
challengeL only. Freeze the 24 expected requests from the archived blind
projection and frozen comparison table independently of the wire. Retain
the fifth length-prefixed wire of the first environment. Require refusal
on truncation, substitution, duplicate or reordered inputs, changed receipt
data, nonfinite probabilities or wrong booking count. This is a fixed
regression fixture, with no validation or test access.

## Reproduction details

The first line of projected.jsonl has SHA-256
`972a9b57f9e02bd7df31b0ebd3311f969d2afa99308382ed1d40fc7fc9568667`
without the line terminator. Use project with the verified pilot role
dictionary and corresponding history from decisions.jsonl. For each
challenge booking, use the three ordered comparison pins and the frozen
triad_reader reference values in binary pattern order. Use the original
model digest, booking pin and sampler tape as in triad_reader.requests.
Serialize the request tuple with Pydantic TypeAdapter.dump_json.
The wire is the raw fifth payload from wires.bin after its four-byte
big-endian length. Both files store zlib-compressed bytes in base64.
The regression pins the decompressed bytes separately before decoding.

In that fixed example the maximum absolute difference between the flat
polynomial and exhaustive LI was 2.23e−16 or smaller. The maximum absolute
difference between empirical frequency and exhaustive LI was 0.027334
rounded to six decimals. These are control observations only.
