"""Unit and service-layer tests for SQLite persistence, budgets, recurring rules, and I/O."""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from backend import services
from backend.db import DEFAULT_CATEGORIES, get_connection, init_db


class ServicesTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_expenses.sqlite"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _conn(self):
        return closing(get_connection(self.db_path))

    def _first_category_id(self, conn) -> int:
        cats = services.list_categories(conn)
        return cats[0]["id"]

    def test_init_db_is_idempotent_and_seeds_defaults(self) -> None:
        init_db(self.db_path)
        with self._conn() as conn:
            cats = services.list_categories(conn)
            self.assertEqual(len(cats), len(DEFAULT_CATEGORIES))
            settings = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
            self.assertEqual(settings["currency"], "INR")
            self.assertEqual(settings["currency_symbol"], "₹")

    def test_amount_parsing_exact_paise(self) -> None:
        self.assertEqual(services.parse_amount_to_paise("₹1,250.50"), 125050)
        self.assertEqual(services.parse_amount_to_paise(99.99), 9999)
        self.assertEqual(services.parse_amount_to_paise("0.01"), 1)
        self.assertEqual(services.paise_to_rupees_str(125050), "1250.50")

        for bad in (None, "", "0", -10, True, "12.345", "abc"):
            with self.assertRaises(services.ValidationError):
                services.parse_amount_to_paise(bad)

        self.assertEqual(services._parse_paise_int(500), 500)
        for bad_int in (None, True, 12.5, 0, -5, "12.5", "xyz"):
            with self.assertRaises(services.ValidationError):
                services._parse_paise_int(bad_int)

    def test_categories_crud_and_constraints(self) -> None:
        with self._conn() as conn:
            cats = services.list_categories(conn)
            default_id = cats[0]["id"]

            with self.assertRaises(services.ConflictError):
                services.delete_category(conn, default_id)

            custom = services.create_category(conn, name="Pets", color="#0ea5e9", icon="🐾")
            self.assertEqual(custom["name"], "Pets")
            self.assertEqual(custom["is_default"], 0)

            with self.assertRaises(services.ConflictError):
                services.create_category(conn, name="pets")

            exp = services.create_expense(
                conn,
                {
                    "amount": "450.00",
                    "category_id": custom["id"],
                    "payment_method": "upi",
                    "expense_date": "2026-04-10",
                    "merchant": "Pet Store",
                },
            )
            with self.assertRaises(services.ConflictError):
                services.delete_category(conn, custom["id"])

            services.delete_expense(conn, exp["id"])
            services.delete_category(conn, custom["id"])
            remaining_ids = [c["id"] for c in services.list_categories(conn)]
            self.assertNotIn(custom["id"], remaining_ids)

    def test_expenses_crud_filters_sorting_and_pagination(self) -> None:
        with self._conn() as conn:
            cats = services.list_categories(conn)
            cat_a = cats[0]["id"]
            cat_b = cats[1]["id"]

            e1 = services.create_expense(
                conn,
                {
                    "amount": "150.25",
                    "category_id": cat_a,
                    "payment_method": "UPI",
                    "expense_date": "2026-04-02",
                    "merchant": "Chai Point",
                    "note": "Morning tea",
                },
            )
            e2 = services.create_expense(
                conn,
                {
                    "amount_paise": 250000,
                    "category_id": cat_b,
                    "payment_method": "Credit Card",
                    "expense_date": "2026-04-05",
                    "merchant": "BigBasket",
                    "note": "Monthly staples",
                },
            )
            e3 = services.create_expense(
                conn,
                {
                    "amount": "500.00",
                    "category_id": cat_a,
                    "payment_method": "Cash",
                    "expense_date": "2026-03-28",
                    "merchant": "Local Cafe",
                },
            )

            updated = services.update_expense(
                conn, e1["id"], {"amount": "200.00", "note": "Tea and snacks"}
            )
            self.assertEqual(updated["amount_paise"], 20000)
            self.assertEqual(updated["note"], "Tea and snacks")

            res_april = services.list_expenses(
                conn, {"month": "2026-04", "sort_by": "amount_paise", "sort_dir": "desc"}
            )
            self.assertEqual(res_april["total_count"], 2)
            self.assertEqual(res_april["total_paise"], 270000)
            self.assertEqual([item["id"] for item in res_april["items"]], [e2["id"], e1["id"]])

            res_search = services.list_expenses(conn, {"q": "BigBasket"})
            self.assertEqual(res_search["total_count"], 1)
            self.assertEqual(res_search["items"][0]["id"], e2["id"])

            res_range = services.list_expenses(
                conn, {"min_amount": "300", "max_amount": "600", "payment_method": "cash"}
            )
            self.assertEqual(res_range["total_count"], 1)
            self.assertEqual(res_range["items"][0]["id"], e3["id"])

            page1 = services.list_expenses(conn, {"limit": 2, "offset": 0})
            page2 = services.list_expenses(conn, {"limit": 2, "offset": 2})
            self.assertEqual(len(page1["items"]), 2)
            self.assertEqual(len(page2["items"]), 1)

            services.delete_expense(conn, e3["id"])
            with self.assertRaises(services.NotFoundError):
                services.get_expense(conn, e3["id"])

    def test_budgets_and_alert_thresholds(self) -> None:
        with self._conn() as conn:
            cat_id = self._first_category_id(conn)
            services.upsert_budget(
                conn,
                month_key="2026-04",
                category_id=None,
                limit_amount="1000.00",
                alert_threshold_pct=80,
            )
            cat_budget = services.upsert_budget(
                conn,
                month_key="2026-04",
                category_id=cat_id,
                limit_amount="500.00",
                alert_threshold_pct=80,
            )
            self.assertEqual(cat_budget["status"], "ok")

            services.create_expense(
                conn,
                {
                    "amount": "450.00",
                    "category_id": cat_id,
                    "payment_method": "UPI",
                    "expense_date": "2026-04-12",
                },
            )
            statuses = services.get_budgets_status(conn, "2026-04")
            overall = next(b for b in statuses if b["is_overall"])
            cat_stat = next(b for b in statuses if b["category_id"] == cat_id)
            self.assertEqual(overall["status"], "ok")
            self.assertEqual(cat_stat["status"], "warning")
            self.assertEqual(cat_stat["utilization_pct"], 90.0)

            services.create_expense(
                conn,
                {
                    "amount": "600.00",
                    "category_id": cat_id,
                    "payment_method": "UPI",
                    "expense_date": "2026-04-15",
                },
            )
            statuses_after = services.get_budgets_status(conn, "2026-04")
            overall_after = next(b for b in statuses_after if b["is_overall"])
            cat_after = next(b for b in statuses_after if b["category_id"] == cat_id)
            self.assertEqual(overall_after["status"], "exceeded")
            self.assertEqual(overall_after["remaining_paise"], -5000)
            self.assertEqual(cat_after["status"], "exceeded")

            services.delete_budget(conn, overall["id"])
            self.assertEqual(len(services.get_budgets_status(conn, "2026-04")), 1)

    def test_recurring_materialization_and_month_end_anchoring(self) -> None:
        with self._conn() as conn:
            cat_id = self._first_category_id(conn)
            rule = services.create_recurring_rule(
                conn,
                {
                    "amount": "1500.00",
                    "category_id": cat_id,
                    "payment_method": "Net Banking",
                    "frequency": "monthly",
                    "start_date": "2026-01-31",
                    "end_date": "2026-04-15",
                    "merchant": "Internet",
                    "materialize_now": False,
                },
            )
            self.assertTrue(rule["is_active"])

            res = services.materialize_due_recurring_expenses(conn, as_of_date="2026-04-15")
            self.assertEqual(res["created_count"], 3)

            # Re-running must remain idempotent with zero duplicates
            res_again = services.materialize_due_recurring_expenses(conn, as_of_date="2026-04-15")
            self.assertEqual(res_again["created_count"], 0)

            expenses = services.list_expenses(conn, {"sort_by": "expense_date", "sort_dir": "asc"})
            self.assertEqual(
                [e["expense_date"] for e in expenses["items"]],
                ["2026-01-31", "2026-02-28", "2026-03-31"],
            )

            rules = services.list_recurring_rules(conn)
            self.assertFalse(rules[0]["is_active"])

            with self.assertRaises(services.ValidationError):
                services.update_recurring_rule(conn, rule["id"], {"end_date": "2026-01-01"})

    def test_dashboard_summary_kpis_and_mom(self) -> None:
        with self._conn() as conn:
            cats = services.list_categories(conn)
            services.create_expense(
                conn,
                {
                    "amount": "1000.00",
                    "category_id": cats[0]["id"],
                    "payment_method": "UPI",
                    "expense_date": "2026-03-10",
                },
            )
            services.create_expense(
                conn,
                {
                    "amount": "1200.00",
                    "category_id": cats[0]["id"],
                    "payment_method": "UPI",
                    "expense_date": "2026-04-04",
                },
            )
            services.create_expense(
                conn,
                {
                    "amount": "300.00",
                    "category_id": cats[1]["id"],
                    "payment_method": "Cash",
                    "expense_date": "2026-04-06",
                },
            )
            summary = services.get_dashboard_summary(conn, month_key="2026-04")
            self.assertEqual(summary["kpis"]["total_paise"], 150000)
            self.assertEqual(summary["kpis"]["transaction_count"], 2)
            self.assertEqual(summary["kpis"]["max_paise"], 120000)
            self.assertEqual(summary["kpis"]["mom_change_pct"], 50.0)
            self.assertEqual(len(summary["daily_trend"]), 30)
            self.assertEqual(len(summary["by_category"]), 2)
            self.assertEqual(len(summary["by_payment_method"]), 2)

            with self.assertRaises(services.ValidationError):
                services.get_dashboard_summary(
                    conn, start_date="2026-04-10", end_date="2026-04-01"
                )

    def test_export_and_import_csv_and_json(self) -> None:
        with self._conn() as conn:
            cat_id = self._first_category_id(conn)
            services.create_expense(
                conn,
                {
                    "amount": "240.50",
                    "category_id": cat_id,
                    "payment_method": "UPI",
                    "expense_date": "2026-04-01",
                    "merchant": "Metro",
                    "note": "Commute",
                },
            )
            csv_out = services.export_expenses_csv(conn)
            parsed_csv = list(csv.DictReader(io.StringIO(csv_out)))
            self.assertEqual(len(parsed_csv), 1)
            self.assertEqual(parsed_csv[0]["amount_inr"], "240.50")

            json_out = services.export_expenses_json(conn)
            bundle = json.loads(json_out)
            self.assertEqual(len(bundle["expenses"]), 1)

            csv_import_bad = (
                "expense_date,amount_inr,category,payment_method,merchant,note\n"
                "2026-04-02,120.00,Books & Gear,UPI,Bookshop,Novel\n"
                "bad-date,-5,Food & Dining,UPI,Test,Invalid\n"
            )
            preview = services.import_expenses(
                conn, format_name="csv", content=csv_import_bad, dry_run=True
            )
            self.assertEqual(preview["total_rows"], 2)
            self.assertEqual(preview["valid_count"], 1)
            self.assertEqual(preview["error_count"], 1)
            self.assertEqual(preview["new_categories"], ["Books & Gear"])

            with self.assertRaises(services.ValidationError):
                services.import_expenses(
                    conn, format_name="csv", content=csv_import_bad, dry_run=False
                )

            csv_import_good = (
                "expense_date,amount_inr,category,payment_method,merchant,note\n"
                "2026-04-02,120.00,Books & Gear,UPI,Bookshop,Novel\n"
            )
            committed = services.import_expenses(
                conn, format_name="csv", content=csv_import_good, dry_run=False
            )
            self.assertEqual(committed["imported_count"], 1)
            self.assertEqual(committed["new_categories"], ["Books & Gear"])

            json_import = json.dumps(
                [{"expense_date": "2026-04-03", "amount_inr": "85.00", "category": "Groceries"}]
            )
            committed_json = services.import_expenses(
                conn, format_name="json", content=json_import, dry_run=False
            )
            self.assertEqual(committed_json["imported_count"], 1)
            self.assertEqual(services.list_expenses(conn)["total_count"], 3)

    def test_seed_demo_data_populates_and_guards_nonempty(self) -> None:
        with self._conn() as conn:
            res = services.seed_demo_data(conn, month_key="2026-04")
            self.assertGreater(res["created_expenses"], 10)
            self.assertEqual(res["created_budgets"], 4)
            self.assertEqual(res["created_recurring"], 2)

            summary = services.get_dashboard_summary(conn, month_key="2026-04")
            self.assertGreater(summary["kpis"]["total_paise"], 0)
            self.assertIsNotNone(summary["kpis"]["mom_change_pct"])
            self.assertIsNotNone(summary["overall_budget"])

            with self.assertRaises(services.ConflictError):
                services.seed_demo_data(conn, month_key="2026-04")


if __name__ == "__main__":
    unittest.main()
