import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from data_cleaning_team import (ApprovalRequired, Cleaner, Detector, Profiler,
                                RepairPlanner, clean_dataset, evaluate,
                                inject_errors, quality_score, write_cleaned)


class TestTeam(unittest.TestCase):
    def setUp(self):
        self.clean = clean_dataset()
        self.messy, self.truth = inject_errors(self.clean)
        self.detector, self.planner, self.cleaner = Detector(), RepairPlanner(), Cleaner()

    def test_profiler_counts(self):
        p = Profiler().profile(self.messy)
        self.assertEqual(p["row_count"], len(self.messy))
        self.assertGreater(p["columns"]["email"]["nulls"], 0)

    def test_detection_recall_high_but_not_perfect(self):
        m, _, _ = evaluate()
        self.assertGreater(m["detection"]["recall"], 0.85)
        self.assertLess(m["detection"]["recall"], 1.0)  # subtle errors missed, honestly

    def test_no_false_repairs(self):
        m, _, _ = evaluate()
        self.assertEqual(m["repair"]["false_repairs"], 0)

    def test_quality_improves(self):
        m, _, _ = evaluate()
        self.assertGreater(m["report"]["quality_after"], m["report"]["quality_before"])

    def test_approval_gate_blocks_apply(self):
        issues = self.detector.detect(self.messy)
        proposals = self.planner.plan(self.messy, issues)
        with self.assertRaises(ApprovalRequired):
            self.cleaner.apply(self.messy, proposals)

    def test_approval_gate_blocks_write(self):
        with self.assertRaises(ApprovalRequired):
            write_cleaned(self.clean, "/tmp/should_not_exist.csv", approved=False)

    def test_partial_approval_applies_only_selected(self):
        issues = self.detector.detect(self.messy)
        proposals = self.planner.plan(self.messy, issues)
        out, applied = self.cleaner.apply(self.messy, proposals, approved_ids=[0])
        self.assertEqual(applied, 1)

    def test_duplicates_dropped_after_approval(self):
        issues = self.detector.detect(self.messy)
        proposals = self.planner.plan(self.messy, issues)
        out, _ = self.cleaner.apply(self.messy, proposals, approve_all_fixes=True)
        ids = [r["customer_id"] for r in out]
        self.assertEqual(len(ids), len(set(ids)))

    def test_ambiguous_date_escalates(self):
        rows = [{"customer_id": "C1", "name": "A B", "email": "a@gmail.com",
                 "city": "Pune", "segment": "SMB", "signup_date": "03/04/2025",
                 "order_amount": "100"}]
        props = self.planner.plan(rows, self.detector.detect(rows))
        self.assertTrue(all(p["action"] == "escalate" for p in props))

    def test_unambiguous_date_fixed(self):
        rows = [{"customer_id": "C1", "name": "A B", "email": "a@gmail.com",
                 "city": "Pune", "segment": "SMB", "signup_date": "25/04/2025",
                 "order_amount": "100"}]
        props = self.planner.plan(rows, self.detector.detect(rows))
        self.assertEqual(props[0]["proposed"], "2025-04-25")

    def test_missing_never_invented(self):
        rows = [{"customer_id": "C1", "name": "", "email": "a@gmail.com",
                 "city": "Pune", "segment": "SMB", "signup_date": "2025-01-01",
                 "order_amount": "100"}]
        props = self.planner.plan(rows, self.detector.detect(rows))
        self.assertTrue(all(p["action"] == "escalate" for p in props))

    def test_hard_probes_escalate(self):
        m, _, _ = evaluate()
        self.assertEqual(m["hard_probes"]["auto_fixed"], 0)
        self.assertGreaterEqual(m["hard_probes"]["escalated_to_human"], 6)

    def test_quality_score_bounds(self):
        self.assertEqual(quality_score(self.clean, []), 100.0)


if __name__ == "__main__":
    unittest.main()
