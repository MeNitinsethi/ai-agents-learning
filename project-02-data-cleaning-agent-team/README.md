# Project 2 — Data Cleaning Agent Team

Five deterministic agents clean a messy customer dataset — and refuse to
guess where guessing would corrupt data. Python standard library only,
zero APIs, **no language model**: the multi-agent split (roles, handoffs,
approval gate) is the lesson, and it works the same when an LLM later
fills a role.

## The team

| Agent | Job | Writes? |
|---|---|---|
| Profiler | Column stats, null rates, inferred types | No |
| Detector | Issue list: missing, duplicates, bad email/date/amount formats, unknown city, suspicious domain, future dates, negatives, outliers | No |
| Repair Planner | One proposal per issue: `fix` with confidence, or `escalate` with the exact human question | No |
| Cleaner | Applies **only approved** fixes; raises `ApprovalRequired` otherwise | Only with approval |
| Validator/Reporter | Re-profiles, quality score before/after, issue kinds remaining | No |

The approval gate is enforced in code, not in a prompt: `Cleaner.apply`
without approval raises and changes nothing, and `write_cleaned` refuses
to write a file unapproved. Partial approval (selected proposal ids) is
supported.

## What it fixes vs escalates

Auto-fixable (high confidence, reversible): whitespace/case in known
cities and segments, `Rs 1,234` → `1234`, `name at gmail.com` →
`name@gmail.com`, unambiguous DD/MM/YYYY dates (day > 12), exact
duplicate rows.

Escalated to a human, never guessed: missing values (cannot be
invented), unknown city (typo or new city?), unknown email domain
(typo or real company?), negative amount (refund or sign error?),
future signup date, ambiguous date `03/04/2025` (DD/MM or MM/DD?),
extreme outlier (error or genuine large order?).

## Evaluation design

A synthetic clean dataset (120 customers) is corrupted with **61 known
injected errors** — ground truth — including two deliberately subtle
ones. Detection precision/recall, repair accuracy (cells restored to
the exact original), false repairs (clean cells changed), quality
score, and 6 hard probes that must escalate are measured against that
ground truth. Full numbers in `outputs/metrics.json`.

## Measured results

- Detection **precision 1.0000, recall 0.9672** (59/61). The 2 missed:
  a digit-transposed amount (`9050`, plausible value) and a wrong-but-
  valid city (Pune instead of the true city). No rule detector catches
  those without a second source of truth — stated, not hidden.
- Repair accuracy **30/30** cell fixes restored exactly; **0 false
  repairs**. A ceiling: fixable error kinds were chosen to be fixable.
- Quality score **86.53 → 92.50**; issues 59 → 26. The remaining 26 are
  exactly the escalated ones — the score honestly does not reach 100
  because a human still owes decisions.
- Hard probes **6/6 escalated, 0 auto-fixed**.
- Tests **13/13**, including approval-gate blocks on apply and write.

## What failed / honest limits

- First run exposed an injection bug: upper-casing segment `SMB`
  changed nothing, so 4 "errors" were no-ops and recall read 0.9016.
  Fixed the injector (lower-case) and the detector's canonical-case
  map (`Smb` ≠ `SMB`); recall 0.9672 after. Evaluation code needs the
  same suspicion as product code.
- Known-value lists (cities, segments, email domains) are hard-coded
  for the synthetic set. A real deployment learns them from the data
  or a reference table — and a genuinely new city would be escalated,
  which is the safe failure but still a human cost.
- No fuzzy matching: `Mumbi` is escalated, not auto-corrected to
  Mumbai, because edit-distance auto-fix on names/cities is how
  distinct real values get merged.
- One table, flat rules, no cross-field checks (e.g. segment vs amount
  plausibility), no record linkage beyond exact duplicate ids.
- Synthetic data: numbers prove the mechanism and evaluation method,
  not performance on a real CRM export.

## Run

```bash
python3 code/data_cleaning_team.py
python3 -m unittest discover -s code -v
```

Writes `outputs/metrics.json`, `outputs/examples.json`, and
`outputs/cleaned_sample.csv` (the approved-fix result).

## Interview angle

- *Why multi-agent for cleaning?* Separation of concerns with audit:
  detection, proposal, and application are different trust levels.
  The planner can be wrong safely because the cleaner needs approval.
- *How do you stop an agent corrupting data?* Approval gate in code,
  fix-vs-escalate split by reversibility/confidence, false-repair
  metric measured against ground truth — not vibes.
- *How do you measure cleaning quality?* Inject known errors into
  clean data; precision/recall of detection, exact-restore rate of
  repairs, and a before/after quality score that stays below 100
  while human decisions are pending.
- *Ambiguous date 03/04?* Escalate. Silent locale assumptions are a
  classic production data-corruption source.
