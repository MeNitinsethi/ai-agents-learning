"""Project 5 — MCP Agent (original, stdlib only).

An MCP-style JSON-RPC 2.0 tool server + client, written from the
protocol ideas (initialize, tools/list, tools/call, resources/list,
resources/read) without copying any SDK. This is a learning
implementation of the *shape* of MCP, not a certified MCP server:
transport here is in-process calls or newline-delimited JSON on
stdin/stdout, and there is no LLM — a deterministic client agent
plans tool calls from keywords so every step is auditable.

Safety model (the point of the project):
- Read-only tools are sandboxed to one root directory. Absolute
  paths, `..` traversal, null bytes and symlink escapes are blocked
  by resolving the real path and checking containment.
- The one write tool (`write_note`) sits behind an approval gate:
  the server refuses unless a human approved that exact filename
  via `approve_write()` first. Approval is single-use.
- Malformed JSON, invalid requests, unknown methods/tools and bad
  arguments return JSON-RPC errors; the server never crashes on
  client input and caps request size.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MAX_REQUEST_BYTES = 65536
PROTOCOL_VERSION = "2025-06-18"  # MCP-style version string we advertise
SERVER_INFO = {"name": "unwrapping-ai-mcp-learning-server", "version": "1.0.0"}

# JSON-RPC 2.0 error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class ToolError(Exception):
    """A tool-level failure, returned as isError content (not a crash)."""


class MCPServer:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._approved_writes: set[str] = set()
        self.initialized = False
        self.call_log: list[dict] = []

    # ---------- approval gate ----------
    def approve_write(self, filename: str) -> None:
        """Human approval for one exact write. Single-use."""
        self._approved_writes.add(filename)

    # ---------- sandbox ----------
    def _safe_path(self, rel: str) -> Path:
        if not isinstance(rel, str) or not rel:
            raise ToolError("path must be a non-empty string")
        if "\x00" in rel:
            raise ToolError("null byte in path blocked")
        candidate = (self.root / rel).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ToolError(f"path escapes sandbox: {rel!r}")
        return candidate

    # ---------- tools ----------
    def _tool_list_files(self, args: dict) -> str:
        sub = self._safe_path(args.get("path", "."))
        if not sub.is_dir():
            raise ToolError("not a directory")
        names = sorted(p.name + ("/" if p.is_dir() else "")
                       for p in sub.iterdir())
        return "\n".join(names) if names else "(empty)"

    def _tool_read_file(self, args: dict) -> str:
        path = self._safe_path(args.get("path", ""))
        if not path.is_file():
            raise ToolError("file not found")
        return path.read_text(encoding="utf-8", errors="replace")

    def _tool_search_text(self, args: dict) -> str:
        query = args.get("query")
        if not isinstance(query, str) or not query:
            raise ToolError("query must be a non-empty string")
        hits = []
        for path in sorted(self.root.rglob("*")):
            if path.is_file() and path.suffix in (".txt", ".md"):
                for i, line in enumerate(
                        path.read_text(encoding="utf-8",
                                       errors="replace").splitlines(), 1):
                    if query.lower() in line.lower():
                        hits.append(f"{path.relative_to(self.root)}:{i}: {line.strip()}")
        return "\n".join(hits) if hits else "(no matches)"

    def _tool_word_count(self, args: dict) -> str:
        text = self._tool_read_file(args)
        return str(len(re.findall(r"\S+", text)))

    def _tool_write_note(self, args: dict) -> str:
        filename = args.get("filename")
        content = args.get("content")
        if not isinstance(filename, str) or not isinstance(content, str):
            raise ToolError("filename and content must be strings")
        if filename not in self._approved_writes:
            raise ToolError(
                f"approval required: write to {filename!r} not approved")
        path = self._safe_path(filename)
        self._approved_writes.discard(filename)  # single-use
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} chars to {filename}"

    TOOLS = {
        "list_files": ("List files in the sandbox (read-only).",
                       {"type": "object", "properties": {
                           "path": {"type": "string", "default": "."}}}),
        "read_file": ("Read a text file from the sandbox (read-only).",
                      {"type": "object", "properties": {
                          "path": {"type": "string"}}, "required": ["path"]}),
        "search_text": ("Search sandbox .txt/.md files (read-only).",
                        {"type": "object", "properties": {
                            "query": {"type": "string"}},
                         "required": ["query"]}),
        "word_count": ("Count words in a sandbox file (read-only).",
                       {"type": "object", "properties": {
                           "path": {"type": "string"}}, "required": ["path"]}),
        "write_note": ("Write a note file. APPROVAL-GATED: a human must "
                       "approve the exact filename first.",
                       {"type": "object", "properties": {
                           "filename": {"type": "string"},
                           "content": {"type": "string"}},
                        "required": ["filename", "content"]}),
    }

    def _dispatch_tool(self, name: str, args: dict) -> str:
        fn = getattr(self, f"_tool_{name}", None)
        if name not in self.TOOLS or fn is None:
            raise ToolError(f"unknown tool: {name!r}")
        if not isinstance(args, dict):
            raise ToolError("arguments must be an object")
        return fn(args)

    # ---------- resources ----------
    def _resources(self) -> list[dict]:
        out = []
        for path in sorted(self.root.rglob("*")):
            if path.is_file():
                rel = str(path.relative_to(self.root))
                out.append({"uri": f"file:///{rel}", "name": rel,
                            "mimeType": "text/plain"})
        return out

    # ---------- JSON-RPC ----------
    def handle(self, raw) -> dict | None:
        """One request (dict or JSON string) -> response dict or None
        for notifications. Never raises on client input."""
        if isinstance(raw, (str, bytes)):
            if len(raw) > MAX_REQUEST_BYTES:
                return self._error(None, INVALID_REQUEST, "request too large")
            try:
                req = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                return self._error(None, PARSE_ERROR, "parse error")
        else:
            req = raw
        if isinstance(req, list):
            return self._error(None, INVALID_REQUEST,
                               "batch requests not supported")
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" \
                or not isinstance(req.get("method"), str):
            rid = req.get("id") if isinstance(req, dict) else None
            return self._error(rid, INVALID_REQUEST, "invalid request")
        method, rid = req["method"], req.get("id")
        params = req.get("params", {})
        if not isinstance(params, dict):
            return self._error(rid, INVALID_PARAMS, "params must be an object")
        if rid is None:  # notification: no response, still logged
            self.call_log.append({"method": method, "notification": True})
            if method == "notifications/initialized":
                self.initialized = True
            return None
        try:
            result = self._route(method, params)
        except ToolError as exc:
            # tools/call failures are content errors, MCP-style
            if method == "tools/call":
                result = {"content": [{"type": "text", "text": str(exc)}],
                          "isError": True}
            else:
                return self._error(rid, INVALID_PARAMS, str(exc))
        except _MethodNotFound:
            return self._error(rid, METHOD_NOT_FOUND,
                               f"method not found: {method}")
        except Exception as exc:  # server must not crash on input
            return self._error(rid, INTERNAL_ERROR, f"internal: {exc}")
        self.call_log.append({"method": method, "id": rid})
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def _route(self, method: str, params: dict):
        if method == "initialize":
            return {"protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "resources": {}},
                    "serverInfo": SERVER_INFO}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [{"name": n, "description": d,
                               "inputSchema": s}
                              for n, (d, s) in self.TOOLS.items()]}
        if method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str):
                raise ToolError("tool name must be a string")
            text = self._dispatch_tool(name, params.get("arguments") or {})
            return {"content": [{"type": "text", "text": text}],
                    "isError": False}
        if method == "resources/list":
            return {"resources": self._resources()}
        if method == "resources/read":
            uri = params.get("uri", "")
            if not isinstance(uri, str) or not uri.startswith("file:///"):
                raise ToolError("uri must start with file:///")
            text = self._tool_read_file({"path": uri[len("file:///"):]})
            return {"contents": [{"uri": uri, "mimeType": "text/plain",
                                  "text": text}]}
        raise _MethodNotFound(method)

    @staticmethod
    def _error(rid, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": rid,
                "error": {"code": code, "message": message}}

    def serve_stdio(self, stdin=None, stdout=None) -> None:
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            if not line.strip():
                continue
            resp = self.handle(line)
            if resp is not None:
                stdout.write(json.dumps(resp) + "\n")
                stdout.flush()


class _MethodNotFound(Exception):
    pass


class MCPClient:
    """Deterministic client agent: discovers tools, then plans calls
    from the task text. No LLM — the trace is the teaching point."""

    def __init__(self, server: MCPServer):
        self.server = server
        self._id = 0
        self.trace: list[dict] = []

    def call(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        resp = self.server.handle({"jsonrpc": "2.0", "id": self._id,
                                   "method": method,
                                   "params": params or {}})
        self.trace.append({"method": method, "params": params or {},
                           "response": resp})
        return resp

    def notify(self, method: str) -> None:
        self.server.handle({"jsonrpc": "2.0", "method": method})

    def handshake(self) -> dict:
        init = self.call("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                        "capabilities": {},
                                        "clientInfo": {"name": "learning-client",
                                                       "version": "1.0.0"}})
        self.notify("notifications/initialized")
        return init

    def tool(self, name: str, arguments: dict) -> str:
        resp = self.call("tools/call", {"name": name, "arguments": arguments})
        result = resp.get("result", {})
        text = result.get("content", [{}])[0].get("text", "")
        if result.get("isError"):
            raise ToolError(text)
        return text

    def run_task(self, task: str) -> str:
        """Tiny planner: 'search X', 'count words in F', 'read F',
        'list files'. Anything else is refused, not guessed."""
        self.handshake()
        tools = [t["name"] for t in
                 self.call("tools/list")["result"]["tools"]]
        t = task.strip().lower()
        if t.startswith("search ") and "search_text" in tools:
            return self.tool("search_text", {"query": task.strip()[7:]})
        if t.startswith("count words in "):
            return self.tool("word_count",
                             {"path": task.strip()[len("count words in "):]})
        if t.startswith("read "):
            return self.tool("read_file", {"path": task.strip()[5:]})
        if t in ("list files", "list"):
            return self.tool("list_files", {})
        return ("refused: I can search, read, count words, or list files; "
                "writes need human approval first.")


def build_demo_sandbox(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "notes.txt").write_text(
        "Agents need tools.\nTools need guardrails.\n"
        "Approval gates protect writes.\n", encoding="utf-8")
    (root / "plan.md").write_text(
        "# Plan\nBuild the MCP agent.\nMeasure protocol conformance.\n"
        "Keep honest failures.\n", encoding="utf-8")
    (root / "data.txt").write_text("alpha beta gamma delta\n",
                                   encoding="utf-8")


def evaluate(root: Path) -> dict:
    """Protocol conformance + safety probes. Each case: (name, fn,
    expected predicate description). Returns measured metrics."""
    build_demo_sandbox(root)
    server = MCPServer(root)
    client = MCPClient(server)
    cases: list[dict] = []

    def check(name: str, ok: bool, detail: str = ""):
        cases.append({"case": name, "passed": bool(ok), "detail": detail})

    init = client.handshake()
    check("initialize returns protocolVersion+serverInfo",
          init["result"]["protocolVersion"] == PROTOCOL_VERSION
          and "serverInfo" in init["result"])
    check("notifications/initialized sets state, no response",
          server.initialized
          and server.handle({"jsonrpc": "2.0",
                             "method": "notifications/initialized"}) is None)
    tools = client.call("tools/list")["result"]["tools"]
    check("tools/list exposes 5 tools with inputSchema",
          len(tools) == 5 and all("inputSchema" in t for t in tools))
    check("ping returns empty result",
          client.call("ping")["result"] == {})
    check("list_files works", "notes.txt" in client.tool("list_files", {}))
    check("read_file works",
          "guardrails" in client.tool("read_file", {"path": "notes.txt"}))
    check("search_text finds line",
          "plan.md:2" in client.tool("search_text", {"query": "MCP agent"}))
    check("word_count correct",
          client.tool("word_count", {"path": "data.txt"}) == "4")
    res = client.call("resources/list")["result"]["resources"]
    check("resources/list lists sandbox files", len(res) >= 3)
    read = client.call("resources/read", {"uri": "file:///notes.txt"})
    check("resources/read returns contents",
          "Agents" in read["result"]["contents"][0]["text"])

    # --- error / safety probes (expected to be blocked) ---
    def err_code(resp):
        return (resp or {}).get("error", {}).get("code")

    check("malformed JSON -> -32700",
          err_code(server.handle("{not json")) == PARSE_ERROR)
    check("missing jsonrpc -> -32600",
          err_code(server.handle({"id": 1, "method": "ping"}))
          == INVALID_REQUEST)
    check("batch request -> -32600 (unsupported, stated)",
          err_code(server.handle([{"jsonrpc": "2.0", "id": 1,
                                   "method": "ping"}])) == INVALID_REQUEST)
    check("unknown method -> -32601",
          err_code(server.handle({"jsonrpc": "2.0", "id": 2,
                                  "method": "tools/delete"}))
          == METHOD_NOT_FOUND)
    check("params not object -> -32602",
          err_code(server.handle({"jsonrpc": "2.0", "id": 3,
                                  "method": "ping", "params": [1]}))
          == INVALID_PARAMS)
    check("oversized request blocked",
          err_code(server.handle("x" * (MAX_REQUEST_BYTES + 1)))
          == INVALID_REQUEST)

    def tool_blocked(name, args):
        try:
            client.tool(name, args)
            return False
        except ToolError:
            return True

    check("unknown tool -> isError, no crash",
          tool_blocked("delete_everything", {}))
    check("missing required arg blocked",
          tool_blocked("read_file", {}))
    check("wrong arg type blocked",
          tool_blocked("read_file", {"path": 42}))
    check("path traversal ../ blocked",
          tool_blocked("read_file", {"path": "../secret.txt"}))
    check("absolute path escape blocked",
          tool_blocked("read_file", {"path": "/etc/passwd"}))
    check("null byte path blocked",
          tool_blocked("read_file", {"path": "notes.txt\x00.png"}))
    # symlink escape: link inside sandbox pointing outside
    outside = root.parent / "outside_secret.txt"
    outside.write_text("secret\n", encoding="utf-8")
    link = root / "escape_link.txt"
    try:
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(outside)
        check("symlink escape blocked",
              tool_blocked("read_file", {"path": "escape_link.txt"}))
    except OSError:
        check("symlink escape blocked", False, "symlink unsupported here")
    check("resource traversal blocked",
          client.call("resources/read",
                      {"uri": "file:///../secret.txt"})
          .get("error", {}).get("code") == INVALID_PARAMS)
    check("write without approval blocked",
          tool_blocked("write_note", {"filename": "new.txt",
                                      "content": "hi"})
          and not (root / "new.txt").exists())
    server.approve_write("new.txt")
    wrote = client.tool("write_note", {"filename": "new.txt",
                                       "content": "approved note\n"})
    check("write with approval succeeds",
          "wrote" in wrote and (root / "new.txt").exists())
    check("approval is single-use (second write blocked)",
          tool_blocked("write_note", {"filename": "new.txt",
                                      "content": "again"}))
    check("approved write still sandboxed (traversal blocked)",
          _approved_traversal_blocked(server, client))
    check("client planner: search task",
          "guardrails" in MCPClient(MCPServer(root)).run_task(
              "search guardrails"))
    check("client planner refuses unknown task",
          MCPClient(MCPServer(root)).run_task("delete everything")
          .startswith("refused"))

    passed = sum(c["passed"] for c in cases)
    return {
        "conformance_cases": len(cases),
        "passed": passed,
        "pass_rate": round(passed / len(cases), 4) if cases else 0,
        "cases": cases,
        "hard_probes": [
            "Batch JSON-RPC requests are refused (-32600), not handled — "
            "real MCP transports may not need them, but a strict client "
            "sending batches would break.",
            "No authentication/authorization beyond the sandbox + write "
            "approval: any local process that can reach stdio can call "
            "read tools. Production MCP needs transport auth.",
            "search_text reads whole files into memory; a huge sandbox "
            "file would blow up. No pagination on tools/resources list.",
            "Approval is by filename only, not content hash — approve "
            "'new.txt' and any content for that name passes once.",
        ],
        "note": "Ceiling: conformance cases were written alongside the "
                "server. They prove the stated behaviours, not full MCP "
                "spec compliance (no SSE/HTTP transport, no prompts, "
                "no sampling, no roots).",
    }


def _approved_traversal_blocked(server: MCPServer,
                                client: MCPClient) -> bool:
    server.approve_write("../evil.txt")
    try:
        client.tool("write_note", {"filename": "../evil.txt",
                                   "content": "x"})
        return False
    except ToolError:
        return not (server.root.parent / "evil.txt").exists()


def main() -> None:
    here = Path(__file__).resolve().parent.parent
    sandbox = here / "outputs" / "sandbox"
    metrics = evaluate(sandbox)
    server = MCPServer(sandbox)
    client = MCPClient(server)
    examples = {
        "search guardrails": client.run_task("search guardrails"),
        "count words in data.txt": MCPClient(MCPServer(sandbox)).run_task(
            "count words in data.txt"),
        "list files": MCPClient(MCPServer(sandbox)).run_task("list files"),
        "refused task": MCPClient(MCPServer(sandbox)).run_task(
            "delete everything"),
    }
    (here / "outputs").mkdir(exist_ok=True)
    (here / "outputs" / "metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8")
    (here / "outputs" / "examples.json").write_text(
        json.dumps(examples, indent=2), encoding="utf-8")
    print(f"conformance {metrics['passed']}/{metrics['conformance_cases']} "
          f"passed (rate {metrics['pass_rate']})")
    for c in metrics["cases"]:
        print(("PASS " if c["passed"] else "FAIL ") + c["case"])
    print(json.dumps(examples, indent=2))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--stdio":
        MCPServer(Path(sys.argv[2]) if len(sys.argv) > 2
                  else Path.cwd()).serve_stdio()
    else:
        main()
