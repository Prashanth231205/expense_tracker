"""SQLite database initialization and connection management."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "expenses.sqlite"

PAYMENT_METHODS: Tuple[str, ...] = (
    "UPI",
    "Cash",
    "Credit Card",
    "Debit Card",
    "Net Banking",
    "Wallet",
    "Other",
)

RECURRING_FREQUENCIES: Tuple[str, ...] = (
    "daily",
    "weekly",
    "monthly",
    "yearly",
)

DEFAULT_CATEGORIES: Tuple[Tuple[str, str, str], ...] = (
    ("Food & Dining", "#f97316", "🍽️"),
    ("Groceries", "#22c55e", "🛒"),
    ("Transport & Fuel", "#3b82f6", "🚗"),
    ("Bills & Utilities", "#eab308", "⚡"),
    ("Rent & Housing", "#8b5cf6", "🏠"),
    ("Shopping", "#ec4899", "🛍️"),
    ("Health & Medical", "#ef4444", "🏥"),
    ("Entertainment", "#a855f7", "🎬"),
    ("Education", "#06b6d4", "📚"),
    ("Travel", "#14b8a6", "✈️"),
    ("Subscriptions", "#6366f1", "🔁"),
    ("Other", "#64748b", "📦"),
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT '#64748b',
    icon TEXT NOT NULL DEFAULT '📦',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recurring_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
    payment_method TEXT NOT NULL,
    merchant TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly', 'yearly')),
    start_date TEXT NOT NULL,
    next_due_date TEXT NOT NULL,
    end_date TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
    payment_method TEXT NOT NULL,
    expense_date TEXT NOT NULL,
    merchant TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    recurring_rule_id INTEGER REFERENCES recurring_rules(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    month_key TEXT NOT NULL,
    category_id INTEGER REFERENCES categories(id) ON DELETE CASCADE,
    limit_paise INTEGER NOT NULL CHECK (limit_paise > 0),
    alert_threshold_pct INTEGER NOT NULL DEFAULT 80 CHECK (alert_threshold_pct BETWEEN 1 AND 100),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_expenses_date
    ON expenses(expense_date DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_expenses_category
    ON expenses(category_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_expenses_recurring_unique
    ON expenses(recurring_rule_id, expense_date)
    WHERE recurring_rule_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_budgets_overall_unique
    ON budgets(month_key)
    WHERE category_id IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_budgets_category_unique
    ON budgets(month_key, category_id)
    WHERE category_id IS NOT NULL;
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class _ClosingConnection(sqlite3.Connection):
    """SQLite connection that commits/rolls back and closes when used as a context manager."""

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:  # type: ignore[override]
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection configured with foreign keys and row factory."""
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, timeout=30.0, factory=_ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    if path_str != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _seed_defaults(conn: sqlite3.Connection, categories: Iterable[Tuple[str, str, str]]) -> None:
    now = utc_now_iso()
    existing_count = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    if existing_count == 0:
        conn.executemany(
            """
            INSERT INTO categories (name, color, icon, is_default, created_at)
            VALUES (?, ?, ?, 1, ?)
            """,
            [(name, color, icon, now) for name, color, icon in categories],
        )

    conn.executemany(
        "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
        [
            ("currency", "INR"),
            ("currency_symbol", "₹"),
            ("locale", "en-IN"),
        ],
    )


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> Path | str:
    """Initialize schema, indexes, and default seed data idempotently."""
    with closing(get_connection(db_path)) as conn:
        conn.executescript(SCHEMA_SQL)
        _seed_defaults(conn, DEFAULT_CATEGORIES)
        conn.commit()
    return db_path
