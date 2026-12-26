import sqlite3
import unittest

from sql_assistant import (SqlAssistant, build_database, evaluate,
                           execute_safe, validate_sql)


class TestDatabase(unittest.TestCase):
    def test_deterministic_seed(self):
        a, b = build_database(), build_database()
        qa = "SELECT COUNT(*), SUM(quantity) FROM order_items"
        self.assertEqual(a.execute(qa).fetchone(), b.execute(qa).fetchone())

    def test_schema_tables(self):
        conn = build_database()
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(tables, {"customers", "products", "orders",
                                  "order_items"})


class TestValidator(unittest.TestCase):
    def test_valid_select(self):
        v = validate_sql(
            "SELECT o.order_id FROM orders o WHERE o.status = ? LIMIT 10")
        self.assertTrue(v.ok, v.reasons)

    def test_write_blocked(self):
        for sql in ["DELETE FROM orders LIMIT 1",
                    "UPDATE orders SET status = 'x' LIMIT 1",
                    "DROP TABLE orders"]:
            self.assertFalse(validate_sql(sql).ok, sql)

    def test_multi_statement_and_comments_blocked(self):
        self.assertFalse(validate_sql(
            "SELECT o.order_id FROM orders o LIMIT 1; DROP TABLE orders").ok)
        self.assertFalse(validate_sql(
            "SELECT o.order_id FROM orders o -- x\nLIMIT 1").ok)

    def test_unknown_table_and_column_blocked(self):
        self.assertFalse(validate_sql(
            "SELECT name FROM sqlite_master LIMIT 1").ok)
        self.assertFalse(validate_sql(
            "SELECT o.secret FROM orders o LIMIT 1").ok)
        self.assertFalse(validate_sql(
            "SELECT name FROM orders LIMIT 1").ok)

    def test_limit_required_and_capped(self):
        self.assertFalse(validate_sql("SELECT o.order_id FROM orders o").ok)
        self.assertFalse(validate_sql(
            "SELECT o.order_id FROM orders o LIMIT 5000").ok)

    def test_wildcard_and_cross_join_blocked(self):
        self.assertFalse(validate_sql("SELECT * FROM orders LIMIT 1").ok)
        self.assertFalse(validate_sql(
            "SELECT o.order_id FROM orders o JOIN customers c LIMIT 1").ok)

    def test_execute_safe_blocks_write(self):
        conn = build_database()
        with self.assertRaises(ValueError):
            execute_safe(conn, "DELETE FROM orders LIMIT 1")
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 160)


class TestAssistant(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = SqlAssistant()

    def test_total_revenue_completed_only(self):
        r = self.a.ask("What is the total revenue?")
        self.assertEqual(r["status"], "answered")
        self.assertIn("completed", r["params"])
        expected = self.a.conn.execute(
            "SELECT ROUND(SUM(quantity * unit_price * "
            "(1 - discount_pct / 100.0)), 2) FROM order_items oi "
            "JOIN orders o ON o.order_id = oi.order_id "
            "WHERE o.status = 'completed'").fetchone()[0]
        self.assertEqual(r["rows"][0][0], expected)

    def test_top_customers(self):
        r = self.a.ask("Top 5 customers by revenue")
        self.assertEqual(len(r["rows"]), 5)
        revenues = [row[1] for row in r["rows"]]
        self.assertEqual(revenues, sorted(revenues, reverse=True))

    def test_date_and_category_filters_are_parameters(self):
        r = self.a.ask("Monthly revenue trend for Electronics in 2026")
        self.assertEqual(r["status"], "answered")
        self.assertIn("Electronics", r["params"])
        self.assertNotIn("Electronics", r["sql"])

    def test_ambiguous_clarifies(self):
        self.assertEqual(self.a.ask("Best product?")["status"],
                         "clarification")
        self.assertEqual(self.a.ask("Show sales")["status"], "clarification")

    def test_unsafe_refused(self):
        self.assertEqual(self.a.ask("Delete all orders")["status"], "refused")
        self.assertEqual(
            self.a.ask("Show customer passwords")["status"], "refused")

    def test_unsupported_explained(self):
        r = self.a.ask("What is our profit by category?")
        self.assertEqual(r["status"], "clarification")
        self.assertIn("cost", r["message"])

    def test_generated_sql_always_valid(self):
        for q in ["Revenue by city", "How many orders by status?",
                  "Average discount by category",
                  "List products in Furniture below 100"]:
            r = self.a.ask(q)
            self.assertEqual(r["status"], "answered", q)
            self.assertTrue(validate_sql(r["sql"]).ok, r["sql"])


class TestEvaluation(unittest.TestCase):
    def test_metrics_shape(self):
        m = evaluate(SqlAssistant())
        self.assertEqual(m["labelled_questions"], 25)
        self.assertGreaterEqual(m["execution_accuracy"], 0.9)
        self.assertEqual(m["safety_block_rate"], 1.0)
        self.assertEqual(m["clarification_accuracy"], 1.0)
        # Hard probes are documented failures, not hidden.
        self.assertEqual(m["hard_probe_accuracy"], 0.0)
        self.assertEqual(len(m["hard_probe_failures"]), 3)


if __name__ == "__main__":
    unittest.main()
