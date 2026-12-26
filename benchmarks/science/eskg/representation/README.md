# Matched representation controls

This package implements the shared representation input to the matched
evaluation. Leave the prior [negative S run](../README.md) unchanged.
Preserve every original reference in the grader's denominator. Freeze
the common capacity, tokenizer, model fingerprints, tie policy and
failure accounting in the matched protocol before any scoring.

The coordinator authenticates a history and strips all identifiers,
annotations, answers and question text before projecting roles, contents
and recording minutes. Preserve repeated sessions as distinct occurrences.
The private coordinator retains source offsets and the original ordinal
map. Send only the declared passages and allowed triples to each method.
Use separate calls for each history, arm, capability and recording cut.

Release order uses a calendar-day seal. Stable minute order sorts the same
universe. Strict as-of admission removes later minutes before statistics,
candidate allocation, tokenization and indexing. Compare those changes
separately. Times have no zone. The calendar date and local 24-hour clock
are authoritative here. Validate the weekday token but ignore its
redundant meaning. The supplied time describes a recording, not the
validity of an event. There are no authenticated correction predecessors
or valid-time intervals in this schema. A host supporting such revisions
must select recorded heads before testing valid-time membership.

Preserve all turns normalized by a single space between whitespace-separated
tokens. The primary decomposition splits once at a turn boundary closest
to half the normalized Unicode character count. Resolve exact ties at
the earliest boundary. Additional feasibility views isolate each turn or
pair a user with its immediately following assistant. Keep orphan turns.
Pool by the first ranked child before the five-session cutoff. Context
uses the child's unaugmented text under the same token allowance.

For a separate factual contrast prepend up to eight literal user sentences
in turn and source order. Retain the full original alongside this prefix.
Keep half-open Unicode code-point offsets in the original turn. Each
literal triple describes what the user wrote. It adds no independent
evidence and supplies no semantic verification. This controlled extractor
cannot stand in for official model extraction or recognition.

## Literal inventory and budget boundaries

The controlled grammar is case-sensitive and English-only. Match a complete
sentence at turn start or after a period, exclamation mark or question mark
followed by whitespace. Require a period or exclamation mark at the end and
a whitespace boundary or end of turn. Whitespace normalization is identical
to that of passage text. The subject is the literal pronoun I. The predicate
list in [views.py](views.py) accepts selected first-person forms including
explicit negative auxiliaries. The entire remaining object must contain
an alphanumeric character and fit 256 code points. Preserve the wording,
even for reports that conflict. Short forms, embedded punctuation and
abbreviations can lose cues or produce misleading fragments. The common
speaker can also create a hub. Audit both effects separately. Record
discarded matching clauses in the overflow count. Empty inventories are
legal. Model or permission failure cannot be recoded as empty extraction.

The coordinator must reject invalid or duplicate inputs at the authenticated
wire, bound decoding and enforce all matched model, template, adapter and
resource ceilings. This module checks the 512-session and 4,096-unit counts,
one MiB per normalized session and rendered piece, 16 MiB of rendered text,
and nonempty turns. It also guards raw per-session turn and character counts
at 2²⁰ before whitespace normalization. Charge framing and the query outside
this module. Empty eligible histories have no pieces. Validate exhaustive
output completeness separately for methods requiring every passage. The
pooling operation accepts partial positive-only lists.

The eight synthetic tests cover 120 complete permutations of five passage
occurrences, time ties, duplicate sessions, late exclusion, unmatched turns,
source offsets, negation, malformed projections and budget refusals. Use
`//benchmarks/science/eskg/representation:test_views` via BuildBuddy.
