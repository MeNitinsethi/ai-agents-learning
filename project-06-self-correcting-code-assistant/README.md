# Project 6 — Self-Correcting Code Assistant

Generate → test → read the failure → repair → repeat, under a step
budget. Original Python, standard library only, no LLM, no API keys.

The proposer is a deterministic pattern library: each recognised
intent has an ordered ladder of implementations, naive first, carrying
the classic first-draft bugs (missing empty guard, off-by-one, case
sensitivity, order loss, one infinite loop). That is stated plainly
because it matters: **this project measures the loop, not a model.**
Swap the proposer for an LLM and everything around it — sandbox,
failure classifier, budget, contradiction check, approval gate —
stays exactly as built.

## What it does

- **Spec first:** function name (validated, injection-style names
  refused), intent, visible example tests. Contradictory examples
  (same input, two expected outputs) are refused before any code
  runs — a wrong spec cannot be "fixed" by looping.
- **Sandboxed execution:** every candidate runs in a subprocess with
  a temp working directory, minimal environment, and a hard 2s
  timeout. An infinite-loop candidate is killed, classified, and
  repaired like any other failure.
- **Failure classification:** timeout, load error, exception type
  with the failing args, wrong value with shape (off-by-N, case
  mismatch, reversed output, right-items-wrong-order). The trace
  records the class for every attempt.
- **Budget + escalation:** max 4 iterations; exhaustion escalates
  to a human with the trace instead of looping forever. Unknown
  intents are refused, not guessed.
- **Approval-gated write:** `write_solution` requires approval of
  the exact content hash (SHA-256), single-use. Approving one
  version does not approve a modified one — the fix for Project 5's
  filename-only approval weakness.

## Measured results (20-task set, ceiling labelled)

- First-try pass **4/20 (20%)**; after correction **20/20 (100%)**;
  average **1.8 iterations** per task.
- Hidden tests (never shown to the loop): **20/20** tasks fully pass.
- Failure classes seen and repaired: off-by-N, case mismatch,
  right-items-wrong-order, `ZeroDivisionError` on empty input,
  `TypeError` on nested input, and **1 timeout** (infinite loop
  killed at 2s, then repaired).
- Hard probes **5/5**: contradictory spec refused with 0 iterations,
  unknown intent refused, injection-style name refused, budget=1
  escalates, and an overfit probe (visible examples pass, hidden
  double-space input fails) recorded as a failure, not hidden.
- Tests: **15/15** (`python3 -m unittest discover -s code -v`).

This is a **ceiling**: tasks and ladders were written together. The
numbers prove the loop mechanics — sandboxing, classification,
budgeting, refusal — not open-ended code generation ability.

## Honest failures / limits (kept in metrics)

- The repair policy is "next ladder rung"; the failure classifier
  informs the trace and escalation, but does not yet *choose* the
  repair. An LLM proposer would consume the class + failing case.
- The subprocess sandbox is **not a security boundary** against
  hostile code: no network namespace, no seccomp, same user. It
  protects against accidents and hangs, not attacks. Production
  needs containers/microVMs with no network and read-only FS.
- Visible-example overfitting is real: the overfit probe passes the
  loop and fails hidden input. More/better examples (or property
  tests) are the mitigation, not more iterations.
- A real bug was caught while building: candidate bodies contain
  literal `{}` (dict literals), so `template.format(...)` crashed;
  fixed by plain replacement. A second: `bool` is an `int` subclass,
  so `False` was classified "returned-zero" until checked first.

## Run

```bash
cd project-06-self-correcting-code-assistant
python3 code/self_correcting_assistant.py
python3 -m unittest discover -s code -v
```

Writes `outputs/metrics.json` and `outputs/examples.json`
(per-task attempt traces).

## Interview angle

- *Why does self-correction work at all?* Verification is cheaper
  than generation: tests turn "is this right?" into a signal the
  loop can act on. No tests, no loop — just confident guessing.
- *What stops infinite repair loops?* A step budget plus
  escalation with the full trace. Budget is a product decision
  (cost vs pass rate), measured here as iterations per task.
- *First-try vs after-correction pass rate?* Report both. The gap
  is the loop's value; first-try alone hides it, final alone
  oversells the generator.
- *Where's the safety boundary?* Two places: execution (sandbox +
  timeout) and persistence (content-hash approval before write).
  Generated code is untrusted until both pass.
- *What if the spec is wrong?* Contradiction detection refuses
  before burning iterations; hidden tests measure overfitting to
  the visible examples.
