# Learning Notes — Project 3 EDA Pipeline Agent

## What I built
Eight deterministic stages: profiler → distribution analyst → outlier
detector → correlation analyst → leakage checker → insight writer →
claim checker → approval-gated report writer. Synthetic 400-row orders
dataset with 12 planted patterns as ground truth.

## Key numbers
- Patterns 12/12 (ceiling — planted to be findable).
- Sessions r 0.735 outlier-excluded vs 0.365 raw; ad spend 0.529 vs 0.293.
- Outliers recall 1.0, precision 0.6154 (IQR flags genuine tail too).
- Leakage precision/recall 1.0/1.0 (6/6) — syntactic rules, stated limit.
- Claim checker 13/13 true pass, 4/4 false rejected. Chart choice 8/8.
- Tests 14/14.

## What failed first
1. Correlations computed on outlier-contaminated target: sessions read
   r=0.39 "weak" and the strong-pattern check failed. Fix: exclude
   IQR-flagged target rows from correlation and group means, and make
   the claim checker recompute on the same excluded set — checker and
   writer must share the exact data definition or verification is theatre.
2. `churn_reason` flagged "constant" (one distinct present value, 93%
   empty) instead of post-outcome leakage. Fix: constant requires zero
   missing. Right column, wrong reason still counts as a bug — the
   reason is what a human acts on.
3. Insight noise: skew claims for binary and leakage columns. Filtered
   by unique-count > 2 and leakage exclusion. An EDA report nobody
   reads because of noise is a failed report.

## Honest misses kept in metrics
- U-shape age→satisfaction: Pearson r=0.182, undetected. Next step
  would be binned-mean non-linearity check.
- Simpson's paradox: overall r=−0.892, within-channel +1.000,
  undetected. Next step: subgroup reversal test for categorical splits.

## Interview lines
- "The claim checker is the trust boundary; the insight writer is
  replaceable, including by an LLM."
- "Outliers halved my correlation; I report raw and excluded, never
  silently clean."
- "Post-outcome leakage (churn_reason) is the leak that actually
  kills churn models — I test for filled-only-when-outcome."
