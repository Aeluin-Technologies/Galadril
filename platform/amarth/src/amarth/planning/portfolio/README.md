# Discovery portfolios

The offline `review_methods` function proposes a set of designs for an
authorized projection. It performs no fit. The host must authenticate the
expected registration digest independently and bind the actual projection,
sampling assumptions, unit count, measurement order, protocol, prices and
permitted methods before selection and again before each provider call.

Supply a validated design from exactly one scientific profile. Its reference
method conveys the sampling assumptions. Prices list all methods permitted
for consideration. Changing the method requires revalidation with the actual
provider design type. No assumption can change during selection. Stationary
and switching series have separate profiles. Inferred regimes cannot be
promoted to new independent environments.

| Profile | Eligible evidence products under its assumptions | Sample limits |
|---|---|---|
| [Static](../../../../STATIC.md) | PC proposes CPDAG and separator reports, GES proposes CPDAG and BIC, FCI proposes PAG. Without causal sufficiency only FCI remains eligible. | 256–4,096 independent rows |
| [Stationary](../../../../TEMPORAL.md) | PCMCI+ proposes lagged marks and separator reports. LPCMCI proposes lagged marks and a dynamic PAG. Without causal sufficiency only LPCMCI remains eligible. | 256–4,096 regular ticks |
| [Piecewise stationary](../../../../REGIMES.md) | RPCMCI proposes a retrospective regime partition and lag-one marks under its own assumptions. | 256–512 regular ticks |

Availability describes the provider contract. A provider can return an
empty graph or refuse. Shape, rank, cadence, numerical checks, convergence
and hardware limits remain with their actual owners. A 24-row cohort fails
the size gate for all three profiles. Do not duplicate rows or concatenate
environments to meet a minimum.

Each goal has a positive integer value and may be required. Score a set
by the sum of values for the distinct requested products it can supply.
Discard sets that miss any required product, supply nothing useful or exceed
the registered call count or sum of prices. Maximize value and then minimize
price over the remaining sets. Retain all exact ties without selecting an
arbitrary winner. Preserve each native result, failure and disagreement.
Never orient an edge by voting or combine PAG and CPDAG marks. A goal value
is a declared preference, without a probabilistic interpretation. Prices
are fixed units of the approved protocol, without a guarantee of CPU time.
No past score changes admissibility. A historical projection requires its
own current authorization and scientific review before it can enter a new
protocol. No evidence currently supports learned routing on these fixtures.

Run `//platform/amarth/src/amarth/planning/portfolio:selection_test` on
BuildBuddy. The checks include a hand-derived static menu across 36 budgets,
unresolved ties, key substitutions, hidden confounding, a regime profile
and a synthetic fit through both GES and FCI on the same 512 rows (seed 31).
The fit verifies the contracts. It cannot establish comparative accuracy.
