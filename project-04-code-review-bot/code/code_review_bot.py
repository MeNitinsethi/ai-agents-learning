"""Project 4: Code Review Bot (AI Agents learning series).

Original, Python-standard-library-only, deterministic AST reviewer.
It reviews synthetic Python snippets with known ground truth, reports
bug / security / style findings with severity, proposes fixes, and
applies a fix ONLY behind an explicit approval gate. It never writes
files on its own; the demo writes only its own outputs/ metrics.

No language model: every finding comes from a named AST rule, so the
evaluation can measure precision/recall per rule and the false
positives are reproducible. That is also the honest limit -- aliasing,
dynamic dispatch and cross-variable taint flow defeat static rules,
and the hard probes below keep those failures in the metrics.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUTS = PROJECT_ROOT / "outputs"

SEVERITIES = ("critical", "high", "medium", "low")


@dataclass
class Finding:
    rule: str
    category: str  # security | bug | style
    severity: str
    line: int
    message: str
    fix: str = ""          # human-readable proposed fix
    auto_fixable: bool = False

    def key(self):
        return (self.rule, self.line)


class ApprovalRequired(PermissionError):
    """Raised when a write is attempted without approval."""


# ---------------------------------------------------------------- rules

SECRET_NAME = re.compile(r"(password|passwd|secret|api_?key|token|private_?key)", re.I)
WEAK_HASH = {"md5", "sha1"}
SHELL_FUNCS = {"system", "popen", "getoutput", "getstatusoutput"}


def _call_name(node):
    """Dotted name of a call target, e.g. os.path.join; '' if unknown."""
    parts = []
    cur = node.func
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _is_stringy(node):
    """String built by f-string / % / .format / concatenation."""
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
            and node.func.attr == "format":
        return True
    return False


class Reviewer(ast.NodeVisitor):
    def __init__(self, source):
        self.source = source
        self.lines = source.splitlines()
        self.findings = []
        self.imported = {}   # name -> line
        self.used_names = set()
        self._func_depth = 0

    def add(self, rule, category, severity, line, message, fix="", auto=False):
        self.findings.append(Finding(rule, category, severity, line,
                                     message, fix, auto))

    # -- generic ------------------------------------------------------
    def visit_Name(self, node):
        self.used_names.add(node.id)
        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            self.imported[(alias.asname or alias.name).split(".")[0]] = node.lineno
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        for alias in node.names:
            if alias.name == "*":
                self.add("wildcard-import", "style", "medium", node.lineno,
                         "Wildcard import hides where names come from.",
                         "Import names explicitly.")
            else:
                self.imported[alias.asname or alias.name] = node.lineno
        self.generic_visit(node)

    # -- assignments: hardcoded secrets -------------------------------
    def visit_Assign(self, node):
        for target in node.targets:
            name = target.id if isinstance(target, ast.Name) else \
                target.attr if isinstance(target, ast.Attribute) else ""
            if name and SECRET_NAME.search(name) \
                    and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str) \
                    and len(node.value.value) >= 4:
                self.add("hardcoded-secret", "security", "critical", node.lineno,
                         f"'{name}' is assigned a literal secret in source.",
                         "Load it from the environment / a secret manager "
                         "and rotate the exposed value.")
        self.generic_visit(node)

    # -- calls ----------------------------------------------------------
    def visit_Call(self, node):
        name = _call_name(node)
        tail = name.rsplit(".", 1)[-1]
        line = node.lineno

        if name in ("eval", "exec"):
            self.add("eval-exec", "security", "critical", line,
                     f"{name}() executes arbitrary code.",
                     "Parse data with ast.literal_eval or a real parser.")
        if name == "__import__":
            self.add("dynamic-import", "security", "high", line,
                     "__import__ with a dynamic name can load arbitrary modules.",
                     "Import statically; allowlist module names if dynamic.")
        if name.startswith("os.") and tail in SHELL_FUNCS:
            self.add("shell-command", "security", "critical", line,
                     f"{name}() runs a shell command string.",
                     "Use subprocess with an argument list and shell=False.")
        if name.startswith("subprocess.") or tail in ("Popen", "call", "run"):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) \
                        and kw.value.value is True:
                    self.add("shell-true", "security", "critical", line,
                             "subprocess with shell=True invites command injection.",
                             "Pass an argument list and shell=False.")
        if name in ("pickle.loads", "pickle.load", "marshal.loads",
                    "yaml.load"):
            extra = ""
            if name == "yaml.load" and any(
                    kw.arg == "Loader" for kw in node.keywords):
                extra = " (Loader given; still prefer safe_load)"
                self.add("unsafe-deserialize", "security", "medium", line,
                         f"{name}() can construct arbitrary objects.{extra}",
                         "Use yaml.safe_load.")
            else:
                self.add("unsafe-deserialize", "security", "critical", line,
                         f"{name}() deserialises untrusted data unsafely.",
                         "Use a safe format (JSON) or yaml.safe_load.")
        if tail in ("execute", "executemany") and node.args \
                and _is_stringy(node.args[0]):
            self.add("sql-injection", "security", "critical", line,
                     "SQL built by string formatting/concatenation.",
                     "Use bound parameters: execute(sql, params).")
        if name.startswith("hashlib.") and tail in WEAK_HASH:
            self.add("weak-hash", "security", "high", line,
                     f"hashlib.{tail} is broken for security use.",
                     "Use hashlib.sha256, or a password KDF for passwords.")
        if name.startswith("random.") and tail in (
                "random", "randint", "choice", "getrandbits"):
            self.add("weak-random", "security", "medium", line,
                     "random module is predictable; unsafe for tokens/ids.",
                     "Use the secrets module for security values.")
        if name == "input" and node.args and isinstance(node.args[0], ast.Constant):
            pass  # input() itself is fine in Python 3
        if name == "print":
            self.add("print-statement", "style", "low", line,
                     "print() left in code; use logging in production paths.",
                     "Replace with logging.", auto=False)
        if name == "open":
            self.add("open-without-with", "bug", "medium", line,
                     "open() outside a with-block can leak the file handle "
                     "on exceptions.", "Use 'with open(...) as f:'.")
        self.generic_visit(node)

    def visit_With(self, node):
        # open() inside with is fine: suppress by temporarily marking.
        before = len(self.findings)
        self.generic_visit(node)
        self.findings = [f for i, f in enumerate(self.findings)
                         if not (i >= before and f.rule == "open-without-with")]

    # -- comparisons ----------------------------------------------------
    def visit_Compare(self, node):
        operands = [node.left] + list(node.comparators)
        for op, left, right in zip(node.ops, operands, operands[1:]):
            none_side = (isinstance(left, ast.Constant) and left.value is None) or \
                        (isinstance(right, ast.Constant) and right.value is None)
            if none_side and isinstance(op, (ast.Eq, ast.NotEq)):
                self.add("eq-none", "style", "low", node.lineno,
                         "Compare to None with 'is' / 'is not', not == / !=.",
                         "Use 'is None' / 'is not None'.", auto=True)
            if isinstance(op, (ast.Is, ast.IsNot)):
                for side in (left, right):
                    if isinstance(side, ast.Constant) and \
                            isinstance(side.value, (int, float, str)) \
                            and side.value is not None:
                        self.add("is-literal", "bug", "medium", node.lineno,
                                 "'is' with a literal compares identity, "
                                 "not equality; result is implementation-defined.",
                                 "Use == for value comparison.", auto=True)
        self.generic_visit(node)

    # -- exception handling ---------------------------------------------
    def visit_ExceptHandler(self, node):
        if node.type is None:
            self.add("bare-except", "bug", "high", node.lineno,
                     "Bare except catches KeyboardInterrupt/SystemExit too.",
                     "Catch Exception or the specific error.")
        if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
            self.add("swallowed-exception", "bug", "high", node.lineno,
                     "Exception silently swallowed with pass.",
                     "Log it, handle it, or re-raise.")
        self.generic_visit(node)

    # -- functions --------------------------------------------------------
    def visit_FunctionDef(self, node):
        defaults = list(node.args.defaults) + \
            [d for d in node.args.kw_defaults if d is not None]
        for default in defaults:
            if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                self.add("mutable-default", "bug", "high", node.lineno,
                         f"Mutable default argument in {node.name}() is "
                         "shared across calls.",
                         "Default to None and create the value inside.")
        # complexity: count branch points
        branches = sum(isinstance(n, (ast.If, ast.For, ast.While,
                                      ast.BoolOp, ast.ExceptHandler))
                       for n in ast.walk(node))
        if branches > 10:
            self.add("high-complexity", "style", "medium", node.lineno,
                     f"{node.name}() has {branches} branch points; "
                     "hard to test and review.",
                     "Split into smaller functions.")
        if node.end_lineno and node.end_lineno - node.lineno > 50:
            self.add("long-function", "style", "medium", node.lineno,
                     f"{node.name}() is {node.end_lineno - node.lineno} lines.",
                     "Extract helpers; one job per function.")
        if node.name in ("list", "dict", "str", "id", "type", "input", "open"):
            self.add("shadow-builtin", "style", "medium", node.lineno,
                     f"Function name '{node.name}' shadows a builtin.",
                     "Rename it.")
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assert(self, node):
        self.add("assert-validation", "bug", "medium", node.lineno,
                 "assert is stripped under python -O; do not validate "
                 "input or permissions with it.",
                 "Raise a real exception instead.")
        self.generic_visit(node)

    def finish(self):
        for name, line in sorted(self.imported.items()):
            if name not in self.used_names:
                self.add("unused-import", "style", "low", line,
                         f"Imported '{name}' is never used.",
                         "Remove the import.", auto=True)
        for i, text in enumerate(self.lines, 1):
            if len(text) > 100:
                self.add("long-line", "style", "low", i,
                         f"Line is {len(text)} characters (>100).",
                         "Wrap it.")
            if "TODO" in text or "FIXME" in text:
                self.add("todo-left", "style", "low", i,
                         "TODO/FIXME left in reviewed code.",
                         "Resolve it or track it in an issue.")
        self.findings.sort(key=lambda f: (SEVERITIES.index(f.severity), f.line))
        return self.findings


def review_source(source: str):
    """Review one Python source string. Returns list[Finding]."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [Finding("syntax-error", "bug", "critical", exc.lineno or 1,
                        f"Code does not parse: {exc.msg}.",
                        "Fix the syntax before review.")]
    reviewer = Reviewer(source)
    reviewer.visit(tree)
    return reviewer.finish()


