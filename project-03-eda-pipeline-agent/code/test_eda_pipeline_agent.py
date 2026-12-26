import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from eda_pipeline_agent import (  # noqa: E402
    ApprovalRequired, ClaimChecker, LeakageChecker, OutlierDetector,
    Profiler, ReportWriter, build_dataset, evaluate, pearson,
    recommend_chart, run_pipeline, simpson_probe,
)


class TestEDAPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.truth = build_dataset()
        cls.result = run_pipeline(cls.rows)
        cls.metrics = evaluate(cls.rows, cls.truth, cls.result)

    def test_dataset_deterministic(self):
        rows2, truth2 = build_dataset()
        self.assertEqual(self.rows, rows2)
        self.assertEqual(self.truth["outlier_ids"], truth2["outlier_ids"])

    def test_all_planted_patterns_detected(self):
        self.assertEqual(self.metrics["pattern_detection"]["detected"], 12)

    def test_sessions_strong_correlation_after_outlier_exclusion(self):
        corr = {c["column"]: c for c in self.result["correlations"]}
        self.assertGreaterEqual(corr["sessions"]["r"], 0.7)
        # Raw correlation including injected outliers is much weaker.
        raw = pearson([r["sessions"] for r in self.rows],
                      [r["revenue"] for r in self.rows])
        self.assertLess(raw, corr["sessions"]["r"] - 0.2)

    def test_outlier_recall_perfect_precision_honest(self):
        o = self.metrics["outliers_iqr"]
        self.assertEqual(o["recall"], 1.0)
        self.assertLess(o["precision"], 1.0)  # genuine tail rows flagged too

    def test_leakage_precision_recall(self):
        leak = self.metrics["leakage_and_useless"]
        self.assertEqual(leak["precision"], 1.0)
        self.assertEqual(leak["recall"], 1.0)
        reasons = {f["column"]: f["reason"] for f in self.result["leakage"]}
        self.assertEqual(reasons["churn_reason"], "post_outcome_of_churned")
        self.assertTrue(reasons["revenue_after_tax"].startswith("target_leakage"))

    def test_claim_checker_passes_true_rejects_false(self):
        cc = self.metrics["claim_checker"]
        self.assertEqual(cc["true_passed"], cc["true_insights"])
        self.assertEqual(cc["false_rejected"], 4)

    def test_causal_wording_rejected(self):
        checker = ClaimChecker()
        ok, note = checker.check(
            {"claim": "Sessions drives revenue.",
             "evidence": {"type": "correlation", "column": "sessions",
                          "r": 0.735, "strength": "strong",
                          "direction": "positive"}}, self.rows)
        self.assertFalse(ok)
        self.assertEqual(note, "causal_wording_not_supported")

    def test_chart_choice(self):
        self.assertEqual(self.metrics["chart_choice"]["correct"], 8)
        self.assertEqual(recommend_chart("categorical", None, 400),
                         "table_top_n")

    def test_hard_probes_missed_honestly(self):
        hp = self.metrics["hard_probes"]
        self.assertFalse(hp["u_shape_age_satisfaction"]["detected"])
        self.assertFalse(hp["simpson_discount_revenue"]["detected"])
        self.assertLess(hp["simpson_discount_revenue"]["overall_r"], 0)
        self.assertGreater(
            hp["simpson_discount_revenue"]["within_channel_r"]["paid"], 0)

    def test_small_group_suppressed(self):
        self.assertTrue(
            self.metrics["hard_probes"]["small_group_suppression"]
            ["tiny_group_suppressed"])

    def test_report_write_approval_gate(self):
        writer = ReportWriter()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.md"
            with self.assertRaises(ApprovalRequired):
                writer.write(path, "content", approved=False)
            self.assertFalse(path.exists())
            writer.write(path, "content", approved=True)
            self.assertEqual(path.read_text(), "content")

    def test_profile_missing_and_constant(self):
        profile = Profiler().profile(self.rows)
        self.assertGreater(profile["age"]["missing_rate"], 0.01)
        self.assertEqual(profile["currency"]["unique"], 1)
        self.assertEqual(profile["customer_id"]["unique"], 400)

    def test_no_leakage_column_in_correlation_insights(self):
        leak_cols = {f["column"] for f in self.result["leakage"]}
        for insight in self.result["insights"]:
            ev = insight["evidence"]
            if ev["type"] == "correlation":
                self.assertNotIn(ev["column"], leak_cols)

    def test_simpson_probe_construction(self):
        rows = simpson_probe()
        self.assertEqual(len(rows), 120)


if __name__ == "__main__":
    unittest.main()
