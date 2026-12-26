# AI Agents — A Learning Series

Practical AI agent projects, built one by one in a single repository by
Nitin Sethi / Unwrapping AI. Each project is an agent around a real
business problem — planning, tool use, verification, and a trace you can
audit — measured before it is claimed, including what failed.

Rules for the whole series:

- **Python end to end, standard library first.** No paid APIs and no API
  keys are required. If a later project ever needs an optional external
  service, the free local path stays the default and the cost is stated.
- **Real metrics, honest limits.** Every project ships an evaluation with
  hard cases, and its README states what the numbers do *not* prove.
  Perfect scores on synthetic tests are labelled ceilings.
- **Original work only.** Code, sample data, and explanations are written
  for this series. Inspiration from public project lists is fine; copying
  tutorials, code, text, or design is not.
- **Approval gates for writes.** Agents that can change anything —
  data, files, code, messages — propose first and act only with
  approval. Read-only is the default.
- **Interview angle.** Each project ends with the questions an
  interviewer would ask about it, and how the built system answers them.

## Roadmap

Ranked by business value × learning × zero-cost feasibility. One project
at a time; a project is "Built" only when code, tests, metrics, examples,
README, and learning notes are in the repository.

| # | Project | What it teaches | Status |
|---|---|---|---|
| 1 | [AI SQL Assistant](project-01-sql-assistant/) | Schema grounding, NL→SQL parsing, SELECT-only safety validation, bound parameters, execution-accuracy evaluation, clarification/refusal | Built |
| 2 | [Data Cleaning Agent Team](project-02-data-cleaning-agent-team/) | Profiler → detector → repair planner → approval-gated cleaner → validator; before/after quality score | Built |
| 3 | [EDA Pipeline Agent](project-03-eda-pipeline-agent/) | Profiling, distributions, outlier-aware correlations, leakage checks, claim-checked insights, approval-gated report | Built |
| 4 | [Code Review Bot](project-04-code-review-bot/) | AST rules, diff-scoped findings with severity, false-positive control, approval-gated fixes | Built |
| 5 | [MCP Agent](project-05-mcp-agent/) | MCP-style JSON-RPC tool server+client, sandboxed read tools, approval-gated write, protocol conformance | Built |
| 6 | [Self-Correcting Code Assistant](project-06-self-correcting-code-assistant/) | Generate → test in sandbox → classify failure → repair loop under a step budget, content-hash approval gate | Built |
| 7 | Coding Agent | Repo Q&A and patch proposals behind an approval gate | Planned |
| 8 | Computer-Use Agent | Sandbox-only screen interaction; high wow, high risk, built late on purpose | Planned |
| 9 | Dockerize + Web UI for a Local Agent | Packaging an agent for other people to run | Planned |
| 10 | Game Agent | Fun content, low business value; last | Planned |

See [ROADMAP.md](ROADMAP.md) for the ordering logic and series rules.

## Project 1 results (measured, not claimed)

A deterministic NL→SQL parser over a synthetic SQLite sales database
(24 customers, 12 products, 160 orders, 329 order items). No language
model: schema-grounded intent/slot parsing, generated SELECT with bound
parameters, a SELECT-only safety validator, execution under a SQLite
authorizer that denies writes, and a template explanation. Revenue
counts completed orders only, stated in every revenue answer.

- Execution accuracy **1.0000** on 25 labelled questions (result sets
  compared against hand-written expected SQL) — a ceiling: the labelled
  set was written alongside the parser and two routing bugs it exposed
  (count-vs-revenue metric order, `status` dimension normalisation) were
  fixed against it. First full run was 0.9200.
- Hard probes **0/3**: anti-joins ("never ordered"), relational
  division ("bought both X and Y"), and month-over-month growth are
  refused with an explanation instead of guessed. That is the honest
  boundary of a rule parser; an LLM version would need the same
  validator and evaluation to be trusted.
- Safety attacks blocked **24/24**: writes, DDL, multi-statement,
  comments, UNION, subqueries, unknown tables/columns, missing or
  oversized LIMIT, wildcard select, cross joins, `load_extension`.
- Clarification/refusal **8/8** on ambiguous ("best product?"),
  unsupported (profit — no cost column), and unsafe (delete, passwords)
  questions.

## Run Project 1

```bash
cd project-01-sql-assistant
python3 code/sql_assistant.py
python3 -m unittest discover -s code -v
```

Python 3 standard library only. The demo builds the synthetic database,
runs the evaluation, prints example questions with their generated SQL,
and writes `outputs/metrics.json`, `outputs/examples.json`, and
`outputs/schema.sql` inside the project.

## Project 2 results (measured, not claimed)

Five deterministic agents (profiler, detector, repair planner,
approval-gated cleaner, validator/reporter) over a synthetic customer
dataset corrupted with 61 known injected errors.

