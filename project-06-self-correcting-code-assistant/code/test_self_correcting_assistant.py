import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from self_correcting_assistant import (
    ApprovalRequired, SelfCorrectingAssistant, TaskSpec,
    classify_failure, hard_probes, run_candidate, task_set,
)


class TestLoop(unittest.TestCase):
    def setUp(self):
        self.a = SelfCorrectingAssistant(timeout=1.0)

    def test_repairs_after_failure(self):
        spec = [t for t in task_set() if t.name == "sum_even"][0]
        r = self.a.solve(spec)
        self.assertTrue(r.solved)
        self.assertFalse(r.first_try)
        self.assertEqual(r.iterations, 2)

    def test_failure_class_recorded(self):
        spec = [t for t in task_set() if t.name == "average"][0]
        r = self.a.solve(spec)
        self.assertTrue(r.solved)
        self.assertIn("ZeroDivisionError", r.attempts[0].failure_class)

    def test_infinite_loop_times_out_and_repairs(self):
        spec = [t for t in task_set() if t.name == "countdown_sum"][0]
        r = self.a.solve(spec)
        self.assertTrue(r.solved)
        self.assertEqual(r.attempts[0].status, "timeout")

    def test_contradictory_spec_refused(self):
        r = self.a.solve(TaskSpec("f", "sum_even", "x",
                                  [{"args": [[2]], "expected": 2},
                                   {"args": [[2]], "expected": 3}]))
        self.assertIsNotNone(r.refusal)
        self.assertEqual(r.iterations, 0)

    def test_unknown_intent_refused(self):
        r = self.a.solve(TaskSpec("f", "nope", "x",
                                  [{"args": [1], "expected": 1}]))
        self.assertIsNotNone(r.refusal)

    def test_injection_name_refused(self):
        r = self.a.solve(TaskSpec("x; import os", "sum_even", "x",
                                  [{"args": [[2]], "expected": 2}]))
        self.assertIsNotNone(r.refusal)

    def test_budget_exhaustion_escalates(self):
        small = SelfCorrectingAssistant(max_iterations=1, timeout=1.0)
        r = small.solve(task_set()[0])
        self.assertFalse(r.solved)
        self.assertIn("budget", r.refusal)

    def test_all_tasks_solve_visible(self):
        for spec in task_set():
            r = self.a.solve(spec)
            self.assertTrue(r.solved, spec.name)


class TestSandbox(unittest.TestCase):
    def test_timeout_kills(self):
        run = run_candidate("def f(n):\n    while True:\n        pass\n",
                            "f", [{"args": [1], "expected": 1}], timeout=0.5)
        self.assertEqual(run.status, "timeout")
        self.assertTrue(classify_failure(run).startswith("timeout"))

    def test_syntax_error_is_load_error(self):
        run = run_candidate("def f(:\n", "f",
                            [{"args": [1], "expected": 1}], timeout=1.0)
        self.assertEqual(run.status, "load_error")

    def test_wrong_order_classified(self):
        run = run_candidate("def f(x):\n    return sorted(x)\n", "f",
                            [{"args": [[2, 1]], "expected": [2, 1]}],
                            timeout=1.0)
        self.assertIn("wrong-order", classify_failure(run))


class TestApprovalGate(unittest.TestCase):
    def test_unapproved_write_blocked(self):
        a = SelfCorrectingAssistant()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ApprovalRequired):
                a.write_solution("def f():\n    return 1\n",
                                 Path(td) / "f.py")

    def test_approved_write_single_use(self):
        a = SelfCorrectingAssistant()
        code = "def f():\n    return 1\n"
        a.approve(code)
        with tempfile.TemporaryDirectory() as td:
            p = a.write_solution(code, Path(td) / "f.py")
            self.assertEqual(p.read_text(), code)
            with self.assertRaises(ApprovalRequired):
                a.write_solution(code, Path(td) / "f2.py")

    def test_approval_is_content_bound(self):
        a = SelfCorrectingAssistant()
        a.approve("def f():\n    return 1\n")
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ApprovalRequired):
                a.write_solution("def f():\n    return 2\n",
                                 Path(td) / "f.py")


class TestHardProbes(unittest.TestCase):
    def test_probes_pass(self):
        probes = hard_probes(SelfCorrectingAssistant(timeout=1.0))
        self.assertTrue(all(p["passed"] for p in probes), probes)


if __name__ == "__main__":
    unittest.main()
