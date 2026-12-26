import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mcp_agent import (  # noqa: E402
    INVALID_PARAMS, INVALID_REQUEST, METHOD_NOT_FOUND, PARSE_ERROR,
    MCPClient, MCPServer, ToolError, build_demo_sandbox, evaluate)


class TestMCP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "sandbox"
        build_demo_sandbox(self.root)
        self.server = MCPServer(self.root)
        self.client = MCPClient(self.server)

    def tearDown(self):
        self.tmp.cleanup()

    def test_handshake_and_tools_list(self):
        init = self.client.handshake()
        self.assertIn("protocolVersion", init["result"])
        self.assertTrue(self.server.initialized)
        names = [t["name"] for t in
                 self.client.call("tools/list")["result"]["tools"]]
        self.assertEqual(names, ["list_files", "read_file", "search_text",
                                 "word_count", "write_note"])

    def test_read_tools(self):
        self.assertIn("notes.txt", self.client.tool("list_files", {}))
        self.assertIn("guardrails",
                      self.client.tool("read_file", {"path": "notes.txt"}))
        self.assertEqual(
            self.client.tool("word_count", {"path": "data.txt"}), "4")

    def test_resources(self):
        res = self.client.call("resources/list")["result"]["resources"]
        self.assertGreaterEqual(len(res), 3)
        read = self.client.call("resources/read",
                                {"uri": "file:///plan.md"})
        self.assertIn("MCP", read["result"]["contents"][0]["text"])

    def test_malformed_and_invalid(self):
        self.assertEqual(self.server.handle("{bad")["error"]["code"],
                         PARSE_ERROR)
        self.assertEqual(
            self.server.handle({"id": 1, "method": "ping"})
            ["error"]["code"], INVALID_REQUEST)
        self.assertEqual(
            self.server.handle({"jsonrpc": "2.0", "id": 1,
                                "method": "nope"})["error"]["code"],
            METHOD_NOT_FOUND)
        self.assertEqual(
            self.server.handle({"jsonrpc": "2.0", "id": 1,
                                "method": "ping", "params": []})
            ["error"]["code"], INVALID_PARAMS)

    def test_notification_no_response(self):
        self.assertIsNone(self.server.handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_unknown_tool_is_error_not_crash(self):
        with self.assertRaises(ToolError):
            self.client.tool("rm_rf", {})

    def test_path_traversal_blocked(self):
        for bad in ("../secret.txt", "/etc/passwd", "a/../../x",
                    "notes.txt\x00.png"):
            with self.assertRaises(ToolError, msg=bad):
                self.client.tool("read_file", {"path": bad})

    def test_symlink_escape_blocked(self):
        outside = Path(self.tmp.name) / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        (self.root / "link.txt").symlink_to(outside)
        with self.assertRaises(ToolError):
            self.client.tool("read_file", {"path": "link.txt"})

    def test_write_approval_gate_single_use(self):
        with self.assertRaises(ToolError):
            self.client.tool("write_note",
                             {"filename": "n.txt", "content": "hi"})
        self.assertFalse((self.root / "n.txt").exists())
        self.server.approve_write("n.txt")
        self.client.tool("write_note",
                         {"filename": "n.txt", "content": "hi"})
        self.assertTrue((self.root / "n.txt").exists())
        with self.assertRaises(ToolError):  # single-use
            self.client.tool("write_note",
                             {"filename": "n.txt", "content": "again"})

    def test_approved_write_still_sandboxed(self):
        self.server.approve_write("../evil.txt")
        with self.assertRaises(ToolError):
            self.client.tool("write_note",
                             {"filename": "../evil.txt", "content": "x"})

    def test_client_planner_and_refusal(self):
        self.assertIn("guardrails",
                      MCPClient(MCPServer(self.root)).run_task(
                          "search guardrails"))
        self.assertTrue(MCPClient(MCPServer(self.root)).run_task(
            "send an email").startswith("refused"))

    def test_stdio_roundtrip(self):
        req = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"})
        out = io.StringIO()
        self.server.serve_stdio(stdin=io.StringIO(req + "\n"), stdout=out)
        resp = json.loads(out.getvalue())
        self.assertEqual(resp["id"], 7)
        self.assertEqual(resp["result"], {})

    def test_evaluate_all_pass(self):
        metrics = evaluate(Path(self.tmp.name) / "eval_sandbox")
        self.assertEqual(metrics["passed"], metrics["conformance_cases"],
                         metrics["cases"])


if __name__ == "__main__":
    unittest.main()
