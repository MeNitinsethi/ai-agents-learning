# Roadmap — AI Agents

## Why this order

The order is ranked by business value × learning × zero-cost
feasibility, not by novelty. Each project reuses a skill from an
earlier one:

1. **AI SQL Assistant** — the money-adjacent one first: businesses pay
   for safe answers over their own data. Teaches schema grounding,
   query validation, and execution-accuracy evaluation — the
   verification habits every later agent needs.
2. **Data Cleaning Agent Team** — multi-agent roles (profiler, detector,
   repair planner, verifier) on a problem every business has, with a
   measurable before/after quality score.
3. **EDA Pipeline Agent** — analysis automation: dataset in, report
   out, with claim checking so insights are grounded in computed facts.
4. **Code Review Bot** — agent judgement over diffs, with severity and
   false-positive control; GitHub-native and demonstrable.
5. **MCP Agent + Multi-Agent MCP** — the current industry keyword:
   tool servers and clients first, then two agents sharing tools,
   which forces orchestration, state, and communication design.
6. **Self-Correcting Code Assistant** — the generate/test/repair loop
   under a step budget; failure reading is the skill.
7. **Coding Agent** — repo Q&A and patch proposals. Harder and
   safety-critical, so it comes after the loop and review skills exist.
8. **Computer-Use Agent** — high wow, high risk and cost. Sandbox only,
   built late on purpose.
9. **Dockerize + Web UI for a Local Agent** — packaging: making an
   agent other people can actually run. Bundled, not standalone.
10. **Game Agent** — fun content, low business value. Last.

Already covered elsewhere and deliberately not repeated: research
agent, agentic RAG, voice-command foundations, and a zero-code app
builder (Seven AI Projects series); eight RAG architectures (RAG
Architectures series).

## Rules every project follows

- One project at a time. A project is "Built" only when its code, tests,
  metrics, examples, README, and learning notes are in the repository.
- Python end to end, standard library first, zero paid APIs by default.
  Any optional external service must be labelled with its cost and must
  not be required to run the demo or the tests.
- Original code and original sample data. Inspiration is fine; copying
  tutorials, code, text, or design from other creators is not.
- Every project reports: what was built, the evaluation design, the
  measured results, **what failed**, the honest limits, and the
  interview angle.
- Write actions sit behind approval gates. Read-only is the default;
  an agent proposes a change and a human approves it.
- Perfect scores on synthetic data are labelled as ceilings of the
  test, never as production claims. Hard probes that fail are kept in
  the metrics, not deleted.

## Status

| # | Project | Status |
|---|---|---|
| 1 | AI SQL Assistant | Built |
| 2 | Data Cleaning Agent Team | Built |
| 3 | EDA Pipeline Agent | Built |
| 4 | Code Review Bot | Built |
| 5 | MCP Agent + Multi-Agent MCP | Built (MCP server+client; multi-agent sharing is the named next step) |
| 6 | Self-Correcting Code Assistant | Planned |
| 7 | Coding Agent | Planned |
| 8 | Computer-Use Agent | Planned |
| 9 | Dockerize + Web UI for a Local Agent | Planned |
| 10 | Game Agent | Planned |
