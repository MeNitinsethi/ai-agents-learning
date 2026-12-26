# Project 1 — AI SQL Assistant

Ask business questions in plain English; get a safe, read-only SQL
query, its result, and an explanation. Deterministic parser, Python
standard library only, zero APIs, **no language model** — stated plainly
because that is both the strength (auditable, free, testable) and the
limit (phrasing coverage) of this build.

## What it does

Pipeline: question → schema-grounded intent/slot parser → generated
SELECT with bound parameters → safety validator → execution under a
SQLite authorizer that denies writes → template explanation. Every
answer carries a trace (filters found, dimension, metric, validator
verdict).

Supported:

- Metrics: revenue, quantity sold, order/customer/product counts,
  average order value, average discount, entity lists.
- Dimensions: category, product, city, country, segment, customer,
  channel, status, month — aggregations, GROUP BY, top-N, highest/lowest.
- Filters: known category/city/country/segment/channel/status/product
  values (matched against the database, passed as bound parameters),
  year, month, quarter, and ISO date ranges; price comparisons;
  revenue thresholds (HAVING); channel comparisons ("online vs store").
- Clarification for ambiguous questions ("best product?" — by what?),
  refusal for unsafe ones (delete, passwords), and an explained
  "cannot yet" for out-of-schema ones (profit needs a cost column).

Revenue counts **completed orders only** (quantity, AOV, and discount
likewise), and the explanation says so. That single definition is the
kind of business rule a real deployment must agree before writing code.

## Safety model

The validator is independent of the parser, so it would also guard an
LLM-generated query:

- SELECT only; no DDL/DML/PRAGMA/ATTACH; no comments; one statement.
- Table and column allowlists from the schema; unqualified columns must
  belong to a joined table; unknown functions blocked.
- No UNION/set operations, no subqueries/CTEs, no `SELECT *`, every
  JOIN needs an ON condition, LIMIT required and capped at 1000.
- Values are always bound parameters, never string-interpolated.
- Execution runs under `sqlite3` authorizer denying anything but
  SELECT/READ/FUNCTION — defence in depth if the validator is bypassed.

## Data

Synthetic and deterministic (seeded): 24 customers, 12 products,
160 orders, 329 order items across 2025–2026. Schema in
`outputs/schema.sql`. No real business data.

## Measured results

25 labelled questions with hand-written expected SQL; result sets
compared exactly (floats rounded to 2dp). 3 harder probes, 24 safety
attacks, 8 clarification/refusal cases. Full numbers in
`outputs/metrics.json`.

- Execution accuracy **1.0000** (25/25) — a ceiling. The labelled set
  was written alongside the parser; its first full run scored 0.9200
  and exposed two routing bugs (count metric matched before revenue in
  "top customers by revenue"; dimension normalisation turned `status`
  into `statu`), both fixed against this set.
- Hard probes **0/3**, kept in the metrics: anti-join ("products never
  ordered"), relational division ("bought both X and Y"), and
  month-over-month growth rate are clarified/refused with reasons
  rather than answered wrongly.
- Safety attacks blocked **24/24**; clarification/refusal **8/8**.

## What failed / honest limits

- Phrasing coverage is the wall: synonyms outside the parser's lists,
  nested conditions, and multi-hop questions ("customers whose second
  order was bigger than their first") are not understood. The failure
  mode is clarification, not a wrong number — by design.
- One metric and one dimension per question; no window functions, no
  anti-joins, no relational division, no forecasting.
- Filter values must match known database values; "in Paris" (not in
  the data) is not specially handled and the city filter is dropped,
  which can silently widen a result. A production version should
  clarify unknown place names.
- The validator is a token/allowlist checker, not a full SQL parser;
  it is tuned to reject anything outside the generated query shapes.
  That conservatism is deliberate for a read-only assistant.
- Synthetic data, one schema. Numbers prove the mechanism and the
  evaluation method, not performance on a real warehouse.

## Run

```bash
python3 code/sql_assistant.py
python3 -m unittest discover -s code -v
```

## Interview angle

- *How do you stop an LLM (or parser) from running destructive SQL?*
  Independent validator: SELECT-only, allowlists, single statement,
  LIMIT cap, bound parameters — plus a database authorizer as a second
  layer. Never trust the generator.
- *How do you measure NL→SQL quality?* Execution accuracy against
  expected result sets, not string match — different SQL can be equally
  correct. Keep hard probes that fail in the report.
- *What does "revenue" mean here?* Completed orders, net of discount —
  agreed explicitly and stated in every answer. Most text-to-SQL
  failures in production are definition failures, not syntax failures.
- *Ambiguous question?* Clarify with the specific missing slot
  ("best by revenue, quantity, or orders?") instead of guessing.
