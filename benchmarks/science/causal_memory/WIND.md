# WIND-1 | pre-outcome commitment

One manual benchmark only. No tuning on replay, policy activation, additional
population, replacement or deletion of runs. Keep previous studies intact.
Freeze code before revealing outcomes. Record any decoding failures and fixes.
Only the public design, generator, names, archive metadata and header were
consulted in preparing this study. This is an external retrospective test on
a known validation collection selected by the authors, not a blind sample
of mechanisms or an independent replication across machines.

## Population and question

Use all 28 randomized protocols of the physical wind tunnel
[wt_validate_v1](https://github.com/juangamella/causal-chamber/tree/main/datasets/wt_validate_v1)
by Gamella, Peters and Bühlmann ([paper](https://doi.org/10.1038/s42256-024-00964-x),
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).
ZIP SHA-256 `7dcb885b1bf69ae0a15a3652fec9707234d5b06a57a37d924a3c9839bb745c72`.
Derive prefix statistics and aggregate comparisons only. The
[generator](https://github.com/juangamella/causal-chamber/blob/main/datasets/wt_validate_v1/generators/binary_interventions.py#L34-L70)
samples a binary assignment after drawing waits. Check design sizes and
assignment against the intended actuator setting. Stop on invalid inputs.
No seed, wait, counter, target suffix, graph validation labels, fixed controls,
timestamps or other outcomes for prediction. Do not join other devices.

For each protocol test the global null that, given its own observed past,
the present assignment is still fair after seeing the current response
vector. Independently start the same procedure predicting the **current**
assignment from the **previous** response as a negative control, charging
row one but making no bet there. The design assumption is fresh fair
randomization with no anticipation, selection, missingness or assignment
leakage, treating the seeded generator as randomized. This cannot be proven
from a fixed archive. Under consistency and faithful execution a rejection
speaks to an assignment response somewhere in the measured bundle at these
settings and lags, potentially in instrumentation. It does not identify
the responsible sensor, direct effect, mechanism or direction of change.
Carryover is allowed in the past. Failure to reject remains unresolved.

## Evidence process

Ordered responses are current_in, current_out, rpm_in, rpm_out,
pressure_upwind, pressure_downwind, pressure_ambient, pressure_intake, mic,
signal_1, signal_2. Within each sensor convert the value into a rank bin
`floor(4 (2L + E + 1) / (2(n+1)))` with L strictly smaller and E equal among
n previous values. Predict assignment from the bin with
[Krichevsky–Trofimov](https://doi.org/10.1109/TIT.1981.1056331) counts.
Starting at one multiply by `(2 n_z + 1)/(n_0+n_1+1)` for label z using
only **previous** counts for that bin. Under the null the conditional mean
of this factor is one. Use exact rational wealth and a fixed convex sum
across sensors, never a product of repeated assignment evidence. See
[Duan et al.](https://proceedings.mlr.press/v177/duan22a.html) and
[Shaer et al.](https://proceedings.mlr.press/v206/shaer23a.html)
for related sequential testing approaches.

Three masks are fixed ex ante. Neutral is uniform. Guided splits capital
equally between neutral and uniform over the engineering candidates below.
Rotated does the same with every candidate shifted one position forward
cyclically in sensor order, a misspecification stress that need not always
be wrong. Both guarantee at least half the neutral wealth at every prefix,
not half the power. The manipulated variable alone supplies the candidate set.

* pot, osr and v with suffix 1 or 2 point to the corresponding signal.
* osr_mic and v_mic point to mic. Other osr pressure suffixes point to
  their matching pressure. Hatch points to all four pressures.
* For in and out, v and osr point to current, res to rpm, load to both.

Require identical candidates through flat records and the Rust ESKG test
peer. This tests a prior and carrier parity, not an ESKG-specific gain or
a live authorization chain. No evidence goes back to a provider.

Absorb the first mixture wealth at least **3360**. By the maximal inequality
for a nonnegative martingale and a union bound across 28 × 3 × 2 paths,
the probability of any false declaration is at most 0.05 under the stated
local null assumptions. Allocators only reveal prefixes of those same
paths. No independence between paths or sensors is required. No claim of
power, calibrated probability of a causal edge or population-level benefit.

## Acquisition and acceptance

One complete row costs one, regardless of physical delay. Each lane gets
1,400 rows, the same designs, ordering, mask inputs and processors.
Hash UTF-8 `wind-v1/` plus CSV stem with SHA-256 for opaque ascending tie
order. Fixed spends 50 per protocol, counting any crossing by then. Both
recyclers preserve this baseline by stopping each at first crossing or 50.
Spend the residual one row at a time on unresolved, unexhausted streams.
Balanced chooses fewest consumed then hash. Forecast chooses highest
expected one-step log growth divided by remaining log distance, then
fewest consumed then hash. Recompute only the acquired stream.

For each past joint bin tuple h, forecast q(h) by averaging the current
per-bin KT probabilities of label one using sensor shares of current wealth.
Average `q ln(2q)+(1-q) ln(2(1-q))` over the empirical multiset of h and
divide by `ln(3360/W)` at current wealth W. This plug-in assumes stable bin
frequencies and predictive adequacy. It is a prioritization proxy, not a
calibrated crossing probability or an optimal dynamic program. The scheduler
must not see future outcomes, positions of crossings or protocol semantics.

Primary finite-population criterion is strictly more current declarations
for neutral forecast than neutral fixed, no lost fixed declaration and
zero negative-control crossings in all arms. Separately require a strict
surplus over neutral balanced to credit the **forecast**. Compare all nine
lanes on both clocks, including gained and lost cases, unresolved counts,
spend, CPU and elapsed time. Contrast guided and rotated versus neutral
within each scheduler and report difference-in-differences. Report the
clairvoyant ceiling by buying cheapest first passages within budget, also
conditional on protecting the first 50. Inspect no more than 1,400 rows
per protocol for ceilings. Keep oracle and delivery overhead separate.
Report all failures. One platform, dependent experiments and selected
settings preclude a sampling confidence interval for scheduler superiority.

### Implementation conventions fixed before execution

The half-wealth inequality compares unstopped mixtures on the same prefix.
The first lagged observation enters neither rank nor KT counts until the
second flag arrives. Designs must have at least 50 rows. Protected oracle
prices are excess costs above 50, paid from savings on earlier crossings.
For priority only, use binary64 with log1p below a relative gap of one
and floor the distance at the smallest positive normal binary64 value.
Use exact arithmetic for all decisions. CPU measures the Python process.
Wall time includes subprocesses. Full archive decoding precedes allocation.
A paid observation means logical access inside a retrospective replay.
Public hashes are tie breakers, not a confidentiality mechanism.
