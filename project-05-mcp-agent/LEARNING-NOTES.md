# Learning Notes — Project 5 MCP Agent

- **Discovery is the product.** `tools/list` returning names,
  descriptions and JSON Schemas is what lets a client (or LLM) use a
  server it has never seen. Without schemas, tool use is guesswork.
- **Errors have two layers.** Protocol errors (parse/invalid/unknown
  method) vs tool errors (`isError` content). The model can recover
  from a tool error ("file not found, try list_files"); it cannot
  recover from broken JSON-RPC.
- **The sandbox check must resolve symlinks.** String checks for
  `..` miss symlink escapes; `Path.resolve()` + containment catches
  traversal, absolute paths and links in one rule.
- **Approval gates need scope + expiry.** Single-use, exact-filename
  approval stopped the second write. Filename-only approval is
  still weak (any content passes) — content-hash approval is the
  production version.
- **The falsy trap:** `req.get("params") or {}` turned `params: []`
  into valid empty params. The demo passed; a test asserting the
  error code caught it. Conformance suites need negative cases.
- **Notifications get no response** — replying to one breaks strict
  clients. Small rule, easy to get wrong.
- **Not built (honest):** HTTP/SSE transport, auth, prompts,
  sampling, roots, pagination, batch requests, multi-agent sharing.
  Each is a named next step, not a hidden gap.
