# Learning notes — AI SQL Assistant

## The core idea

Text-to-SQL is three problems wearing one coat: understanding the
question, generating SQL, and *trusting* the SQL. This project builds
all three separately — parser, generator, validator — so each can be
measured and replaced independently. An LLM could later replace the
parser/generator; the validator, authorizer, and evaluation would stay.

## Schema grounding

The parser never invents tables, columns, or values. Filter values are
matched against distinct values actually in the database (categories,
cities, channels…) and passed as bound parameters. Dimensions map to
fixed SQL expressions. If a concept is not in the schema (profit,
inventory, employees), the answer is an explained refusal, not a
hallucinated column.

## Bugs the evaluation caught

1. **Metric order matters.** "Top 5 customers by revenue" matched the
   count pattern ("customers by") before revenue, producing a count of
   customers grouped by customer. Fix: revenue/quantity patterns are
   checked before count patterns. Lesson: in rule systems, pattern
   precedence *is* the semantics; test the collisions.
2. **Naive singularisation.** Dimension normalisation stripped a
   trailing "s", turning `status` into `statu` and crashing the lookup.
   Fix: explicit word→dimension map. Lesson: never derive identifiers
   by string surgery when a table lookup is possible.
3. **Wildcard check vs multiplication.** The first `SELECT *` guard
   rejected every revenue query because revenue multiplies. Fix: match
   wildcard positions (`SELECT *`, `, *`, `alias.*`), not the character.
   Lesson: security checks need the same test coverage as features —
   a guard that blocks legitimate work gets disabled in production.

First full labelled run: 0.9200. After fixes: 1.0000 — reported as a
ceiling because the fixes were made against that set.

## Safety in layers

- Parser refuses unsafe intent before any SQL exists.
- Validator rejects anything outside generated query shapes:
  SELECT-only, allowlists, no comments/multi-statement/UNION/subquery,
  JOIN needs ON, LIMIT required and capped.
- Bound parameters everywhere; user text never enters the SQL string.
- SQLite authorizer denies non-SELECT actions at execution time, so a
  validator bypass still cannot write.

24/24 attacks blocked in evaluation, including `load_extension`,
`sqlite_master`, cross joins, and comment smuggling.

## Evaluation design

Execution accuracy: run the assistant and the hand-written expected
SQL, compare result sets. String-matching SQL would punish correct
variants and reward identical-but-wrong queries. Hard probes (anti-join,
relational division, growth rate) are scored separately and kept at
0/3 in the metrics — deleting failing cases is how demos lie.

## What I would do next

- Unknown-value clarification ("Paris is not in the data — did you mean
  one of these cities?") to close the silent-widening hole.
- A second dimension ("revenue by category and channel").
- Swap the parser for an LLM behind the same validator/evaluation and
  compare execution accuracy and refusal behaviour honestly.
