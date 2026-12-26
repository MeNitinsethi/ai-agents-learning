# Project 4 — Code Review Bot

A deterministic AST code reviewer: synthetic Python snippets with known
ground truth in, severity-ranked bug/security/style findings with fix
proposals out — and fixes applied **only behind an approval gate**.
Original code, Python standard library only, no language model, no API
keys. Every finding comes from a named rule, so precision/recall and
false positives are reproducible instead of vibes.

## What it does

- `review_source(source)` — 20+ AST rules:
  - **Security (critical/high):** `eval`/`exec`, `os.system`-style shell
    calls, `subprocess(shell=True)`, `pickle`/`yaml.load` unsafe
    deserialisation, SQL built by f-string/concatenation/format,
    hardcoded secrets, weak hash (`md5`/`sha1`), predictable `random`
    for tokens, dynamic `__import__`.
  - **Bug (high/medium):** mutable default arguments, bare `except`,
    swallowed exceptions, `is` with a literal, `open()` without
    `with`, `assert` used for validation, syntax errors.
  - **Style (medium/low):** `== None`, unused/wildcard imports,
    `print` left in code, TODO/FIXME, long lines/functions, high
    branch complexity, builtin shadowing.
- `review_diff(diff, new_source)` — same review, findings only on
  lines the diff added (what a PR bot should comment on).
- `propose_fixes(source)` — read-only proposals. Only safe style fixes
  (`== None` → `is None`, `is 42` → `== 42`) are proposed as code;
  security/bug findings carry a human fix instruction, never an
  auto-rewrite.
- `apply_fixes(source, approved=False)` — raises `ApprovalRequired`
  unless a human explicitly approves; after applying it re-reviews so
  the before/after finding count is measured, not assumed. It writes
  nothing to disk; the caller owns any file write.

## Measured results (synthetic corpus, ceiling labelled)

30 snippets, 24 planted issues, 7 clean snippets:

- Precision **1.0000**, recall **1.0000**, F1 **1.0000** (TP 24, FP 0,
  FN 0). This is a **ceiling**: the corpus was written alongside the
  rules. It proves the rules fire where intended and stay silent on
  the clean patterns (parameterised SQL, env-loaded secret,
  `shell=False` list, `with open`, `ast.literal_eval`, `is None`,
  specific `except`) — not that real-world review is solved.
- Hard probes **precision 0.0 / recall 0.0** (TP 0, FP 2, FN 3) — kept
  in the metrics on purpose:
  - **Missed (FN):** `runner = eval` aliasing, `getattr(os, "system")`
    dynamic dispatch, SQL string built in a variable then executed
    (no taint tracking).
  - **False positives (FP):** `hashlib.md5` used as a file checksum
    and `random.randint` rolling dice — context-blind rules cannot
    tell a checksum from a password hash or a dice roll from a token.
  - Correctly clean: the word `eval(x)` inside a help string (AST sees
    a string, not a call — the advantage over regex review).
- Approval gate: unapproved apply blocked; demo findings **6 → 5**
  after the approved style fix, with the 5 remaining security/bug
  findings left for a human.
- Tests: **20/20** (`python3 -m unittest discover -s code -v`).

## Honest limits

Static rules see syntax, not intent or data flow. A production bot
needs taint tracking, type information, repo context, and suppression
comments — and an LLM reviewer needs exactly this evaluation harness
(planted ground truth + hard probes + false-positive budget) before
its comments can be trusted. The false-positive cost is the product:
a bot that cries wolf on checksums and dice rolls gets muted, and
then it misses the real `eval`.

## Run

```bash
cd project-04-code-review-bot
python3 code/code_review_bot.py
python3 -m unittest discover -s code -v
```

Writes `outputs/metrics.json` and `outputs/examples.json`.

## Interview angle

- *How do you measure a code reviewer?* Planted ground truth,
  precision/recall per category, clean-snippet silence, and hard
  probes for the failure modes you already suspect.
- *Why not regex?* AST distinguishes a call from a string/comment
  mentioning it — shown by the `eval`-in-help-text probe.
- *What would you add first?* Taint tracking for the SQL-via-variable
  miss, then context for weak-hash/random to cut false positives.
- *Why the approval gate?* Auto-fixing security findings is how a bot
  breaks production; propose, approve, re-review, then write.
