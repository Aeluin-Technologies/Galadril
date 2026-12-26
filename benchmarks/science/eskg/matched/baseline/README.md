# Historical replay inputs

The signed de1c23feb revision contains the original complete study.
These two files retain the exact build declaration and checksum manifest
from that revision. The only change in the current parent manifest is
the digest of the Bazel file. The matched grader may now import the
existing validated history adapter. No scoring code, outcomes, predictions,
study parameters or data checksums changed for this import.

Run `shasum -a 256 -c replay.sha256` in the ESKG benchmark directory
at the corresponding revision. For exact numerical reproduction use the
original revision, including the original versions of the Rust kernels.
