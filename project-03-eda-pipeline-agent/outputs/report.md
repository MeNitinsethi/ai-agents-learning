# EDA Report (synthetic orders)

Rows: 399 unique revenue values; columns: 15.

## Verified insights

- [verified] sessions has a strong positive correlation with revenue (r=0.735).
- [verified] ad_spend has a moderate positive correlation with revenue (r=0.5286).
- [verified] Mumbai has the highest mean revenue (1079.89) among cities with 30+ rows.
- [verified] age is missing in 3.5% of rows; decide imputation before modelling.
- [verified] ad_spend is right-skewed (skewness 2.288); report median, not just mean.
- [verified] satisfaction is right-skewed (skewness 2.582); report median, not just mean.
- [verified] 13 revenue values sit outside the IQR fence [-75.75, 1975.98]; inspect before deleting.
- [verified] Do not use customer_id as a feature: id_like_unique.
- [verified] Do not use revenue_after_tax as a feature: target_leakage_r>=0.98.
- [verified] Do not use currency as a feature: constant.
- [verified] Do not use promo_flag as a feature: near_constant.
- [verified] Do not use sessions_copy as a feature: duplicate_of_sessions.
- [verified] Do not use churn_reason as a feature: post_outcome_of_churned.

## Column profile

| Column | Kind | Missing % | Unique |
|---|---|---|---|
| customer_id | categorical | 0.0% | 400 |
| age | numeric | 3.5% | 43 |
| city | categorical | 0.0% | 5 |
| channel | categorical | 0.0% | 3 |
| sessions | numeric | 0.0% | 25 |
| sessions_copy | numeric | 0.0% | 25 |
| ad_spend | numeric | 0.0% | 394 |
| discount_pct | numeric | 0.0% | 218 |
| satisfaction | numeric | 0.0% | 258 |
| revenue | numeric | 0.0% | 399 |
| revenue_after_tax | numeric | 0.0% | 399 |
| currency | categorical | 0.0% | 1 |
| promo_flag | numeric | 0.0% | 2 |
| churned | numeric | 0.0% | 2 |
| churn_reason | categorical | 93.2% | 1 |

Correlation is not causation. Outliers are flagged for inspection, never auto-deleted. Leakage columns are excluded from feature use.
