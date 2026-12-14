"""Database initialization and constraint tests."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.db import DEFAULT_CATEGORIES, get_connection, init_db


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test.sqlite"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_init_db_is_idempotent_and_seeds_defaults(self) -> None:
        init_db(self.db_path)
        with get_connection(self.db_path) as conn:
            cat_count = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
            currency = conn.execute(
                "SELECT value FROM app_settings WHERE key = 'currency'"
            ).fetchone()[0]
        self.assertEqual(cat_count, len(DEFAULT_CATEGORIES))
        self.assertEqual(currency, "INR")

    def test_foreign_key_blocks_unknown_category(self) -> None:
        with get_connection(self.db_path) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO expenses (
                        amount_paise, category_id, payment_method, expense_date,
                        merchant, note, created_at, updated_at
                    ) VALUES (1000, 99999, 'UPI', '2026-04-01', '', '', '2026-04-01T00:00:00Z', '2026-04-01T00:00:00Z')
                    """
                )

    def test_overall_budget_partial_unique_index(self) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO budgets (month_key, category_id, limit_paise, alert_threshold_pct, updated_at)
                VALUES ('2026-04', NULL, 500000, 80, '2026-04-01T00:00:00Z')
                """
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO budgets (month_key, category_id, limit_paise, alert_threshold_pct, updated_at)
                    VALUES ('2026-04', NULL, 600000, 80, '2026-04-01T00:00:00Z')
                    """
                )


if __name__ == "__main__":
    unittest.main()
