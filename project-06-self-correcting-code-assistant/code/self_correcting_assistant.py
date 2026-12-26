"""Project 6 — Self-Correcting Code Assistant.

Original Python, standard library only, no LLM and no API keys.

The loop is the product: generate a candidate function from a spec,
run the spec's example tests in a sandboxed subprocess with a timeout,
read the failure, classify it, repair, and repeat under a step budget.

The "generator" is a deterministic pattern proposer: each recognised
intent has an ordered ladder of implementations, naive first. That is
deliberately honest — it is not a language model. What transfers to an
LLM version is everything around the proposer: the sandbox, the
failure classifier, the repair policy, the budget, the contradiction
check, and the approval gate before any file is written.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


class ApprovalRequired(Exception):
    """Raised when a write is attempted without matching approval."""


class SpecError(Exception):
    """Raised when a spec is malformed or self-contradictory."""


# --------------------------------------------------------------------------
# Spec
# --------------------------------------------------------------------------

_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


@dataclass
class TaskSpec:
    name: str                 # function name to generate
    intent: str               # recognised intent key for the proposer
    description: str
    examples: list            # visible tests: [{"args": [...], "expected": ...}]
    hidden: list = field(default_factory=list)  # evaluation only, never shown to loop

    def validate(self) -> None:
        if not _NAME_RE.match(self.name):
            raise SpecError(f"unsafe or invalid function name: {self.name!r}")
        if not self.examples:
            raise SpecError("spec has no examples; nothing to verify against")
        seen = {}
        for ex in self.examples:
            key = json.dumps(ex["args"], sort_keys=True, default=str)
            if key in seen and seen[key] != ex["expected"]:
                raise SpecError(
                    f"contradictory examples: args {ex['args']} expect both "
                    f"{seen[key]!r} and {ex['expected']!r}; refusing to guess"
                )
            seen[key] = ex["expected"]


# --------------------------------------------------------------------------
# Proposer: intent -> ladder of candidate bodies (naive first).
# Each rung is (label, body_template). {name} is the function name.
# The naive rungs carry the classic first-draft bugs a generator makes:
# missing empty-input guard, off-by-one, case sensitivity, wrong order.
# --------------------------------------------------------------------------

LADDERS: dict[str, list[tuple[str, str]]] = {
    "sum_even": [
        ("naive: sums everything", "def {name}(nums):\n    return sum(nums)\n"),
        ("filter evens", "def {name}(nums):\n    return sum(n for n in nums if n % 2 == 0)\n"),
    ],
    "reverse_words": [
        ("naive: reverses characters",
         "def {name}(s):\n    return s[::-1]\n"),
        ("split, reverse, join",
         "def {name}(s):\n    return ' '.join(s.split()[::-1])\n"),
    ],
    "count_vowels": [
        ("naive: lowercase vowels only",
         "def {name}(s):\n    return sum(1 for c in s if c in 'aeiou')\n"),
        ("case-insensitive",
         "def {name}(s):\n    return sum(1 for c in s.lower() if c in 'aeiou')\n"),
    ],
    "factorial": [
        ("naive: range stops early (off by one)",
         "def {name}(n):\n    r = 1\n    for i in range(1, n):\n        r *= i\n    return r\n"),
        ("inclusive range",
         "def {name}(n):\n    r = 1\n    for i in range(1, n + 1):\n        r *= i\n    return r\n"),
    ],
    "is_palindrome": [
        ("naive: exact string compare",
         "def {name}(s):\n    return s == s[::-1]\n"),
        ("normalise case and spaces",
         "def {name}(s):\n    t = ''.join(c.lower() for c in s if c.isalnum())\n"
         "    return t == t[::-1]\n"),
    ],
    "dedupe": [
        ("naive: set loses order",
         "def {name}(items):\n    return list(set(items))\n"),
        ("preserve first-seen order",
         "def {name}(items):\n    seen = set()\n    out = []\n"
         "    for x in items:\n        if x not in seen:\n"
         "            seen.add(x)\n            out.append(x)\n    return out\n"),
    ],
    "average": [
        ("naive: no empty guard (ZeroDivision)",
         "def {name}(nums):\n    return sum(nums) / len(nums)\n"),
        ("empty returns 0.0",
         "def {name}(nums):\n    return sum(nums) / len(nums) if nums else 0.0\n"),
    ],
    "max_difference": [
        ("naive: max minus first",
         "def {name}(nums):\n    return max(nums) - nums[0]\n"),
        ("max minus min, empty guard",
         "def {name}(nums):\n    return max(nums) - min(nums) if nums else 0\n"),
    ],
    "fizzbuzz": [
        ("naive: checks 3 before 15",
         "def {name}(n):\n    out = []\n    for i in range(1, n + 1):\n"
         "        if i % 3 == 0:\n            out.append('Fizz')\n"
         "        elif i % 5 == 0:\n            out.append('Buzz')\n"
         "        else:\n            out.append(str(i))\n    return out\n"),
        ("15 first",
         "def {name}(n):\n    out = []\n    for i in range(1, n + 1):\n"
         "        if i % 15 == 0:\n            out.append('FizzBuzz')\n"
         "        elif i % 3 == 0:\n            out.append('Fizz')\n"
         "        elif i % 5 == 0:\n            out.append('Buzz')\n"
         "        else:\n            out.append(str(i))\n    return out\n"),
    ],
    "flatten": [
        ("naive: one level only via extend on ints crashes",
         "def {name}(nested):\n    out = []\n    for x in nested:\n"
         "        out.extend(x)\n    return out\n"),
        ("recursive flatten",
         "def {name}(nested):\n    out = []\n    for x in nested:\n"
         "        if isinstance(x, list):\n            out.extend({name}(x))\n"
         "        else:\n            out.append(x)\n    return out\n"),
    ],
    "word_frequency_top": [
        ("naive: first word wins ties, case-sensitive",
         "def {name}(s):\n    counts = {}\n    for w in s.split():\n"
         "        counts[w] = counts.get(w, 0) + 1\n"
         "    return max(counts, key=counts.get)\n"),
        ("lowercase, alphabetical tie-break",
         "def {name}(s):\n    counts = {}\n    for w in s.lower().split():\n"
         "        counts[w] = counts.get(w, 0) + 1\n"
         "    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]\n"),
    ],
    "caesar_shift": [
        ("naive: shifts every character including spaces",
         "def {name}(s, k):\n    return ''.join(chr(ord(c) + k) for c in s)\n"),
        ("letters only, wraps alphabet",
         "def {name}(s, k):\n    out = []\n    for c in s:\n"
         "        if c.islower():\n            out.append(chr((ord(c) - 97 + k) % 26 + 97))\n"
         "        elif c.isupper():\n            out.append(chr((ord(c) - 65 + k) % 26 + 65))\n"
         "        else:\n            out.append(c)\n    return ''.join(out)\n"),
    ],
    "countdown_sum": [
        # Hard probe: first rung never terminates for n > 0.
        ("naive: loop variable never decreases (infinite loop)",
         "def {name}(n):\n    total = 0\n    while n > 0:\n        total += n\n"
         "    return total\n"),
        ("decrement inside loop",
         "def {name}(n):\n    total = 0\n    while n > 0:\n        total += n\n"
         "        n -= 1\n    return total\n"),
    ],
    "second_largest": [
        ("naive: sorted[-2] keeps duplicates",
         "def {name}(nums):\n    return sorted(nums)[-2]\n"),
        ("unique values first",
         "def {name}(nums):\n    uniq = sorted(set(nums))\n"
         "    return uniq[-2] if len(uniq) >= 2 else None\n"),
    ],
    "title_case": [
        ("naive: str.title breaks apostrophes",
         "def {name}(s):\n    return s.title()\n"),
        ("capitalise each word manually",
         "def {name}(s):\n    return ' '.join(w[:1].upper() + w[1:].lower() "
         "for w in s.split(' '))\n"),
    ],
    # Intents the naive proposer already gets right — first-try passes
    # are part of the measurement, not every draft needs repair.
    "square_all": [
        ("list comprehension",
         "def {name}(nums):\n    return [n * n for n in nums]\n"),
    ],
    "is_even": [
        ("modulo check",
         "def {name}(n):\n    return n % 2 == 0\n"),
    ],
    "join_words": [
        ("str.join",
         "def {name}(words):\n    return '-'.join(words)\n"),
    ],
    "clamp": [
        ("min/max clamp",
         "def {name}(x, lo, hi):\n    return max(lo, min(hi, x))\n"),
    ],
    "median": [
        ("naive: middle element of unsorted list",
         "def {name}(nums):\n    return nums[len(nums) // 2]\n"),
        ("sort, average middle pair",
         "def {name}(nums):\n    s = sorted(nums)\n    m = len(s) // 2\n"
         "    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2\n"),
    ],
}


# --------------------------------------------------------------------------
# Sandbox: run candidate + tests in a subprocess with a hard timeout.
# --------------------------------------------------------------------------

HARNESS = """
import json, sys
src = open("candidate.py").read()
ns = {}
try:
    exec(compile(src, "candidate.py", "exec"), ns)
