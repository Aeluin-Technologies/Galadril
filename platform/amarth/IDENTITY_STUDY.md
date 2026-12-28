# Outcome-blind identity sensitivity, revision 1

This offline control tests one direction of information flow. All data are
synthetic. It supplies no calibration evidence and grants no operational
rights. The LI and Amarth processes share neither models nor a database.

## Frozen inputs

Use the original UTF-8 bytes from the LI-ESKG SpiceDB qualification
`test_identity_hypothesis_exchange` on top of multimodal revision
`1e8d1439d44f5cf9761755df051533c9179213fd`. The two journal cuts
have SHA-256 commitments, in order,

- `f0b0507cdb295f90bcbdc42bbbe1966b9fa9aa29fef229d0bb8594a53c9c3793`
- `6f3a178293ba802292f1162ae06881f3cfdc39fb48dcc861a98c50d297b89ec3`

Verify the commitments against a separately reviewed producer replay.
The single test tenant is tenantA. The issuer is li/node/view/study,
scope view@1, identity anchor@1, valid interval [10,70), read at 10.
Operation correction supersedes first. IDs 2/1 and 2/2 (A and B) are
distinct subjects. Only the name of 2/3 (C) changes, from arden to stone.
All three share postcode 110. LI uses no treatment or response values.
Pass the unmodified JSON as an opaque archive in a GOL study receipt
with kind IdentityHypothesis, for the identity question. Never interpret
it as a postcard record. Keep the three observations, three evidence
roots and four dependencies in order under one view. Their separate
obligations confer no additional statistical weight. The test host
supplies the authorized cut independently of the offer. Require both
read and release. A digest or an archived JSON file conveys no authority.

## Predeclared contrasts

Fix the population of 18 throughout. For the 16 known subjects take four
replicates of each (X,Y) in {(0,0),(0,1),(1,0),(1,1)}. A and B have binary
outcomes 1 and 0. For these two subjects the exposure registry is complete
and C is its sole possible treatment entry. This closed-world assumption
is essential. In the exact joint law 010 treats A, 011 treats B and 012
treats neither. The third identity in 012 is outside the cohort.

Assume randomized assignment, consistency, no interference and positivity,
with the graph X → Y and independent units. For each labeling use DoWhy
0.14 backdoor linear regression, treatment 1 vs 0, no adjustment and no
refutation simulation. Compare with the difference of the two empirical
means to absolute error 1e-10. Expect +1/9, -1/9 and 0 respectively.
These are constructed contrasts under assumptions, not known causal truths.

Use the whole joint distribution q(z | linkage records). Freeze it before
opening outcomes. Compute m = Σ q(z) b(z) and Σ q(z) (b(z) − m)².
The latter describes variation across assignments only. No global
confidence interval, significance, calibrated posterior or decision follows.
Never substitute pair scores, multiply marginal probabilities, reweight
by outcomes, combine revisions or return descendants as new linkage evidence.
Change every outcome to its complement as a negative control. The effect
must reverse and the identity distribution must remain identical.

Reject any unknown cut, revision mismatch, denied use, byte drift,
incomplete support, nonpositive or nonfinite mass, nonzero omitted mass,
failed identification, unexpected adjustment or numerical disagreement.
Never drop an invalid branch. Keep each estimate attached to its input
cut and shared lineage. The correction invalidates current use of the
first estimate. Historical replay requires an explicit historical grant.

A rival explanation is a misassigned treatment rather than a different
mechanism. Verify the registration independently before choosing between
the alternatives. No Vision publication or independent corroboration
channel is part of the protocol.
