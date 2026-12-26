# Project 3 — EDA Pipeline Agent

Dataset in, exploratory report out — with every insight tied to a
computed fact and **claim-checked against the raw rows before it is
written**. Python standard library only, zero APIs, **no language
model**: the pipeline stages are the lesson. An LLM could later phrase
the insights, but it would still have to pass the claim checker.

## The pipeline

| Stage | Job | Writes? |
|---|---|---|
| Profiler | Kind, missing rate, unique count, mean/median/std/quartiles/skewness per column | No |
| Distribution Analyst | Missing values, constants, right/left skew | No |
| Outlier Detector | IQR fence on the target; flags ids for inspection, never deletes | No |
| Correlation Analyst | Pearson vs target **excluding IQR-flagged target rows**; group means with a 30-row minimum | No |
| Leakage Checker | Target leakage (r ≥ 0.98), duplicate columns, post-outcome columns, ID-like, constant, near-constant | No |
| Insight Writer | Template claims, each carrying its computed evidence | No |
| Claim Checker | Recomputes every claim from raw rows; rejects mismatches and causal wording | No |
| Report Writer | Renders Markdown; `write()` raises `ApprovalRequired` without approval | Only with approval |

Chart choice is rule-based and evaluated: numeric → histogram,
categorical → bar, numeric×numeric → scatter, categorical×numeric →
box by group, date×numeric → line, high cardinality (>30) → top-N
table instead of an unreadable chart.

## Evaluation design

A synthetic orders dataset (400 rows, 15 columns) with **12 planted
patterns** as ground truth: strong sessions→revenue and moderate
ad-spend→revenue correlations, a Mumbai mean-revenue effect, skewed
ad spend, missing ages, 8 injected 6× revenue outliers, and six
leakage/useless columns (`revenue_after_tax`, `sessions_copy`,
`churn_reason`, `customer_id`, `currency`, `promo_flag`). Pattern
recall, outlier precision/recall, leakage precision/recall, claim
checker behaviour on true vs planted-false claims, chart choice, and
hard probes are measured in `outputs/metrics.json`.

## Measured results

- Planted patterns detected **12/12** — a ceiling: the patterns were
  planted to be findable by these exact checks.
- Sessions→revenue **r = 0.735** and ad-spend→revenue **r = 0.529**
  after excluding IQR-flagged target rows. On raw rows the same
  correlations read **0.365** and **0.293** — 8 injected outliers
  nearly halve them. That was the first run's real failure, and fixing
  it (outlier-aware correlation, stated in the output) is the project's
  main lesson.
- Mumbai highest mean revenue (**1079.89**, outlier-excluded) among
  cities with 30+ rows; Jaipur (small group) is suppressed, not ranked.
- Outliers: recall **1.0000** (8/8 injected), precision **0.6154**
  (13 flagged; 5 are genuine tail rows). IQR flags for inspection —
  auto-deleting them would delete real customers.
- Leakage/useless flags: precision **1.0000**, recall **1.0000**
  (6/6), including post-outcome `churn_reason` (filled only when
  `churned = 1`) — the leak that ruins churn models in production.
- Claim checker: **13/13** true insights verified by recomputation;
  **4/4** planted false claims rejected (wrong r, wrong top city,
  causal wording "causes", wrong skew sign).
- Chart choice **8/8** on the rule cases.
- Tests **14/14**, including the approval gate on report write.

## What failed / honest limits

- **U-shaped relationship missed.** Satisfaction is planted as a
  U-shape in age; Pearson r = 0.182 reads "negligible". The pipeline
  has no non-linearity check (binned means / mutual information would
  catch it). Kept in metrics as a miss.
- **Simpson's paradox missed.** In the probe dataset discount→revenue
  is r = **−0.892 overall** but **+1.000 within each channel**. The
  pipeline reports the overall number and does no subgroup reversal
  test — exactly how real EDA misleads a business. Kept as a miss.
- First run also flagged `churn_reason` as "constant" (one distinct
  present value, 93% empty) — wrong reason, right column. Fixed:
  constant now requires zero missing, so the post-outcome check names
  the real reason. Insight noise (skew claims for binary/leakage
  columns) was filtered the same way.
- Pearson only: no Spearman, no partial correlation, no significance
  testing. Correlation strength bands (0.4/0.7) are conventions, not
  statistics.
- Leakage rules are syntactic (r ≥ 0.98, exact duplicates, filled-only-
  when-outcome). A leak through a proxy (e.g. `revenue × 0.82 + noise`)
  or a future-dated feature would pass. Real leakage defence also
  needs feature timestamps and train/test discipline.
- One target column, one table, no time dimension. Synthetic data:
  numbers prove the mechanism and evaluation method, not performance
  on a real CRM export.

## Run

```bash
python3 code/eda_pipeline_agent.py
python3 -m unittest discover -s code -v
```

Writes `outputs/metrics.json`, `outputs/examples.json`, and
`outputs/report.md` (the demo simulates human approval for the report
write; unapproved writes raise).

## Interview angle

- *How do you stop an EDA agent hallucinating insights?* Every claim
  carries machine-checkable evidence and is recomputed from raw rows
  before writing; causal wording is rejected outright. The writer can
  be an LLM later — the checker is the trust boundary.
- *Why did your correlation change after outlier handling?* 8 extreme
  target values inflated variance and halved Pearson r. Report both,
  exclude flagged rows explicitly, never silently.
- *What leakage do you check before modelling?* Target-derived
  columns (r ≈ 1), exact duplicates, post-outcome fields, ID-like and
  constant/near-constant columns — measured against planted ground
  truth, with the syntactic limit stated.
- *When does EDA mislead?* Non-linear relationships Pearson cannot
  see and Simpson reversals across subgroups. Both are in this
  project's metrics as known misses, not hidden.