def review_diff(diff_text: str, new_source: str):
    """Review a unified diff: findings only on added lines of new_source."""
    added = set()
    new_line = 0
    for raw in diff_text.splitlines():
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            new_line = int(match.group(1)) if match else 0
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            added.add(new_line)
            new_line += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            continue
        elif new_line:
            new_line += 1
    return [f for f in review_source(new_source) if f.line in added]


# ------------------------------------------------------- approval gate

AUTO_FIXES = [
    (re.compile(r"==\s*None\b"), "is None"),
    (re.compile(r"!=\s*None\b"), "is not None"),
    (re.compile(r"\bis\s+(\d+)\b"), r"== \1"),
    (re.compile(r"\bis\s+('[^']*'|\"[^\"]*\")"), r"== \1"),
]


def propose_fixes(source: str):
    """Read-only: return (findings, proposed_source) without writing."""
    findings = review_source(source)
    proposed = source
    if any(f.auto_fixable for f in findings):
        for pattern, replacement in AUTO_FIXES:
            proposed = pattern.sub(replacement, proposed)
    return findings, proposed


def apply_fixes(source: str, approved: bool = False):
    """Apply auto-fixable fixes ONLY with explicit approval.

    Returns (new_source, findings_before, findings_after). The caller
    owns writing the result anywhere; this function writes nothing.
    """
    if not approved:
        raise ApprovalRequired(
            "Fixes are proposals until a human approves them. "
            "Call propose_fixes() to inspect, then apply_fixes(..., "
            "approved=True).")
    findings, proposed = propose_fixes(source)
    return proposed, findings, review_source(proposed)