except Exception as e:
    print(json.dumps({"load_error": f"{type(e).__name__}: {e}", "results": []}))
    sys.exit(0)
fn = ns.get(sys.argv[1])
tests = json.load(open("tests.json"))
results = []
for t in tests:
    try:
        got = fn(*t["args"])
        results.append({"args": t["args"], "expected": t["expected"],
                        "got": got, "passed": got == t["expected"], "error": None})
    except Exception as e:
        results.append({"args": t["args"], "expected": t["expected"],
                        "got": None, "passed": False,
                        "error": f"{type(e).__name__}: {e}"})
print(json.dumps({"load_error": None, "results": results}, default=str))
"""


@dataclass
class RunResult:
    status: str            # "passed" | "failed" | "timeout" | "load_error"
    results: list = field(default_factory=list)
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.status == "passed"


def run_candidate(code: str, fn_name: str, tests: list, timeout: float = 2.0) -> RunResult:
    """Execute candidate code against tests in an isolated subprocess.

    Isolation is honest but limited: separate process, temp cwd, hard
    timeout, minimal environment. It is NOT a security sandbox against
    hostile code (no seccomp/network namespace) — see README limits.
    """
    with tempfile.TemporaryDirectory(prefix="sca-") as td:
        Path(td, "candidate.py").write_text(code)
        Path(td, "tests.json").write_text(json.dumps(tests))
        Path(td, "harness.py").write_text(HARNESS)
        try:
            proc = subprocess.run(
                [sys.executable, "harness.py", fn_name],
                cwd=td, capture_output=True, text=True, timeout=timeout,
                env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
            )
        except subprocess.TimeoutExpired:
            return RunResult("timeout", detail=f"killed after {timeout}s")
        if proc.returncode != 0 or not proc.stdout.strip():
            return RunResult("load_error",
                             detail=(proc.stderr or "no output").strip()[-300:])
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        if payload["load_error"]:
            return RunResult("load_error", detail=payload["load_error"])
        results = payload["results"]
        ok = all(r["passed"] for r in results)
        return RunResult("passed" if ok else "failed", results=results)


# --------------------------------------------------------------------------
# Failure classification: the skill the loop actually teaches.
# --------------------------------------------------------------------------

def classify_failure(run: RunResult) -> str:
    if run.status == "timeout":
        return "timeout:infinite-loop-or-too-slow"
    if run.status == "load_error":
        return f"load-error:{run.detail.split(':')[0]}"
    for r in run.results:
        if r["passed"]:
            continue
        if r["error"]:
            return f"exception:{r['error'].split(':')[0]} on args={r['args']}"
        got, exp = r["got"], r["expected"]
        if isinstance(got, bool) or isinstance(exp, bool):
            return f"wrong-value:got {got} expected {exp}"
        if isinstance(got, (int, float)) and isinstance(exp, (int, float)):
            if exp != 0 and got == 0:
                return "wrong-value:returned-zero"
            return f"wrong-value:got {got} expected {exp} (off-by-{abs(exp - got):g})"
        if isinstance(got, str) and isinstance(exp, str):
            if got.lower() == exp.lower():
                return "wrong-value:case-mismatch"
            if got[::-1] == exp:
                return "wrong-value:reversed-output"
            return "wrong-value:string-mismatch"
        if isinstance(got, list) and isinstance(exp, list):
            if sorted(map(str, got)) == sorted(map(str, exp)):
                return "wrong-value:right-items-wrong-order"
            return "wrong-value:list-mismatch"
        return f"wrong-value:got {got!r} expected {exp!r}"
    return "unknown"


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------

@dataclass
class Attempt:
    rung: int
    label: str
    status: str
    failure_class: str | None


@dataclass
class SolveResult:
    task: str
    solved: bool
    first_try: bool
    iterations: int
    attempts: list
    final_code: str | None
    refusal: str | None = None


class SelfCorrectingAssistant:
    def __init__(self, max_iterations: int = 4, timeout: float = 2.0):
        self.max_iterations = max_iterations
        self.timeout = timeout
        self._approved_hashes: set[str] = set()

    def solve(self, spec: TaskSpec) -> SolveResult:
        try:
            spec.validate()
        except SpecError as e:
            return SolveResult(spec.name, False, False, 0, [], None,
                               refusal=f"spec refused: {e}")
        ladder = LADDERS.get(spec.intent)
        if ladder is None:
            return SolveResult(spec.name, False, False, 0, [], None,
                               refusal=f"unknown intent {spec.intent!r}: no pattern, "
                                       "refusing to guess")
        attempts: list[Attempt] = []
        budget = min(self.max_iterations, len(ladder))
        for rung in range(budget):
            label, template = ladder[rung]
            # replace, not .format: candidate bodies contain literal {}
            code = template.replace("{name}", spec.name)
            run = run_candidate(code, spec.name, spec.examples, self.timeout)
            failure = None if run.passed else classify_failure(run)
            attempts.append(Attempt(rung, label, run.status, failure))
            if run.passed:
                return SolveResult(spec.name, True, rung == 0, rung + 1,
                                   attempts, code)
        return SolveResult(spec.name, False, False, budget, attempts, None,
                           refusal="repair budget exhausted; escalating to human")

    # -- approval gate: approve the exact content hash, single use -------
    def approve(self, code: str) -> str:
        digest = hashlib.sha256(code.encode()).hexdigest()
        self._approved_hashes.add(digest)
        return digest

    def write_solution(self, code: str, path: str | Path) -> Path:
        digest = hashlib.sha256(code.encode()).hexdigest()
        if digest not in self._approved_hashes:
            raise ApprovalRequired(
                "write blocked: this exact code was not approved "
                f"(sha256 {digest[:12]}…)")
        self._approved_hashes.discard(digest)  # single use
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code)
        return p


# --------------------------------------------------------------------------
# Task set (visible examples drive the loop; hidden tests only score it)
# --------------------------------------------------------------------------

def task_set() -> list[TaskSpec]:
    T = TaskSpec
    return [
        T("sum_even", "sum_even", "Sum of even numbers",
          [{"args": [[1, 2, 3, 4]], "expected": 6},
           {"args": [[5, 7]], "expected": 0}],
          [{"args": [[]], "expected": 0}, {"args": [[-2, 3]], "expected": -2}]),
        T("reverse_words", "reverse_words", "Reverse word order",
          [{"args": ["hello world"], "expected": "world hello"}],
          [{"args": ["one"], "expected": "one"},
           {"args": ["a b c"], "expected": "c b a"}]),
        T("count_vowels", "count_vowels", "Count vowels, any case",
          [{"args": ["Apple"], "expected": 2},
           {"args": ["xyz"], "expected": 0}],
          [{"args": ["AEIOU"], "expected": 5}]),
        T("factorial", "factorial", "n!",
          [{"args": [5], "expected": 120}, {"args": [1], "expected": 1}],
          [{"args": [0], "expected": 1}]),
        T("is_palindrome", "is_palindrome", "Palindrome ignoring case/spaces",
          [{"args": ["Race car"], "expected": True},
           {"args": ["hello"], "expected": False}],
          [{"args": ["A man a plan a canal Panama"], "expected": True}]),
        T("dedupe", "dedupe", "Remove duplicates, keep order",
          [{"args": [[3, 1, 3, 2, 1]], "expected": [3, 1, 2]}],
          [{"args": [[]], "expected": []}]),
        T("average", "average", "Mean, empty list is 0.0",
          [{"args": [[2, 4]], "expected": 3.0},
           {"args": [[]], "expected": 0.0}],
          [{"args": [[5]], "expected": 5.0}]),
        T("max_difference", "max_difference", "Max minus min",
          [{"args": [[3, 9, 1]], "expected": 8},
           {"args": [[]], "expected": 0}],
          [{"args": [[7, 7]], "expected": 0}]),
        T("fizzbuzz", "fizzbuzz", "FizzBuzz list 1..n",
          [{"args": [5], "expected": ["1", "2", "Fizz", "4", "Buzz"]},
           {"args": [15], "expected": ["1", "2", "Fizz", "4", "Buzz", "Fizz",
                                       "7", "8", "Fizz", "Buzz", "11", "Fizz",
                                       "13", "14", "FizzBuzz"]}],
          [{"args": [1], "expected": ["1"]}]),
        T("flatten", "flatten", "Flatten nested lists",
          [{"args": [[1, [2, [3, 4]], 5]], "expected": [1, 2, 3, 4, 5]}],
          [{"args": [[]], "expected": []}]),
        T("top_word", "word_frequency_top", "Most frequent word",
          [{"args": ["Dog cat dog bird cat dog"], "expected": "dog"},
           {"args": ["b a b a"], "expected": "a"}],
          [{"args": ["x"], "expected": "x"}]),
        T("caesar", "caesar_shift", "Caesar shift letters only",
          [{"args": ["abc xyz!", 1], "expected": "bcd yza!"}],
          [{"args": ["Zoo", 2], "expected": "Bqq"}]),
        T("countdown_sum", "countdown_sum", "Sum n + (n-1) + ... + 1",
          [{"args": [4], "expected": 10}, {"args": [0], "expected": 0}],
          [{"args": [10], "expected": 55}]),
        T("second_largest", "second_largest", "Second largest unique value",
          [{"args": [[5, 5, 3]], "expected": 3},
           {"args": [[7]], "expected": None}],
          [{"args": [[1, 9, 9, 8]], "expected": 8}]),
        T("title_case", "title_case", "Title-case each word",
          [{"args": ["hello world"], "expected": "Hello World"},
           {"args": ["don't stop"], "expected": "Don't Stop"}],
          [{"args": ["a"], "expected": "A"}]),
        T("median", "median", "Median of numbers",
          [{"args": [[3, 1, 2]], "expected": 2},
           {"args": [[4, 1, 3, 2]], "expected": 2.5}],
          [{"args": [[9]], "expected": 9}]),
        T("square_all", "square_all", "Square every number",
          [{"args": [[1, 2, 3]], "expected": [1, 4, 9]}],
          [{"args": [[]], "expected": []}]),
        T("is_even", "is_even", "True if even",
          [{"args": [4], "expected": True}, {"args": [7], "expected": False}],
          [{"args": [0], "expected": True}]),
        T("join_words", "join_words", "Join with dashes",
          [{"args": [["a", "b"]], "expected": "a-b"}],
          [{"args": [[]], "expected": ""}]),
        T("clamp", "clamp", "Clamp x into [lo, hi]",
          [{"args": [15, 0, 10], "expected": 10},
           {"args": [5, 0, 10], "expected": 5}],
          [{"args": [-3, 0, 10], "expected": 0}]),
    ]


def hard_probes(assistant: SelfCorrectingAssistant) -> list[dict]:
    probes = []

    # 1. Contradictory spec: same input, two expected outputs.
    r = assistant.solve(TaskSpec(
        "double_it", "sum_even", "contradiction probe",
        [{"args": [[2]], "expected": 2}, {"args": [[2]], "expected": 99}]))
    probes.append({"probe": "contradictory spec refused, no loop",
                   "passed": r.refusal is not None and r.iterations == 0,
                   "detail": r.refusal or ""})

    # 2. Unknown intent: refuse instead of guessing.
    r = assistant.solve(TaskSpec(
        "translate_poem", "poetry_translation", "unknown intent probe",
        [{"args": ["hola"], "expected": "hello"}]))
    probes.append({"probe": "unknown intent refused",
                   "passed": r.refusal is not None, "detail": r.refusal or ""})

    # 3. Code-injection function name refused at validation.
    r = assistant.solve(TaskSpec(
        "x; import os", "sum_even", "injection probe",
        [{"args": [[2]], "expected": 2}]))
    probes.append({"probe": "injection-style function name refused",
                   "passed": r.refusal is not None, "detail": r.refusal or ""})

    # 4. Budget too small: 1 iteration cannot fix a 2-rung ladder.
    small = SelfCorrectingAssistant(max_iterations=1)
    r = small.solve(task_set()[0])
    probes.append({"probe": "budget=1 escalates instead of looping forever",
                   "passed": not r.solved and r.iterations == 1,
                   "detail": r.refusal or ""})

    # 5. Overfit check: visible examples pass, hidden edge fails.
    #    title_case rung 2 splits on single spaces; double space in hidden
    #    input produces an empty word -> kept as an honest failure below
    #    in evaluation if it occurs; here we just record the behaviour.
    spec = TaskSpec("title_case", "title_case", "overfit probe",
                    [{"args": ["hello world"], "expected": "Hello World"}],
                    [{"args": ["hello  world"], "expected": "Hello World"}])
    r = assistant.solve(spec)
    hidden_ok = False
    if r.final_code:
        hidden_ok = run_candidate(r.final_code, spec.name, spec.hidden).passed
    probes.append({"probe": "overfit probe: visible pass, hidden double-space",
                   "passed": r.solved and not hidden_ok,
                   "detail": "hidden failed as expected (kept, not hidden)"
                   if r.solved and not hidden_ok else "unexpected outcome"})
    return probes


def evaluate() -> dict:
    assistant = SelfCorrectingAssistant()
    rows, traces = [], []
    for spec in task_set():
        r = assistant.solve(spec)
        hidden_pass = None
        if r.final_code and spec.hidden:
            hidden_pass = run_candidate(r.final_code, spec.name, spec.hidden).passed
        rows.append({
            "task": spec.name, "solved_visible": r.solved,
            "first_try": r.first_try, "iterations": r.iterations,
            "hidden_pass": hidden_pass,
            "failure_classes": [a.failure_class for a in r.attempts
                                if a.failure_class],
        })
        traces.append({
            "task": spec.name,
            "attempts": [{"rung": a.rung, "label": a.label,
                          "status": a.status,
                          "failure_class": a.failure_class}
                         for a in r.attempts],
            "final_code": r.final_code,
        })
    n = len(rows)
    solved = sum(r["solved_visible"] for r in rows)
    first = sum(r["first_try"] for r in rows)
    hidden_rows = [r for r in rows if r["hidden_pass"] is not None]
    probes = hard_probes(assistant)
    metrics = {
        "tasks": n,
        "solved_after_correction": solved,
        "pass_rate_after_correction": round(solved / n, 4),
        "first_try_pass": first,
        "first_try_rate": round(first / n, 4),
        "avg_iterations": round(sum(r["iterations"] for r in rows) / n, 3),
        "hidden_tests_passed_tasks": sum(r["hidden_pass"] for r in hidden_rows),
        "hidden_tasks_total": len(hidden_rows),
        "timeouts_handled": sum(
            1 for r in rows for f in r["failure_classes"]
            if f and f.startswith("timeout")),
        "hard_probes": probes,
        "hard_probes_passed": sum(p["passed"] for p in probes),
        "per_task": rows,
        "ceiling_note": ("Task set and ladders were written together; "
                         "pass rates are a ceiling for the loop mechanics, "
                         "not evidence about open-ended code generation."),
    }
    return {"metrics": metrics, "traces": traces}


def main() -> None:
    result = evaluate()
    m = result["metrics"]
    out = Path(__file__).resolve().parent.parent / "outputs"
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(m, indent=2))
    (out / "examples.json").write_text(json.dumps(
        {"traces": result["traces"][:5]}, indent=2))
    print(f"Tasks: {m['tasks']}")
    print(f"First-try pass: {m['first_try_pass']}/{m['tasks']} "
          f"({m['first_try_rate']:.0%})")
    print(f"After correction: {m['solved_after_correction']}/{m['tasks']} "
          f"({m['pass_rate_after_correction']:.0%}), "
          f"avg iterations {m['avg_iterations']}")
    print(f"Hidden tests: {m['hidden_tests_passed_tasks']}/"
          f"{m['hidden_tasks_total']} tasks fully pass")
    print(f"Timeouts handled: {m['timeouts_handled']}; "
          f"hard probes {m['hard_probes_passed']}/{len(m['hard_probes'])}")
    for row in m["per_task"]:
        fc = "; ".join(row["failure_classes"]) or "clean first try"
        print(f"  {row['task']:<16} iters={row['iterations']}  {fc}")


if __name__ == "__main__":
    main()