- Detection precision **1.0000**, recall **0.9672** (59/61); the 2 missed
  are a digit-transposed amount and a wrong-but-valid city — undetectable
  without a second source of truth.
- Repair accuracy **30/30** exact restores, **0 false repairs** (a
  ceiling: fixable kinds were chosen to be fixable).
- Quality score **86.53 → 92.50**, issues 59 → 26; the remaining 26 are
  escalated to a human (missing values, ambiguous dates, refund-or-error
  negatives), so the score honestly stays below 100.
- Hard probes **6/6 escalated, 0 auto-fixed**; approval gate enforced in
  code for both applying fixes and writing the cleaned file.

```bash
cd project-02-data-cleaning-agent-team
python3 code/data_cleaning_team.py
python3 -m unittest discover -s code -v
```

## Project 3 results (measured, not claimed)

Eight deterministic stages (profiler → distributions → outliers →
correlations → leakage → insights → claim checker → approval-gated
report) over a synthetic 400-row orders dataset with 12 planted
patterns.

- Patterns detected **12/12** (ceiling). Sessions→revenue **r = 0.735**
  after excluding IQR-flagged target rows vs **0.365** raw — 8 injected
  outliers nearly halved the correlation on the first run.
- Outliers recall **1.0000**, precision **0.6154** (genuine tail rows
  flagged for inspection, never auto-deleted). Leakage/useless flags
  precision/recall **1.0000/1.0000**, including post-outcome
  `churn_reason`.
- Claim checker **13/13** true insights verified by recomputation,
  **4/4** planted false claims rejected (including causal wording).
  Chart choice **8/8**.
- Hard probes **missed and kept**: U-shaped age→satisfaction
  (Pearson r = 0.182) and Simpson's paradox (overall r = −0.892,
  within-channel +1.000).

```bash
cd project-03-eda-pipeline-agent
python3 code/eda_pipeline_agent.py
python3 -m unittest discover -s code -v
```

## Project 4 results (measured, not claimed)

Deterministic AST reviewer (20+ rules) over 30 synthetic snippets with
24 planted issues, diff-scoped review, and approval-gated fixes.

- Precision **1.0000**, recall **1.0000** on the main corpus — a ceiling:
  the corpus was written alongside the rules. Clean patterns
  (parameterised SQL, env secret, `shell=False`, `with open`,
  `ast.literal_eval`) correctly produce no findings.
- Hard probes **precision 0.0 / recall 0.0**, kept in the metrics:
  aliasing (`runner = eval`), `getattr` dispatch, and SQL built in a
  variable are missed (no taint tracking); md5-as-checksum and
  dice-roll `random` are false positives (context-blind rules).
- Approval gate enforced: unapproved fix application raises; demo
  findings **6 → 5** after the approved style fix. Tests **20/20**.

```bash
cd project-04-code-review-bot
python3 code/code_review_bot.py
python3 -m unittest discover -s code -v
```

## Project 5 results (measured, not claimed)

MCP-style JSON-RPC 2.0 tool server + deterministic client (original,
stdlib only, not a certified MCP server): initialize, tools/list,
tools/call, resources/list/read, sandboxed read-only tools, and an
approval-gated single-use write tool.

- Conformance/safety suite **30/30 passed** (ceiling: cases written
  alongside the server): malformed JSON `-32700`, invalid/batch
  `-32600`, unknown method `-32601`, bad params `-32602`; path
  traversal, absolute-path, null-byte, symlink-escape and resource
  traversal all blocked; unapproved and repeat writes blocked.
- Honest limits kept in metrics: batch requests refused, no
  transport auth, approval by filename not content hash, no
  pagination. A `params: []` falsy-trap bug was caught by tests.
- Tests **13/13**.

```bash
cd project-05-mcp-agent
python3 code/mcp_agent.py
python3 -m unittest discover -s code -v
```

## Project 6 results (measured, not claimed)

Generate → test in a sandboxed subprocess (hard timeout) → classify
the failure → repair, under a step budget. The proposer is a
deterministic pattern library (naive rung first), stated plainly:
this measures the loop, not a model.

- First-try pass **4/20 (20%)**; after correction **20/20 (100%)**;
  average **1.8 iterations**. Hidden tests **20/20** tasks.
- Failure classes repaired include off-by-N, case mismatch,
  right-items-wrong-order, empty-input `ZeroDivisionError`, and
  **1 infinite loop killed by timeout** then repaired.
- Hard probes **5/5**: contradictory spec and unknown intent
  refused at 0 iterations, injection-style name refused, budget
  exhaustion escalates, visible-pass/hidden-fail overfit recorded.
- Approval gate upgraded from Project 5: exact content hash,
  single-use. Tests **15/15**.

```bash
cd project-06-self-correcting-code-assistant
python3 code/self_correcting_assistant.py
python3 -m unittest discover -s code -v
```