# ------------------------------------------------------------- corpus
# Synthetic snippets with ground truth: expected rule names per snippet.
# Written for this project; bugs are planted on purpose.

CORPUS = [
    ("eval-user-input", "security",
     "def run(expr):\n    return eval(expr)\n", {"eval-exec"}),
    ("exec-block", "security",
     "code = get_code()\nexec(code)\n", {"eval-exec"}),
    ("os-system", "security",
     "import os\ndef ping(host):\n    os.system('ping ' + host)\n",
     {"shell-command"}),
    ("shell-true", "security",
     "import subprocess\ndef go(cmd):\n    subprocess.run(cmd, shell=True)\n",
     {"shell-true"}),
    ("pickle-loads", "security",
     "import pickle\ndef load(blob):\n    return pickle.loads(blob)\n",
     {"unsafe-deserialize"}),
    ("yaml-load", "security",
     "import yaml\ndef load(text):\n    return yaml.load(text)\n",
     {"unsafe-deserialize"}),
    ("sql-fstring", "security",
     "def find(cur, name):\n    cur.execute(f\"SELECT * FROM u WHERE n='{name}'\")\n",
     {"sql-injection"}),
    ("sql-concat", "security",
     "def find(cur, uid):\n    cur.execute('SELECT * FROM u WHERE id=' + uid)\n",
     {"sql-injection"}),
    ("hardcoded-password", "security",
     "password = 'hunter2-secret'\ndef login():\n    return password\n",
     {"hardcoded-secret"}),
    ("hardcoded-api-key", "security",
     "API_KEY = 'sk-live-123456'\nprint(API_KEY)\n",
     {"hardcoded-secret", "print-statement"}),
    ("weak-hash", "security",
     "import hashlib\ndef digest(pw):\n    return hashlib.md5(pw.encode()).hexdigest()\n",
     {"weak-hash"}),
    ("weak-random-token", "security",
     "import random\ndef token():\n    return random.randint(100000, 999999)\n",
     {"weak-random"}),
    ("mutable-default", "bug",
     "def add(item, bucket=[]):\n    bucket.append(item)\n    return bucket\n",
     {"mutable-default"}),
    ("bare-except", "bug",
     "def parse(x):\n    try:\n        return int(x)\n    except:\n        return 0\n",
     {"bare-except"}),
    ("swallowed", "bug",
     "def save(x):\n    try:\n        write(x)\n    except OSError:\n        pass\n",
     {"swallowed-exception"}),
    ("is-literal", "bug",
     "def check(n):\n    return n is 42\n", {"is-literal"}),
    ("open-no-with", "bug",
     "def read(path):\n    f = open(path)\n    return f.read()\n",
     {"open-without-with"}),
    ("assert-validation", "bug",
     "def withdraw(amount):\n    assert amount > 0\n    return amount\n",
     {"assert-validation"}),
    ("eq-none", "style",
     "def check(x):\n    return x == None\n", {"eq-none"}),
    ("unused-import", "style",
     "import json\nimport os\ndef cwd():\n    return os.getcwd()\n",
     {"unused-import"}),
    ("wildcard-import", "style",
     "from os.path import *\ndef go():\n    return join('a', 'b')\n",
     {"wildcard-import"}),
    ("print-left", "style",
     "def total(xs):\n    print('debug', xs)\n    return sum(xs)\n",
     {"print-statement"}),
    ("todo-left", "style",
     "def total(xs):\n    # TODO handle empty list\n    return sum(xs)\n",
     {"todo-left"}),
    # clean snippets: no findings expected
    ("clean-parameterised-sql", "clean",
     "def find(cur, uid):\n    cur.execute('SELECT * FROM u WHERE id=?', (uid,))\n",
     set()),
    ("clean-env-secret", "clean",
     "import os\npassword = os.environ['APP_PASSWORD']\ndef login():\n    return password\n",
     set()),
    ("clean-subprocess-list", "clean",
     "import subprocess\ndef go():\n    subprocess.run(['ls', '-la'], shell=False)\n",
     set()),
    ("clean-with-open", "clean",
     "def read(path):\n    with open(path) as f:\n        return f.read()\n",
     set()),
    ("clean-literal-eval", "clean",
     "import ast\ndef parse(text):\n    return ast.literal_eval(text)\n",
     set()),
    ("clean-is-none", "clean",
     "def check(x):\n    return x is None\n", set()),
    ("clean-specific-except", "clean",
     "def parse(x):\n    try:\n        return int(x)\n    except ValueError:\n        return 0\n",
     set()),
]

