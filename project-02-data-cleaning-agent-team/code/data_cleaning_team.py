#!/usr/bin/env python3
"""Project 2 - Data Cleaning Agent Team (Unwrapping AI learning series).

Four deterministic agents, Python standard library only, no language model:
  Profiler  -> column stats, inferred types, null rates
  Detector  -> issue list (missing, duplicates, bad formats, outliers...)
  Planner   -> repair proposals with confidence; NOTHING is written yet
  Cleaner   -> applies only approved proposals (approval gate)
  Validator -> re-profiles, quality score before/after
  Reporter  -> human-readable before/after summary

The demo builds a synthetic clean dataset, injects known errors (ground
truth), and measures detection precision/recall, repair accuracy, false
repairs, and correct escalation of ambiguous cases to a human.
"""
import csv, json, re, statistics
from collections import Counter
from copy import deepcopy
from datetime import date
from pathlib import Path

FIELDS = ["customer_id", "name", "email", "city", "segment", "signup_date", "order_amount"]
CITIES = {"Mumbai", "Delhi", "Bengaluru", "Pune", "Chennai", "Hyderabad"}
SEGMENTS = {"Retail", "SMB", "Enterprise"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
KNOWN_DOMAINS = {"gmail.com", "yahoo.in", "outlook.com", "company.in"}
TODAY = date(2026, 12, 27)


class ApprovalRequired(Exception):
    pass


# ---------- synthetic data with ground truth ----------
def clean_dataset(n=120):
    first = ["Aarav", "Meera", "Rohan", "Priya", "Kabir", "Ananya", "Vikram", "Sana"]
    last = ["Sharma", "Iyer", "Patel", "Nair", "Singh", "Rao", "Khan", "Das"]
    rows = []
    for i in range(n):
        name = f"{first[i % 8]} {last[(i // 8) % 8]}"
        rows.append({
            "customer_id": f"C{1000+i}",
            "name": name,
            "email": f"{name.lower().replace(' ', '.')}{i}@gmail.com",
            "city": sorted(CITIES)[i % 6],
            "segment": sorted(SEGMENTS)[i % 3],
            "signup_date": f"2025-{(i % 12)+1:02d}-{(i % 27)+1:02d}",
            "order_amount": str(500 + (i * 137) % 20000),
        })
    return rows


def inject_errors(rows):
    """Return (messy_rows, ground_truth) where ground_truth lists injected
    errors as dicts with row index, field, kind, original value."""
    messy = deepcopy(rows)
    truth = []

    def hit(idx, field, kind, new):
        truth.append({"row": idx, "field": field, "kind": kind, "original": messy[idx][field]})
        messy[idx][field] = new

    for i in range(0, 120, 17):  # missing email
        hit(i, "email", "missing", "")
    for i in range(3, 120, 19):  # invalid email format
        hit(i, "email", "invalid_email", messy[i]["email"].replace("@", " at "))
    for i in range(5, 120, 23):  # whitespace + case in city
        hit(i, "city", "inconsistent_city", "  " + messy[i]["city"].lower() + " ")
    for i in range(7, 120, 29):  # unknown city typo
        hit(i, "city", "unknown_city", "Mumbi")
    for i in range(2, 120, 13):  # segment case
        hit(i, "segment", "inconsistent_segment", messy[i]["segment"].lower())
    for i in range(4, 120, 21):  # date in DD/MM/YYYY
        y, m, d = messy[i]["signup_date"].split("-")
        hit(i, "signup_date", "date_format", f"{d}/{m}/{y}")
    for i in range(6, 120, 31):  # future date
        hit(i, "signup_date", "future_date", "2027-06-15")
    for i in range(8, 120, 27):  # currency + commas in amount
        hit(i, "order_amount", "amount_format", "Rs " + f"{int(messy[i]['order_amount']):,}")
    for i in range(9, 120, 37):  # negative amount
        hit(i, "order_amount", "negative_amount", "-" + messy[i]["order_amount"])
    for i in range(11, 120, 41):  # missing name
        hit(i, "name", "missing", "")
    # duplicate rows (whole-row copies appended)
    for src in (10, 40, 70):
        messy.append(deepcopy(messy[src]))
        truth.append({"row": len(messy) - 1, "field": "customer_id",
                      "kind": "duplicate_row", "original": None})
    # subtle errors a rule detector plausibly misses (kept honest)
    hit(15, "order_amount", "digit_transposition", "9050")   # was plausible value
    hit(25, "city", "wrong_but_valid_city", "Pune")          # valid city, wrong one
    hit(35, "email", "domain_typo", messy[35]["email"].replace("gmail.com", "gmial.com"))
    return messy, truth


# ---------- Agent 1: Profiler ----------
class Profiler:
    def profile(self, rows):
        cols = {}
        for f in FIELDS:
            vals = [r.get(f, "") for r in rows]
            non_null = [v for v in vals if str(v).strip()]
            numeric = sum(1 for v in non_null if _is_number(v))
            cols[f] = {
                "rows": len(vals), "nulls": len(vals) - len(non_null),
                "null_rate": round((len(vals) - len(non_null)) / max(len(vals), 1), 4),
                "distinct": len(set(vals)),
                "inferred_type": "numeric" if non_null and numeric == len(non_null) else "text",
            }
        return {"row_count": len(rows), "columns": cols}


def _is_number(v):
    try:
        float(str(v).replace(",", "").replace("Rs", "").strip())
        return True
    except ValueError:
        return False


# ---------- Agent 2: Detector ----------
class Detector:
    def detect(self, rows):
        issues = []
        seen_ids = {}
        amounts = [float(r["order_amount"]) for r in rows
                   if re.fullmatch(r"-?\d+(\.\d+)?", str(r["order_amount"]).strip())]
        med = statistics.median(amounts) if amounts else 0
        for idx, r in enumerate(rows):
            cid = r["customer_id"]
            if cid in seen_ids:
                issues.append(_issue(idx, "customer_id", "duplicate_row",
                                     f"duplicate of row {seen_ids[cid]}", "high"))
            else:
                seen_ids[cid] = idx
            for f in FIELDS:
                if not str(r.get(f, "")).strip():
                    issues.append(_issue(idx, f, "missing", "empty value", "high"))
            email = r["email"].strip()
            if email and not EMAIL_RE.match(email):
                issues.append(_issue(idx, "email", "invalid_email", email, "high"))
            elif email and email.split("@")[-1].lower() not in KNOWN_DOMAINS:
                issues.append(_issue(idx, "email", "suspicious_domain", email, "medium"))
            city = r["city"]
            if city.strip() and city.strip().title() in CITIES and city != city.strip().title():
                issues.append(_issue(idx, "city", "inconsistent_city", repr(city), "low"))
            elif city.strip() and city.strip().title() not in CITIES:
                issues.append(_issue(idx, "city", "unknown_city", city, "medium"))
            seg = r["segment"]
            canon = {"retail": "Retail", "smb": "SMB", "enterprise": "Enterprise"}
            if seg.strip() and seg.strip().lower() in canon and seg != canon[seg.strip().lower()]:
                issues.append(_issue(idx, "segment", "inconsistent_segment", repr(seg), "low"))
            d = r["signup_date"].strip()
            if d and re.fullmatch(r"\d{2}/\d{2}/\d{4}", d):
                issues.append(_issue(idx, "signup_date", "date_format", d, "low"))
            elif d and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                try:
                    y, m, dd = map(int, d.split("-"))
                    if date(y, m, dd) > TODAY:
                        issues.append(_issue(idx, "signup_date", "future_date", d, "medium"))
                except ValueError:
                    issues.append(_issue(idx, "signup_date", "invalid_date", d, "high"))
            amt = str(r["order_amount"]).strip()
            if amt and not re.fullmatch(r"-?\d+(\.\d+)?", amt):
                issues.append(_issue(idx, "order_amount", "amount_format", amt, "low"))
            elif amt and float(amt) < 0:
                issues.append(_issue(idx, "order_amount", "negative_amount", amt, "high"))
            elif amt and med and float(amt) > 20 * med:
                issues.append(_issue(idx, "order_amount", "outlier_amount", amt, "medium"))
        return issues


def _issue(row, field, kind, detail, severity):
    return {"row": row, "field": field, "kind": kind, "detail": detail, "severity": severity}


# ---------- Agent 3: Repair planner (proposes, never writes) ----------
class RepairPlanner:
    """Each proposal: action fix|escalate, new value, confidence.
    Ambiguous/unrecoverable issues are escalated to a human, not guessed."""
    def plan(self, rows, issues):
        proposals = []
        for iss in issues:
            idx, f, kind = iss["row"], iss["field"], iss["kind"]
            cur = rows[idx][f]
            p = {"row": idx, "field": f, "kind": kind, "current": cur,
                 "action": "escalate", "proposed": None, "confidence": 0.0,
                 "reason": "needs human decision"}
            if kind == "inconsistent_city":
                p.update(action="fix", proposed=cur.strip().title(), confidence=0.99,
                         reason="trim + title-case to known city")
            elif kind == "inconsistent_segment":
                canon = {"retail": "Retail", "smb": "SMB", "enterprise": "Enterprise"}
                p.update(action="fix", proposed=canon[cur.strip().lower()], confidence=0.99,
                         reason="canonical case for known segment")
            elif kind == "date_format":
                d, m, y = cur.strip().split("/")
                # Ambiguous when day<=12: could be MM/DD. Escalate those.
                if int(d) > 12:
                    p.update(action="fix", proposed=f"{y}-{m}-{d}", confidence=0.95,
                             reason="DD/MM/YYYY unambiguous (day>12)")
                else:
                    p["reason"] = "ambiguous date: DD/MM or MM/DD?"
            elif kind == "amount_format":
                cleaned = cur.replace("Rs", "").replace(",", "").strip()
                if re.fullmatch(r"-?\d+(\.\d+)?", cleaned):
                    p.update(action="fix", proposed=cleaned, confidence=0.98,
                             reason="strip currency symbol and commas")
            elif kind == "invalid_email":
                fixed = cur.replace(" at ", "@").strip()
                if EMAIL_RE.match(fixed):
                    p.update(action="fix", proposed=fixed, confidence=0.9,
                             reason="' at ' -> '@' yields valid email")
            elif kind == "duplicate_row":
                p.update(action="fix", proposed="__DROP_ROW__", confidence=0.97,
                         reason="exact duplicate customer_id")
            elif kind == "suspicious_domain":
                p["reason"] = "unknown email domain: typo or real company domain?"
            elif kind == "unknown_city":
                p["reason"] = "city not in known list: typo or new city?"
            elif kind == "negative_amount":
                p["reason"] = "negative amount: refund or sign error?"
            elif kind == "future_date":
                p["reason"] = "future signup date: typo year or pre-registration?"
            elif kind == "missing":
                p["reason"] = "missing value cannot be invented"
            elif kind == "outlier_amount":
                p["reason"] = "extreme amount: data error or genuine large order?"
            proposals.append(p)
        return proposals


# ---------- Agent 4: Cleaner (approval gate) ----------
class Cleaner:
    def apply(self, rows, proposals, approved_ids=None, approve_all_fixes=False):
        """Apply only approved fix proposals. Without approval, raises and
        changes nothing - the approval gate is the product, not a formality."""
        fixes = [p for p in proposals if p["action"] == "fix"]
        if approve_all_fixes:
            approved = fixes
        elif approved_ids is not None:
            approved = [fixes[i] for i in approved_ids]
        else:
            raise ApprovalRequired(
                f"{len(fixes)} fixes proposed; none applied without approval")
        out = deepcopy(rows)
        drop = set()
        for p in approved:
            if p["proposed"] == "__DROP_ROW__":
                drop.add(p["row"])
            else:
                out[p["row"]][p["field"]] = p["proposed"]
        return [r for i, r in enumerate(out) if i not in drop], len(approved)


# ---------- Agent 5: Validator + Reporter ----------
def quality_score(rows, issues):
    """100 minus severity-weighted issues per 100 cells, floored at 0."""
    weights = {"high": 3, "medium": 2, "low": 1}
    penalty = sum(weights[i["severity"]] for i in issues)
    cells = max(len(rows) * len(FIELDS), 1)
    return round(max(0.0, 100 - penalty / cells * 100), 2)


class Reporter:
    def report(self, before_rows, after_rows, issues_before, issues_after, proposals):
        fixes = [p for p in proposals if p["action"] == "fix"]
        esc = [p for p in proposals if p["action"] == "escalate"]
        return {
            "rows_before": len(before_rows), "rows_after": len(after_rows),
            "issues_before": len(issues_before), "issues_after": len(issues_after),
            "quality_before": quality_score(before_rows, issues_before),
            "quality_after": quality_score(after_rows, issues_after),
            "fixes_proposed": len(fixes), "escalated_to_human": len(esc),
            "issue_kinds_before": dict(Counter(i["kind"] for i in issues_before)),
            "issue_kinds_after": dict(Counter(i["kind"] for i in issues_after)),
        }


def write_cleaned(rows, path, approved=False):
    if not approved:
        raise ApprovalRequired("refusing to write cleaned file without approval")
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader(); w.writerows(rows)


# ---------- evaluation against ground truth ----------
def evaluate():
    clean = clean_dataset()
    messy, truth = inject_errors(clean)
    profiler, detector, planner = Profiler(), Detector(), RepairPlanner()
    cleaner, reporter = Cleaner(), Reporter()

    profile = profiler.profile(messy)
    issues = detector.detect(messy)
    proposals = planner.plan(messy, issues)

    truth_keys = {(t["row"], t["field"]) for t in truth}
    detected_keys = {(i["row"], i["field"]) for i in issues}
    tp = len(truth_keys & detected_keys)
    precision = tp / len(detected_keys) if detected_keys else 0
    recall = tp / len(truth_keys) if truth_keys else 0

    cleaned, applied = cleaner.apply(messy, proposals, approve_all_fixes=True)
    issues_after = detector.detect(cleaned)
    rep = reporter.report(messy, cleaned, issues, issues_after, proposals)

    # repair accuracy: injected cells restored to original (fixes only)
    restored = attempted = 0
    truth_by_key = {(t["row"], t["field"]): t for t in truth}
    for p in proposals:
        if p["action"] != "fix" or p["proposed"] == "__DROP_ROW__":
            continue
        attempted += 1
        t = truth_by_key.get((p["row"], p["field"]))
        if t and p["proposed"] == t["original"]:
            restored += 1
    # false repairs: fix proposals on cells that were never corrupted
    false_repairs = sum(1 for p in proposals if p["action"] == "fix"
                        and (p["row"], p["field"]) not in truth_keys)

    # hard probes: ambiguous cases must escalate, not auto-fix
    probes = [
        {"customer_id": "C9001", "name": "Test One", "email": "a@newcorp.io",
         "city": "Mumbai", "segment": "Retail", "signup_date": "2025-01-01",
         "order_amount": "1000"},                                  # unknown domain
        {"customer_id": "C9002", "name": "Test Two", "email": "b@gmail.com",
         "city": "Jaipur", "segment": "Retail", "signup_date": "2025-01-01",
         "order_amount": "1000"},                                  # new valid city
        {"customer_id": "C9003", "name": "Test Three", "email": "c@gmail.com",
         "city": "Pune", "segment": "SMB", "signup_date": "03/04/2025",
         "order_amount": "1000"},                                  # ambiguous date
        {"customer_id": "C9004", "name": "Test Four", "email": "d@gmail.com",
         "city": "Delhi", "segment": "SMB", "signup_date": "2025-01-01",
         "order_amount": "-5000"},                                 # refund?
        {"customer_id": "C9005", "name": "", "email": "e@gmail.com",
         "city": "Delhi", "segment": "SMB", "signup_date": "2025-01-01",
         "order_amount": "1000"},                                  # missing name
        {"customer_id": "C9006", "name": "Test Six", "email": "f@gmail.com",
         "city": "Delhi", "segment": "SMB", "signup_date": "2025-01-01",
         "order_amount": "99999999"},                              # outlier
    ]
    probe_props = planner.plan(probes, detector.detect(probes))
    escalated = sum(1 for p in probe_props if p["action"] == "escalate")
    auto_fixed = sum(1 for p in probe_props if p["action"] == "fix")

    metrics = {
        "dataset": {"clean_rows": len(clean), "messy_rows": len(messy),
                    "injected_errors": len(truth)},
        "detection": {"true_positives": tp, "detected_cells": len(detected_keys),
                      "precision": round(precision, 4), "recall": round(recall, 4)},
        "repair": {"fixes_applied": applied, "cell_fixes_attempted": attempted,
                   "cells_restored_exactly": restored,
                   "repair_accuracy": round(restored / attempted, 4) if attempted else 0,
                   "false_repairs": false_repairs},
        "report": rep,
        "hard_probes": {"probes": len(probes), "escalated_to_human": escalated,
                        "auto_fixed": auto_fixed},
        "profile_null_rates": {k: v["null_rate"] for k, v in profile["columns"].items()},
    }
    examples = {
        "sample_proposals": proposals[:8],
        "sample_escalations": [p for p in proposals if p["action"] == "escalate"][:8],
        "missed_injected_errors": [
            {"row": t["row"], "field": t["field"], "kind": t["kind"]}
            for t in truth if (t["row"], t["field"]) not in detected_keys],
    }
    return metrics, examples, cleaned


def main():
    metrics, examples, cleaned = evaluate()
    out = Path(__file__).resolve().parent.parent / "outputs"
    out.mkdir(exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2))
    (out / "examples.json").write_text(json.dumps(examples, indent=2))
    write_cleaned(cleaned, out / "cleaned_sample.csv", approved=True)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
