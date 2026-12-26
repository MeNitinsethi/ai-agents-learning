# Learning Notes — Project 6 Self-Correcting Code Assistant

- **The loop is the product, the generator is a plug.** Sandbox,
  classifier, budget, refusal and approval gate are identical
  whether candidates come from templates or an LLM. Build and
  measure those first; they are where production failures live.
- **Failure classification beats raw tracebacks.** "ZeroDivisionError
  on args=[[]]" and "right-items-wrong-order" are actionable;
  a 40-line traceback is not. Classify into a small taxonomy and
  log the class per attempt.
- **Timeouts are a failure class, not a crash.** The infinite-loop
  candidate was killed, classified and repaired in the same loop.
  Any code-running agent without a hard timeout will eventually
  hang forever on its own output.
- **Refuse bad specs before spending iterations.** Contradictory
  examples and unknown intents cost 0 iterations. Looping on a
  wrong spec produces code that passes wrong tests — worse than
  no code.
- **Visible tests overfit.** The double-space probe passed the
  loop and failed hidden input. Report hidden-test results
  separately; more iterations never fix missing examples.
- **Approval by content hash, single-use.** Project 5 approved a
  filename; here approving version A does not approve version B.
  Small change, real security difference.
- **Two bugs the build caught:** `.format()` on templates
  containing literal `{}` dict literals (crash), and `bool` being
  an `int` subclass misclassifying `False` as "returned-zero".
  Both fixed and covered — the loop's own tooling needs tests too.
- **Not built (honest):** failure-guided repair selection (policy
  is next-rung), property-based test generation, container-grade
  sandboxing, multi-file generation. Named next steps, and the
  bridge to Project 7 (Coding Agent) where patches meet a repo.