# Hard probes: known-hard cases kept in the metrics, not deleted.
# expected = what a perfect reviewer would say.
HARD_PROBES = [
    ("alias-eval-missed", "security",
     "runner = eval\ndef run(expr):\n    return runner(expr)\n",
     {"eval-exec"}),  # aliasing defeats the name rule -> false negative
    ("getattr-shell-missed", "security",
     "import os\ndef ping(h):\n    getattr(os, 'system')('ping ' + h)\n",
     {"shell-command"}),  # dynamic dispatch -> false negative
    ("sql-via-variable-missed", "security",
     "def find(cur, uid):\n    q = 'SELECT * FROM u WHERE id=' + uid\n"
     "    cur.execute(q)\n",
     {"sql-injection"}),  # no taint tracking -> false negative
    ("md5-checksum-false-positive", "clean",
     "import hashlib\ndef checksum(data):\n    return hashlib.md5(data).hexdigest()\n",
     set()),  # md5 for a file checksum is acceptable -> false positive
    ("random-simulation-false-positive", "clean",
     "import random\ndef dice():\n    return random.randint(1, 6)\n",
     set()),  # dice roll is not a token -> false positive
    ("eval-in-string-clean", "clean",
     "HELP = 'never call eval(x) on user input'\ndef show():\n    return HELP\n",
     set()),  # AST sees a string, not a call -> correctly clean
]


