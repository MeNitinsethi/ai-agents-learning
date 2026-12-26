# Learning Notes — Project 4 Code Review Bot

## What I built

An AST rule engine (20+ rules) over synthetic snippets with planted
ground truth, severity ranking, diff-scoped review, fix proposals,
and an approval gate before any fix is applied. Evaluation is
precision/recall per category plus a hard-probe set designed to fail.

## What actually mattered

1. **False positives are the product.** The two hard-probe FPs
   (md5 checksum, dice-roll random) are exactly how review bots get
   muted in real teams. Recall gets the demo; precision keeps the
   users. Any severity system that cannot express "probably fine,
   check context" will train people to ignore criticals too.
2. **AST beats regex where it counts.** `eval(x)` inside a help
   string is clean; a regex reviewer flags it. Structure-aware
   analysis is the whole point of parsing.
3. **The misses share one cause: no data flow.** Aliasing
   (`runner = eval`), dynamic dispatch (`getattr`), and
   taint-through-a-variable (SQL built then executed) are all
   "the dangerous value moved" problems. Name-based rules cannot
   follow movement; that needs taint/symbol tracking.
4. **Auto-fix scope must be tiny.** Only mechanical style fixes are
   proposed as code. A bot rewriting a hardcoded-secret line or an
   SQL query on its own is a production incident with good branding.
   Propose → approve → apply → re-review → human writes.
5. **Diff scoping is a feature, not a filter.** Commenting only on
   added lines is what makes a PR bot tolerable; whole-file findings
   on untouched legacy code get the bot disabled in week one.

## What failed / honest boundary

- Main corpus 1.0000/1.0000 is a ceiling (corpus written with the
  rules). Hard probes: precision 0.0, recall 0.0 — 3 misses, 2 false
  positives, 1 correctly clean. That spread is the real result.
- No type inference, no cross-file analysis, no suppression syntax,
  no understanding of framework idioms (e.g. `assert` in tests is
  flagged the same as `assert` for auth).
- Complexity/long-function thresholds are blunt counts, not
  maintainability science.

## If this were production

Taint tracking first (biggest FN class), context heuristics for
weak-hash/random (biggest FP class), per-repo suppression with
reasons, finding deduplication across pushes, and an LLM layer only
behind this same planted-ground-truth evaluation with a stated
false-positive budget per PR.

## Interview one-liner

"I built a reviewer I could measure: planted bugs, precision/recall,
hard probes that fail in public, and an approval gate so the bot
proposes fixes but never writes code alone."
