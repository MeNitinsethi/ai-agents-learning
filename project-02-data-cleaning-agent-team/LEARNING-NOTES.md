# Learning notes — Project 2, Data Cleaning Agent Team

- **Roles are trust levels.** Profiler/detector/planner are read-only;
  only the cleaner writes, and only approved proposals. That split is
  what makes an agent team safer than one big agent with write access.
- **Fix vs escalate is the core design decision.** Reversible,
  high-confidence normalisation (case, whitespace, currency symbols)
  is automated. Anything requiring knowledge the data does not contain
  (missing values, refund-or-error, new-city-or-typo) goes to a human
  with the exact question attached.
- **Ground truth by injection.** Corrupting clean data with known
  errors turns "cleaning quality" into precision/recall, exact-restore
  rate, and false-repair count. The two undetectable errors (digit
  transposition, wrong-but-valid city) mark the ceiling of rule-based
  detection without a second source of truth.
- **The evaluator can be buggy too.** Upper-casing `SMB` injected
  no-op errors and understated recall. Check the test harness before
  trusting the score — in both directions.
- **A quality score that cannot reach 100 is honest.** 92.50 after
  approved fixes, with 26 escalations outstanding, tells the business
  exactly how much human decision remains.
- **Canonical forms beat title-case.** `SMB`.title() is `Smb`; real
  reference data needs explicit canonical maps.
- Next project (EDA Pipeline) reuses the profiler and the
  claim-checking habit: every insight must trace to a computed fact.