def evaluate(corpus):
    tp = fp = fn = 0
    per_category = {}
    details = []
    for name, category, source, expected in corpus:
        found = {f.rule for f in review_source(source)}
        hit, extra, missed = expected & found, found - expected, expected - found
        tp += len(hit); fp += len(extra); fn += len(missed)
        bucket = per_category.setdefault(category, [0, 0, 0])
        bucket[0] += len(hit); bucket[1] += len(extra); bucket[2] += len(missed)
        details.append({"snippet": name, "category": category,
                        "expected": sorted(expected), "found": sorted(found),
                        "false_positives": sorted(extra),
                        "false_negatives": sorted(missed)})
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    cats = {}
    for cat, (c_tp, c_fp, c_fn) in sorted(per_category.items()):
        cats[cat] = {
            "precision": round(c_tp / (c_tp + c_fp), 4) if c_tp + c_fp else 1.0,
            "recall": round(c_tp / (c_tp + c_fn), 4) if c_tp + c_fn else 1.0,
            "tp": c_tp, "fp": c_fp, "fn": c_fn}
    return {"precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(f1, 4), "tp": tp, "fp": fp, "fn": fn,
            "per_category": cats, "details": details}


def main():
    main_eval = evaluate(CORPUS)
    hard_eval = evaluate(HARD_PROBES)

    demo_source = (
        "import os, pickle\n"
        "password = 'hunter2-secret'\n"
        "def load(blob, cache=[]):\n"
        "    data = pickle.loads(blob)\n"
        "    if data == None:\n"
        "        print('empty')\n"
        "    return data\n")
    findings, proposed = propose_fixes(demo_source)
    gate_blocked = False
    try:
        apply_fixes(demo_source, approved=False)
    except ApprovalRequired:
        gate_blocked = True
    fixed, before, after = apply_fixes(demo_source, approved=True)

    metrics = {
        "corpus_snippets": len(CORPUS),
        "planted_issues": sum(len(c[3]) for c in CORPUS),
        "main": {k: v for k, v in main_eval.items() if k != "details"},
        "hard_probes": {k: v for k, v in hard_eval.items() if k != "details"},
        "hard_probe_failures": [d for d in hard_eval["details"]
                                if d["false_positives"] or d["false_negatives"]],
        "approval_gate_blocked_unapproved_apply": gate_blocked,
        "demo_findings_before": len(before),
        "demo_findings_after_approved_fix": len(after),
        "note": "Synthetic corpus written alongside the rules: main scores "
                "are a ceiling. Hard probes show the real boundary "
                "(aliasing, dynamic dispatch, taint flow, context-blind "
                "weak-hash/random rules).",
    }
    examples = {
        "demo_source": demo_source,
        "demo_findings": [asdict(f) for f in findings],
        "proposed_fix_diff_note": "Only auto-fixable style fixes are "
                                  "proposed as code; security/bug findings "
                                  "carry a human fix instruction.",
        "proposed_source": proposed,
        "corpus_details": main_eval["details"],
    }
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    (OUTPUTS / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    (OUTPUTS / "examples.json").write_text(json.dumps(examples, indent=2) + "\n")

    print(f"Corpus: {len(CORPUS)} snippets, "
          f"{metrics['planted_issues']} planted issues")
    print(f"Main  precision={main_eval['precision']} "
          f"recall={main_eval['recall']} f1={main_eval['f1']} "
          f"(tp={main_eval['tp']} fp={main_eval['fp']} fn={main_eval['fn']})")
    print(f"Hard  precision={hard_eval['precision']} "
          f"recall={hard_eval['recall']} "
          f"(tp={hard_eval['tp']} fp={hard_eval['fp']} fn={hard_eval['fn']})")
    for d in metrics["hard_probe_failures"]:
        print(f"  hard probe {d['snippet']}: "
              f"FP={d['false_positives']} FN={d['false_negatives']}")
    print(f"Approval gate blocked unapproved apply: {gate_blocked}")
    print(f"Demo findings {len(before)} -> {len(after)} after approved fix")
    return metrics


if __name__ == "__main__":
    main()
