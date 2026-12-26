"""Project 3 — EDA Pipeline Agent.

Dataset in, exploratory report out — with every insight tied to a computed
fact and checked before it is written. Python standard library only, no
language model: the pipeline stages (profile -> distributions ->
correlations -> outliers -> leakage -> insights -> claim check ->
approval-gated report write) are the lesson. An LLM could later phrase
the insights, but it would still have to pass the claim checker.

The synthetic dataset has planted patterns (ground truth): a strong
sessions->revenue correlation, a city effect, a skewed spend column,
missing ages, injected revenue outliers, and four leakage/useless
columns. Hard probes the agent is expected to MISS are kept in the
metrics: a U-shaped relationship Pearson cannot see, and a Simpson's
paradox reversal it does not test for.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TARGET = "revenue"


class ApprovalRequired(Exception):
    """Raised when a write is attempted without human approval."""


# ---------------------------------------------------------------- dataset

def build_dataset(n: int = 400, seed: int = 42) -> tuple[list[dict], dict]:
    """Synthetic orders with planted patterns; returns (rows, ground_truth)."""
    rng = random.Random(seed)
    cities = ["Mumbai", "Delhi", "Bengaluru", "Pune", "Jaipur"]
    city_weights = [0.3, 0.25, 0.25, 0.12, 0.08]
    city_multiplier = {"Mumbai": 1.35, "Delhi": 1.1, "Bengaluru": 1.15,
                       "Pune": 1.0, "Jaipur": 0.9}
    channels = ["organic", "paid", "social"]

    rows = []
    for i in range(n):
        city = rng.choices(cities, city_weights)[0]
        channel = rng.choice(channels)
        age = int(min(70, max(18, rng.gauss(35, 10))))
        sessions = max(1, int(rng.gauss(12, 5)))
        if channel == "paid":
            ad_spend = round(math.exp(rng.gauss(6.0, 0.7)), 2)
        else:
            ad_spend = round(math.exp(rng.gauss(3.5, 0.6)), 2)
        revenue = (200 + 45 * sessions + 0.6 * ad_spend) * city_multiplier[city]
        revenue += rng.gauss(0, 120)
        revenue = round(max(50.0, revenue), 2)
        churned = 1 if sessions <= 5 and rng.random() < 0.6 else 0
        # U-shaped satisfaction vs age: Pearson correlation ~ 0 by design.
        satisfaction = round(((age - 35) / 10) ** 2 + rng.gauss(5, 0.8), 2)
        rows.append({
            "customer_id": f"C{1000 + i}",
            "age": None if rng.random() < 0.05 else age,
            "city": city,
            "channel": channel,
            "sessions": sessions,
            "sessions_copy": sessions,                 # duplicate feature
            "ad_spend": ad_spend,
            "discount_pct": round(rng.uniform(0, 30), 1),
            "satisfaction": satisfaction,
            "revenue": revenue,
            "revenue_after_tax": round(revenue * 0.82, 2),  # target leakage
            "currency": "INR",                          # constant
            "promo_flag": 1 if rng.random() < 0.01 else 0,  # near-constant
            "churned": churned,
            "churn_reason": "price" if churned else "",  # post-outcome leakage
        })

    # Injected revenue outliers (ground truth ids).
    outlier_ids = []
    for idx in rng.sample(range(n), 8):
        rows[idx]["revenue"] = round(rows[idx]["revenue"] * 6, 2)
        rows[idx]["revenue_after_tax"] = round(rows[idx]["revenue"] * 0.82, 2)
        outlier_ids.append(rows[idx]["customer_id"])

    ground_truth = {
        "outlier_ids": sorted(outlier_ids),
        "leakage_columns": ["revenue_after_tax", "sessions_copy",
                            "churn_reason"],
        "useless_columns": ["currency", "promo_flag", "customer_id"],
        "patterns": [
            "strong_positive_sessions_revenue",
            "moderate_positive_ad_spend_revenue",
            "mumbai_highest_mean_revenue",
            "ad_spend_right_skewed",
            "age_missing_values",
            "constant_currency",
            "near_constant_promo_flag",
            "duplicate_sessions_copy",
            "leakage_revenue_after_tax",
            "post_outcome_churn_reason",
            "id_customer_id",
            "revenue_outliers_present",
        ],
    }
    return rows, ground_truth


def simpson_probe() -> list[dict]:
    """Discount vs revenue: positive within each channel, negative overall."""
    rows = []
    # paid: high discount, low base revenue; organic: low discount, high base.
    for i in range(60):
        d = 20 + (i % 10)
        rows.append({"channel": "paid", "discount_pct": d,
                     "revenue": 400 + 10 * d})
    for i in range(60):
        d = i % 10
        rows.append({"channel": "organic", "discount_pct": d,
                     "revenue": 900 + 10 * d})
    return rows


# ---------------------------------------------------------------- helpers

def numeric_values(rows, col):
    return [r[col] for r in rows if isinstance(r.get(col), (int, float))]


def pearson(xs, ys):
    pairs = [(x, y) for x, y in zip(xs, ys)
             if isinstance(x, (int, float)) and isinstance(y, (int, float))]
    if len(pairs) < 3:
        return 0.0
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mx, my = statistics.mean(xs), statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in pairs)
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) *
                    sum((y - my) ** 2 for y in ys))
    return num / den if den else 0.0


def skewness(values):
    if len(values) < 3:
        return 0.0
    m = statistics.mean(values)
    sd = statistics.pstdev(values)
    if sd == 0:
        return 0.0
    return sum(((v - m) / sd) ** 3 for v in values) / len(values)


def quantile(sorted_values, q):
    if not sorted_values:
        return 0.0
    pos = q * (len(sorted_values) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return sorted_values[int(pos)]
    return sorted_values[lo] * (hi - pos) + sorted_values[hi] * (pos - lo)


# ---------------------------------------------------------------- pipeline

class Profiler:
    def profile(self, rows):
        cols = list(rows[0].keys())
        profile = {}
        for col in cols:
            values = [r.get(col) for r in rows]
            present = [v for v in values if v not in (None, "")]
            numeric = [v for v in present if isinstance(v, (int, float))]
            kind = "numeric" if len(numeric) == len(present) and present \
                else "categorical"
            entry = {
                "kind": kind,
                "missing": len(values) - len(present),
                "missing_rate": round((len(values) - len(present)) / len(values), 4),
                "unique": len(set(present)),
            }
            if kind == "numeric" and numeric:
                s = sorted(numeric)
                entry.update({
                    "mean": round(statistics.mean(numeric), 2),
                    "median": round(statistics.median(numeric), 2),
                    "std": round(statistics.pstdev(numeric), 2),
                    "min": s[0], "max": s[-1],
                    "q1": round(quantile(s, 0.25), 2),
                    "q3": round(quantile(s, 0.75), 2),
                    "skewness": round(skewness(numeric), 3),
                })
            else:
                entry["top_values"] = Counter(present).most_common(3)
            profile[col] = entry
        return profile


class DistributionAnalyst:
    def analyse(self, profile):
        findings = []
        for col, p in profile.items():
            if p["missing_rate"] > 0.01:
                findings.append({"kind": "missing_values", "column": col,
                                 "rate": p["missing_rate"]})
            if p["unique"] == 1:
                findings.append({"kind": "constant", "column": col})
            elif p["kind"] == "numeric" and p["unique"] == 2:
                findings.append({"kind": "near_constant_candidate", "column": col})
            if p["kind"] == "numeric" and p["unique"] > 2 and abs(p.get("skewness", 0)) > 1:
                findings.append({"kind": "skewed", "column": col,
                                 "skewness": p["skewness"],
                                 "direction": "right" if p["skewness"] > 0 else "left"})
        return findings


class CorrelationAnalyst:
    def analyse(self, rows, profile, target=TARGET, exclude_ids=()):
        # Correlations on an outlier-contaminated target mislead: 8 injected
        # 6x revenue rows cut sessions r from ~0.8 to 0.39 on first run.
        # Exclude IQR-flagged target rows and say so in the result.
        rows = [r for r in rows if r.get("customer_id") not in set(exclude_ids)]
        results = []
        target_vals = [r.get(target) for r in rows]
        for col, p in profile.items():
            if col == target or p["kind"] != "numeric":
                continue
            r = pearson([row.get(col) for row in rows], target_vals)
            strength = ("strong" if abs(r) >= 0.7 else
                        "moderate" if abs(r) >= 0.4 else
                        "weak" if abs(r) >= 0.2 else "negligible")
            results.append({"column": col, "r": round(r, 4),
                            "strength": strength,
                            "direction": "positive" if r > 0 else "negative"})
        return sorted(results, key=lambda d: -abs(d["r"]))

    def group_means(self, rows, group_col, target=TARGET, min_group=30, exclude_ids=()):
        rows = [r for r in rows if r.get("customer_id") not in set(exclude_ids)]
        groups = defaultdict(list)
        for r in rows:
            if isinstance(r.get(target), (int, float)):
                groups[r[group_col]].append(r[target])
        means = {g: round(statistics.mean(v), 2)
                 for g, v in groups.items() if len(v) >= min_group}
        suppressed = [g for g, v in groups.items() if len(v) < min_group]
        return means, suppressed


class OutlierDetector:
    def detect(self, rows, col=TARGET, k=1.5):
        values = sorted(numeric_values(rows, col))
        q1, q3 = quantile(values, 0.25), quantile(values, 0.75)
        iqr = q3 - q1
        lo, hi = q1 - k * iqr, q3 + k * iqr
        flagged = [r["customer_id"] for r in rows
                   if isinstance(r.get(col), (int, float))
                   and (r[col] < lo or r[col] > hi)]
        return {"column": col, "lower": round(lo, 2), "upper": round(hi, 2),
                "flagged_ids": flagged}


class LeakageChecker:
    """Flags columns that must not be used as model features."""

    def check(self, rows, profile, correlations, target=TARGET):
        flags = []
        n = len(rows)
        corr = {c["column"]: c["r"] for c in correlations}
        numeric_cols = [c for c, p in profile.items() if p["kind"] == "numeric"]

        for col, p in profile.items():
            if col == target:
                continue
            if p["unique"] == n and p["kind"] == "categorical":
                flags.append({"column": col, "reason": "id_like_unique"})
            elif p["unique"] == 1 and p["missing"] == 0:
                flags.append({"column": col, "reason": "constant"})
            elif p["kind"] == "numeric" and p["unique"] == 2:
                vals = numeric_values(rows, col)
                top_share = Counter(vals).most_common(1)[0][1] / len(vals)
                if top_share >= 0.98:
                    flags.append({"column": col, "reason": "near_constant",
                                  "top_share": round(top_share, 4)})
            if col in corr and abs(corr[col]) >= 0.98:
                flags.append({"column": col, "reason": "target_leakage_r>=0.98",
                              "r": corr[col]})

        # Exact duplicate numeric columns.
        for i, a in enumerate(numeric_cols):
            for b in numeric_cols[i + 1:]:
                if all(r.get(a) == r.get(b) for r in rows):
                    flags.append({"column": b, "reason": f"duplicate_of_{a}"})

        # Post-outcome: categorical filled only when a binary outcome is 1.
        for col, p in profile.items():
            if p["kind"] != "categorical" or col == target:
                continue
            for outcome in numeric_cols:
                if profile[outcome]["unique"] != 2:
                    continue
                filled_when_1 = all(
                    (r.get(col) not in (None, "")) == (r.get(outcome) == 1)
                    for r in rows)
                if filled_when_1 and any(r.get(outcome) == 1 for r in rows):
                    flags.append({"column": col,
                                  "reason": f"post_outcome_of_{outcome}"})
        # De-duplicate by column, keep first reason.
        seen, unique_flags = set(), []
        for f in flags:
            if f["column"] not in seen:
                seen.add(f["column"])
                unique_flags.append(f)
        return unique_flags


def recommend_chart(col_a_kind, col_b_kind=None, cardinality=0):
    """Rule-based chart choice; high-cardinality gets a table, not a chart."""
    if cardinality > 30:
        return "table_top_n"
    if col_b_kind is None:
        return "histogram" if col_a_kind == "numeric" else "bar"
    pair = {col_a_kind, col_b_kind}
    if pair == {"numeric"}:
        return "scatter"
    if pair == {"categorical"}:
        return "grouped_bar"
    if "date" in pair:
        return "line"
    return "box_by_group"


class InsightWriter:
    """Template insights; each carries the evidence it was computed from."""

    def write(self, correlations, city_means, distributions, outliers,
              leakage):
        insights = []
        for c in correlations:
            if c["strength"] in ("strong", "moderate") and \
                    c["column"] not in {f["column"] for f in leakage}:
                insights.append({
                    "claim": f"{c['column']} has a {c['strength']} "
                             f"{c['direction']} correlation with {TARGET} "
                             f"(r={c['r']}).",
                    "evidence": {"type": "correlation", "column": c["column"],
                                 "r": c["r"], "strength": c["strength"],
                                 "direction": c["direction"]},
                })
        if city_means:
            top = max(city_means, key=city_means.get)
            insights.append({
                "claim": f"{top} has the highest mean {TARGET} "
                         f"({city_means[top]}) among cities with 30+ rows.",
                "evidence": {"type": "group_top", "group_col": "city",
                             "group": top, "mean": city_means[top]},
            })
        leak_cols = {f["column"] for f in leakage}
        for d in distributions:
            if d["column"] in leak_cols or d["column"] == TARGET:
                continue
            if d["kind"] == "skewed":
                insights.append({
                    "claim": f"{d['column']} is {d['direction']}-skewed "
                             f"(skewness {d['skewness']}); report median, "
                             f"not just mean.",
                    "evidence": {"type": "skew", "column": d["column"],
                                 "skewness": d["skewness"]},
                })
            if d["kind"] == "missing_values":
                insights.append({
                    "claim": f"{d['column']} is missing in "
                             f"{d['rate']:.1%} of rows; decide imputation "
                             f"before modelling.",
                    "evidence": {"type": "missing", "column": d["column"],
                                 "rate": d["rate"]},
                })
        if outliers["flagged_ids"]:
            insights.append({
                "claim": f"{len(outliers['flagged_ids'])} {TARGET} values sit "
                         f"outside the IQR fence "
                         f"[{outliers['lower']}, {outliers['upper']}]; "
                         f"inspect before deleting.",
                "evidence": {"type": "outliers",
                             "count": len(outliers["flagged_ids"])},
            })
        for f in leakage:
            insights.append({
                "claim": f"Do not use {f['column']} as a feature: "
                         f"{f['reason']}.",
                "evidence": {"type": "leakage", "column": f["column"],
                             "reason": f["reason"]},
            })
        return insights


class ClaimChecker:
    """Recomputes each insight's evidence from raw rows; rejects mismatches
    and causal wording (correlation is not causation)."""

    CAUSAL_WORDS = ("causes", "drives", "because of", "leads to", "boosts")

    def check(self, insight, rows):
        claim = insight["claim"].lower()
        if any(w in claim for w in self.CAUSAL_WORDS):
            return False, "causal_wording_not_supported"
        ev = insight["evidence"]
        kind = ev["type"]
        if kind == "correlation":
            flagged = set(OutlierDetector().detect(rows)["flagged_ids"])
            clean = [row for row in rows
                     if row.get("customer_id") not in flagged]
            r = pearson([row.get(ev["column"]) for row in clean],
                        [row.get(TARGET) for row in clean])
            if abs(r - ev["r"]) > 0.02:
                return False, f"r_mismatch_recomputed_{r:.4f}"
            if (r > 0) != (ev["direction"] == "positive"):
                return False, "direction_mismatch"
            return True, "verified"
        if kind == "group_top":
            flagged = set(OutlierDetector().detect(rows)["flagged_ids"])
            means, _ = CorrelationAnalyst().group_means(
                rows, ev["group_col"], exclude_ids=flagged)
            if max(means, key=means.get) != ev["group"]:
                return False, "top_group_mismatch"
            if abs(means[ev["group"]] - ev["mean"]) > 1.0:
                return False, "mean_mismatch"
            return True, "verified"
        if kind == "skew":
            sk = skewness(numeric_values(rows, ev["column"]))
            return (abs(sk - ev["skewness"]) <= 0.05,
                    "verified" if abs(sk - ev["skewness"]) <= 0.05
                    else "skew_mismatch")
        if kind == "missing":
            rate = sum(1 for r in rows if r.get(ev["column"]) in (None, "")) \
                / len(rows)
            return (abs(rate - ev["rate"]) <= 0.005,
                    "verified" if abs(rate - ev["rate"]) <= 0.005
                    else "rate_mismatch")
        if kind == "outliers":
            found = OutlierDetector().detect(rows)
            return (len(found["flagged_ids"]) == ev["count"],
                    "verified" if len(found["flagged_ids"]) == ev["count"]
                    else "count_mismatch")
        if kind == "leakage":
            return True, "flagged_by_leakage_checker"
        return False, "unknown_evidence_type"


class ReportWriter:
    def render(self, profile, insights, checked):
        lines = ["# EDA Report (synthetic orders)", "",
                 f"Rows: {profile[TARGET]['unique']} unique {TARGET} values; "
                 f"columns: {len(profile)}.", "", "## Verified insights", ""]
        for insight, (ok, note) in zip(insights, checked):
            mark = "verified" if ok else f"REJECTED ({note})"
            lines.append(f"- [{mark}] {insight['claim']}")
        lines += ["", "## Column profile", "",
                  "| Column | Kind | Missing % | Unique |",
                  "|---|---|---|---|"]
        for col, p in profile.items():
            lines.append(f"| {col} | {p['kind']} | "
                         f"{p['missing_rate']:.1%} | {p['unique']} |")
        lines += ["", "Correlation is not causation. Outliers are flagged "
                  "for inspection, never auto-deleted. Leakage columns are "
                  "excluded from feature use.", ""]
        return "\n".join(lines)

    def write(self, path, content, approved=False):
        if not approved:
            raise ApprovalRequired(
                "Report write needs human approval; nothing written.")
        Path(path).write_text(content, encoding="utf-8")
        return str(path)


# ---------------------------------------------------------------- evaluate

def run_pipeline(rows):
    profile = Profiler().profile(rows)
    distributions = DistributionAnalyst().analyse(profile)
    pre_outliers = OutlierDetector().detect(rows)
    correlations = CorrelationAnalyst().analyse(
        rows, profile, exclude_ids=pre_outliers["flagged_ids"])
    city_means, suppressed = CorrelationAnalyst().group_means(
        rows, "city", exclude_ids=pre_outliers["flagged_ids"])
    outliers = OutlierDetector().detect(rows)
    leakage = LeakageChecker().check(rows, profile, correlations)
    insights = InsightWriter().write(correlations, city_means,
                                     distributions, outliers, leakage)
    checker = ClaimChecker()
    checked = [checker.check(i, rows) for i in insights]
    return {
        "profile": profile, "distributions": distributions,
        "correlations": correlations, "city_means": city_means,
        "suppressed_groups": suppressed, "outliers": outliers,
        "leakage": leakage, "insights": insights, "checked": checked,
    }


def evaluate(rows, truth, result):
    corr = {c["column"]: c for c in result["correlations"]}
    dist = {(d["kind"], d["column"]) for d in result["distributions"]}
    leak_cols = {f["column"] for f in result["leakage"]}

    detected = {
        "strong_positive_sessions_revenue":
            corr["sessions"]["strength"] == "strong"
            and corr["sessions"]["r"] > 0,
        "moderate_positive_ad_spend_revenue":
            corr["ad_spend"]["r"] >= 0.4,
        "mumbai_highest_mean_revenue":
            max(result["city_means"], key=result["city_means"].get) == "Mumbai",
        "ad_spend_right_skewed": ("skewed", "ad_spend") in dist,
        "age_missing_values": ("missing_values", "age") in dist,
        "constant_currency": "currency" in leak_cols,
        "near_constant_promo_flag": "promo_flag" in leak_cols,
        "duplicate_sessions_copy": "sessions_copy" in leak_cols,
        "leakage_revenue_after_tax": "revenue_after_tax" in leak_cols,
        "post_outcome_churn_reason": "churn_reason" in leak_cols,
        "id_customer_id": "customer_id" in leak_cols,
        "revenue_outliers_present": len(result["outliers"]["flagged_ids"]) > 0,
    }
    pattern_recall = sum(detected.values()) / len(detected)

    flagged = set(result["outliers"]["flagged_ids"])
    true_out = set(truth["outlier_ids"])
    tp = len(flagged & true_out)
    outlier_precision = tp / len(flagged) if flagged else 0.0
    outlier_recall = tp / len(true_out) if true_out else 0.0

    should_flag = set(truth["leakage_columns"]) | set(truth["useless_columns"])
    leak_tp = len(leak_cols & should_flag)
    leakage_precision = leak_tp / len(leak_cols) if leak_cols else 0.0
    leakage_recall = leak_tp / len(should_flag)

    # Claim checker: real insights should pass; planted false claims fail.
    checker = ClaimChecker()
    false_claims = [
        {"claim": "age has a strong positive correlation with revenue (r=0.85).",
         "evidence": {"type": "correlation", "column": "age", "r": 0.85,
                      "strength": "strong", "direction": "positive"}},
        {"claim": "Jaipur has the highest mean revenue (9999).",
         "evidence": {"type": "group_top", "group_col": "city",
                      "group": "Jaipur", "mean": 9999}},
        {"claim": "More sessions causes higher revenue.",
         "evidence": {"type": "correlation", "column": "sessions",
                      "r": corr["sessions"]["r"], "strength": "strong",
                      "direction": "positive"}},
        {"claim": "ad_spend is left-skewed (skewness -2.0).",
         "evidence": {"type": "skew", "column": "ad_spend",
                      "skewness": -2.0}},
    ]
    false_rejected = sum(1 for c in false_claims
                         if not checker.check(c, rows)[0])
    true_passed = sum(1 for ok, _ in result["checked"] if ok)

    chart_cases = [
        (("numeric", None, 0), "histogram"),
        (("categorical", None, 5), "bar"),
        (("numeric", "numeric", 0), "scatter"),
        (("categorical", "numeric", 5), "box_by_group"),
        (("categorical", "categorical", 4), "grouped_bar"),
        (("date", "numeric", 0), "line"),
        (("categorical", None, 400), "table_top_n"),
        (("numeric", "categorical", 3), "box_by_group"),
    ]
    chart_correct = sum(1 for args, expected in chart_cases
                        if recommend_chart(*args) == expected)

    # Hard probes (honest misses expected on the first two).
    r_age_sat = pearson([r["age"] for r in rows],
                        [r["satisfaction"] for r in rows])
    u_shape_detected = abs(r_age_sat) >= 0.2
    probe_rows = simpson_probe()
    overall_r = pearson([r["discount_pct"] for r in probe_rows],
                        [r["revenue"] for r in probe_rows])
    within = {}
    for ch in ("paid", "organic"):
        sub = [r for r in probe_rows if r["channel"] == ch]
        within[ch] = round(pearson([r["discount_pct"] for r in sub],
                                   [r["revenue"] for r in sub]), 4)
    simpson_detected = False  # pipeline reports overall r only; no subgroup test
    small_means, small_suppressed = CorrelationAnalyst().group_means(
        [{"city": "Tiny", "revenue": 9999}] * 3 +
        [{"city": "Big", "revenue": 500}] * 40, "city")

    metrics = {
        "dataset": {"rows": len(rows),
                    "columns": len(rows[0]),
                    "injected_outliers": len(true_out)},
        "pattern_detection": {
            "planted": len(detected),
            "detected": sum(detected.values()),
            "recall": round(pattern_recall, 4),
            "per_pattern": detected,
        },
        "correlations_with_revenue": {
            c["column"]: c["r"] for c in result["correlations"]},
        "city_mean_revenue": result["city_means"],
        "outliers_iqr": {
            "flagged": len(flagged), "true_positives": tp,
            "precision": round(outlier_precision, 4),
            "recall": round(outlier_recall, 4),
            "fence": [result["outliers"]["lower"],
                      result["outliers"]["upper"]],
        },
        "leakage_and_useless": {
            "flagged": sorted(leak_cols),
            "precision": round(leakage_precision, 4),
            "recall": round(leakage_recall, 4),
        },
        "claim_checker": {
            "true_insights": len(result["insights"]),
            "true_passed": true_passed,
            "false_claims_planted": len(false_claims),
            "false_rejected": false_rejected,
        },
        "chart_choice": {"cases": len(chart_cases),
                         "correct": chart_correct},
        "hard_probes": {
            "u_shape_age_satisfaction": {
                "pearson_r": round(r_age_sat, 4),
                "detected": u_shape_detected,
                "note": "U-shape planted; Pearson is blind to it. Miss kept."},
            "simpson_discount_revenue": {
                "overall_r": round(overall_r, 4),
                "within_channel_r": within,
                "detected": simpson_detected,
                "note": "Overall negative, within-channel positive. "
                        "Pipeline does no subgroup reversal test. Miss kept."},
            "small_group_suppression": {
                "tiny_group_suppressed": "Tiny" in small_suppressed,
                "note": "Groups under 30 rows get no mean claim."},
            "causal_wording_rejected": false_rejected >= 3,
        },
    }
    return metrics


def main():
    rows, truth = build_dataset()
    result = run_pipeline(rows)
    metrics = evaluate(rows, truth, result)

    writer = ReportWriter()
    report = writer.render(result["profile"], result["insights"],
                           result["checked"])
    # Demo simulates the human approving the report write.
    writer.write(PROJECT_ROOT / "outputs" / "report.md", report,
                 approved=True)
    (PROJECT_ROOT / "outputs" / "metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8")
    examples = {
        "insights": [i["claim"] for i in result["insights"]],
        "leakage_flags": result["leakage"],
        "top_correlations": result["correlations"][:5],
        "city_mean_revenue": result["city_means"],
    }
    (PROJECT_ROOT / "outputs" / "examples.json").write_text(
        json.dumps(examples, indent=2), encoding="utf-8")

    print(f"Rows {len(rows)} | patterns detected "
          f"{metrics['pattern_detection']['detected']}/"
          f"{metrics['pattern_detection']['planted']}")
    print(f"Outliers precision {metrics['outliers_iqr']['precision']} "
          f"recall {metrics['outliers_iqr']['recall']}")
    print(f"Leakage precision {metrics['leakage_and_useless']['precision']} "
          f"recall {metrics['leakage_and_useless']['recall']}")
    print(f"Claims passed {metrics['claim_checker']['true_passed']}/"
          f"{metrics['claim_checker']['true_insights']}, false rejected "
          f"{metrics['claim_checker']['false_rejected']}/"
          f"{metrics['claim_checker']['false_claims_planted']}")
    print("Hard probes missed on purpose: U-shape, Simpson's paradox "
          "(see metrics.json)")
    for insight in result["insights"]:
        print("-", insight["claim"])


if __name__ == "__main__":
    main()
