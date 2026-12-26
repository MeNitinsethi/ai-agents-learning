import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from code_review_bot import (  # noqa: E402
    ApprovalRequired, CORPUS, HARD_PROBES, apply_fixes, evaluate,
    propose_fixes, review_diff, review_source,
)


def rules(source):
    return {f.rule for f in review_source(source)}


class SecurityRules(unittest.TestCase):
    def test_eval_and_exec_critical(self):
        findings = review_source("eval(x)\nexec(y)\n")
        self.assertEqual([f.rule for f in findings],
                         ["eval-exec", "eval-exec"])
        self.assertTrue(all(f.severity == "critical" for f in findings))

    def test_shell_true_and_os_system(self):
        self.assertIn("shell-true", rules(
            "import subprocess\nsubprocess.run(c, shell=True)\n"))
        self.assertIn("shell-command", rules("import os\nos.system(c)\n"))
        self.assertNotIn("shell-true", rules(
            "import subprocess\nsubprocess.run(['ls'], shell=False)\n"))

    def test_sql_injection_vs_parameterised(self):
        self.assertIn("sql-injection", rules(
            "cur.execute(f'SELECT {x}')\n"))
        self.assertNotIn("sql-injection", rules(
            "cur.execute('SELECT ?', (x,))\n"))

    def test_hardcoded_secret_vs_env(self):
        self.assertIn("hardcoded-secret", rules("password = 'hunter2x'\n"))
        self.assertNotIn("hardcoded-secret", rules(
            "import os\npassword = os.environ['P']\n"))

    def test_unsafe_deserialize(self):
        self.assertIn("unsafe-deserialize", rules(
            "import pickle\npickle.loads(b)\n"))
        self.assertNotIn("unsafe-deserialize", rules(
            "import yaml\nyaml.safe_load(t)\n"))

    def test_eval_in_string_is_clean(self):
        self.assertEqual(rules("HELP = 'never eval(x)'\n"), set())


class BugAndStyleRules(unittest.TestCase):
    def test_mutable_default(self):
        self.assertIn("mutable-default", rules("def f(a=[]):\n    pass\n"))
        self.assertNotIn("mutable-default", rules("def f(a=None):\n    pass\n"))

    def test_bare_and_swallowed_except(self):
        self.assertIn("bare-except", rules(
            "try:\n    x()\nexcept:\n    raise\n"))
        self.assertIn("swallowed-exception", rules(
            "try:\n    x()\nexcept OSError:\n    pass\n"))

    def test_open_with_suppressed(self):
        self.assertIn("open-without-with", rules("f = open('x')\n"))
        self.assertNotIn("open-without-with", rules(
            "with open('x') as f:\n    pass\n"))

    def test_eq_none_and_is_literal(self):
        self.assertIn("eq-none", rules("x == None\n"))
        self.assertIn("is-literal", rules("x is 42\n"))
        self.assertEqual(rules("x is None\n"), set())

    def test_unused_import(self):
        self.assertIn("unused-import", rules("import json\nx = 1\n"))
        self.assertNotIn("unused-import", rules(
            "import json\nx = json.dumps({})\n"))

    def test_syntax_error_is_critical_finding(self):
        findings = review_source("def broken(:\n")
        self.assertEqual(findings[0].rule, "syntax-error")
        self.assertEqual(findings[0].severity, "critical")

    def test_severity_ordering(self):
        findings = review_source("print(x)\neval(y)\n")
        self.assertEqual(findings[0].severity, "critical")


class DiffAndGate(unittest.TestCase):
    def test_review_diff_only_added_lines(self):
        new_source = "x = 1\neval(y)\nprint(z)\n"
        diff = ("@@ -1,2 +1,3 @@\n x = 1\n+eval(y)\n print(z)\n")
        found = review_diff(diff, new_source)
        self.assertEqual([f.rule for f in found], ["eval-exec"])

    def test_apply_requires_approval(self):
        with self.assertRaises(ApprovalRequired):
            apply_fixes("x == None\n", approved=False)

    def test_approved_fix_applies_and_rereviews(self):
        fixed, before, after = apply_fixes("x == None\ny is 42\n",
                                           approved=True)
        self.assertIn("x is None", fixed)
        self.assertIn("y == 42", fixed)
        self.assertEqual(len(after), 0)
        self.assertEqual(len(before), 2)

    def test_propose_does_not_apply(self):
        findings, proposed = propose_fixes("password = 'hunter2x'\n")
        self.assertIn("hardcoded-secret", {f.rule for f in findings})
        self.assertIn("hunter2x", proposed)  # security fix is human-only


class Evaluation(unittest.TestCase):
    def test_main_corpus_ceiling(self):
        result = evaluate(CORPUS)
        self.assertEqual(result["fp"], 0)
        self.assertEqual(result["fn"], 0)
        self.assertEqual(result["recall"], 1.0)

    def test_hard_probes_keep_failures(self):
        result = evaluate(HARD_PROBES)
        self.assertEqual(result["fn"], 3)   # alias/getattr/taint missed
        self.assertEqual(result["fp"], 2)   # md5 checksum, dice random

    def test_clean_snippets_have_no_findings(self):
        for name, category, source, expected in CORPUS:
            if category == "clean":
                self.assertEqual(review_source(source), [], name)


if __name__ == "__main__":
    unittest.main()
