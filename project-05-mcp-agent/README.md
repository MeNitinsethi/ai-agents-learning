# Project 5 — MCP Agent

An MCP-style JSON-RPC 2.0 tool **server + client**, written from the
protocol ideas in original Python (standard library only, no SDK, no
LLM, no API keys). The client agent discovers tools with `tools/list`,
plans calls deterministically, and every step is in an auditable
trace. This teaches the *shape* of MCP — it is not a certified MCP
server (no HTTP/SSE transport, prompts, sampling, or roots).

## What it does

- **Server** (`MCPServer.handle`, plus `--stdio` newline-JSON mode):
  `initialize`, `ping`, `tools/list`, `tools/call`,
  `resources/list`, `resources/read`, notifications (no response).
- **Tools:** `list_files`, `read_file`, `search_text`, `word_count`
  (read-only, sandboxed to one root) and `write_note`
  (**approval-gated**: a human approves the exact filename first,
  approval is single-use, and the write is still sandboxed).
- **Sandbox:** real-path resolution + containment check blocks `..`
  traversal, absolute-path escape, null bytes, and symlink escapes.
- **Client** (`MCPClient`): handshake → discover → plan
  (`search X`, `read F`, `count words in F`, `list files`); unknown
  tasks are refused, not guessed.

## Measured results (conformance suite, ceiling labelled)

30 protocol/safety cases, **30/30 passed**:

- Happy path 10/10: initialize, notification state, tools/list with
  schemas, ping, all read tools, resources list/read.
- Error handling: malformed JSON → `-32700`, missing `jsonrpc` and
  batch requests → `-32600`, unknown method → `-32601`, non-object
  params → `-32602`, oversized request blocked; unknown tool /
  missing arg / wrong type → `isError` content, never a crash.
- Safety probes blocked: `../` traversal, `/etc/passwd`, null byte,
  symlink escape, resource traversal, unapproved write,
  second write after single-use approval, approved-but-traversing
  write.
- Tests: **13/13** (`python3 -m unittest discover -s code -v`).

This is a **ceiling**: cases were written alongside the server. They
prove the stated behaviours, not full MCP spec compliance.

## Honest failures / limits (kept in metrics)

- Batch JSON-RPC is refused, not handled.
- No transport authentication: anyone who can reach stdio can call
  read tools. Production MCP needs auth + per-tool scopes.
- Approval is by filename, not content hash — approve `new.txt` and
  any content for that name passes once.
- `search_text` loads whole files; no pagination anywhere.
- A real bug was caught by the tests, not the demo: `params: []`
  was silently treated as `{}` (`or {}` falsy trap) until a test
  asserted `-32602`. Fixed and covered.

## Run

```bash
cd project-05-mcp-agent
python3 code/mcp_agent.py
python3 -m unittest discover -s code -v
# stdio server mode:
python3 code/mcp_agent.py --stdio /path/to/sandbox
```

Writes `outputs/metrics.json` and `outputs/examples.json`.

## Interview angle

- *What is MCP, really?* A JSON-RPC contract: handshake, capability
  discovery (`tools/list` with schemas), calls, resources — so any
  client can use any server's tools without bespoke glue.
- *Where's the security boundary?* Not the protocol — the server:
  sandbox containment, read-only default, approval-gated writes.
  A tool server that trusts client paths is a file-disclosure bug.
- *Tool error vs protocol error?* Unknown tool/bad args are
  `isError` content the model can react to; malformed JSON-RPC is a
  protocol error. Mixing them up breaks clients.
- *What next?* Multi-agent MCP: two clients sharing one server,
  which forces identity, scopes, and state — the roadmap's step 5b.
