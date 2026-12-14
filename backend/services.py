"""Core business logic for expenses, categories, budgets, recurring rules, and import/export."""

from __future__ import annotations

import calendar
import csv
import io
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from .db import PAYMENT_METHODS, RECURRING_FREQUENCIES, utc_now_iso

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_MAX_RECURRING_CATCHUP = 500


class AppError(Exception):
    """Base domain exception mapped to structured HTTP error responses."""

    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: Optional[str] = None, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = details


class ValidationError(AppError):
    """Raised when input data fails validation."""

    status_code = 400
    code = "validation_error"


class NotFoundError(AppError):
    """Raised when a requested record does not exist."""

    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    """Raised when an operation conflicts with existing records or constraints."""

    status_code = 409
    code = "conflict"


# ---------------------------------------------------------------------------
# Validation & Formatting Helpers
# ---------------------------------------------------------------------------


def parse_amount_to_paise(value: Any, *, field: str = "amount") -> int:
    """Convert an INR rupee input (number or string) to positive integer paise."""
    if value is None or isinstance(value, bool):
        raise ValidationError(f"{field} is required and must be greater than zero.")

    raw = str(value).strip().replace("₹", "").replace(",", "").replace(" ", "")
    if not raw:
        raise ValidationError(f"{field} is required and must be greater than zero.")

    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise ValidationError(f"{field} must be a valid number.") from exc

    if not dec.is_finite() or dec <= 0:
        raise ValidationError(f"{field} must be greater than zero.")

    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValidationError(f"{field} can have at most 2 decimal places (paise).")

    paise = int(dec * 100)
    if paise <= 0:
        raise ValidationError(f"{field} must be at least ₹0.01.")
    return paise


def _parse_paise_int(value: Any, *, field: str = "amount_paise") -> int:
    """Validate an exact integer paise input (> 0)."""
    if value is None or isinstance(value, (bool, float)):
        raise ValidationError(f"{field} must be a positive integer.")
    if isinstance(value, str) and not value.strip().lstrip("+-").isdigit():
        raise ValidationError(f"{field} must be a positive integer.")
    try:
        paise = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field} must be a positive integer.") from exc
    if paise <= 0:
        raise ValidationError(f"{field} must be greater than zero.")
    return paise


def paise_to_rupees_str(paise: int) -> str:
    """Format integer paise as an exact decimal rupee string with 2 decimals."""
    return f"{Decimal(paise) / Decimal(100):.2f}"


def validate_date_str(value: Any, *, field: str = "date") -> Tuple[date, str]:
    """Validate YYYY-MM-DD string and return (date_obj, canonical_str)."""
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise ValidationError(f"{field} must be in YYYY-MM-DD format.")
    clean = value.strip()
    try:
        parsed = datetime.strptime(clean, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValidationError(f"{field} is not a valid calendar date.") from exc
    return parsed, parsed.isoformat()


def validate_month_key(value: Optional[str]) -> str:
    """Validate YYYY-MM month key (defaults to current local month if None/empty)."""
    if value is None or not str(value).strip():
        return date.today().strftime("%Y-%m")
    clean = str(value).strip()
    if not _MONTH_RE.match(clean):
        raise ValidationError("month must be in YYYY-MM format.")
    try:
        datetime.strptime(clean + "-01", "%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError("month is not a valid calendar month.") from exc
    return clean


def month_bounds(month_key: str) -> Tuple[date, date]:
    """Return (first_day, last_day) inclusive for a YYYY-MM month key."""
    year_str, month_str = month_key.split("-")
    year, month = int(year_str), int(month_str)
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def previous_month_key(month_key: str) -> str:
    """Return the YYYY-MM string preceding month_key."""
    first_day, _ = month_bounds(month_key)
    prev_last = first_day - timedelta(days=1)
    return prev_last.strftime("%Y-%m")


def validate_payment_method(value: Any) -> str:
    """Validate payment method case-insensitively and return canonical label."""
    if not isinstance(value, str) or not value.strip():
        return "UPI"
    lookup = {m.lower(): m for m in PAYMENT_METHODS}
    canonical = lookup.get(value.strip().lower())
    if not canonical:
        raise ValidationError(
            f"payment_method must be one of: {', '.join(PAYMENT_METHODS)}."
        )
    return canonical


def validate_frequency(value: Any) -> str:
    """Validate recurring frequency."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"frequency must be one of: {', '.join(RECURRING_FREQUENCIES)}.")
    clean = value.strip().lower()
    if clean not in RECURRING_FREQUENCIES:
        raise ValidationError(f"frequency must be one of: {', '.join(RECURRING_FREQUENCIES)}.")
    return clean


def _require_category(conn: sqlite3.Connection, category_id: Any) -> sqlite3.Row:
    try:
        cid = int(category_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("category_id must be a valid integer.") from exc
    row = conn.execute("SELECT * FROM categories WHERE id = ?", (cid,)).fetchone()
    if row is None:
        raise NotFoundError(f"Category {cid} not found.")
    return row


def _row_to_expense_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "amount_paise": row["amount_paise"],
        "amount_inr": paise_to_rupees_str(row["amount_paise"]),
        "category_id": row["category_id"],
        "category_name": row["category_name"],
        "category_color": row["category_color"],
        "category_icon": row["category_icon"],
        "payment_method": row["payment_method"],
        "expense_date": row["expense_date"],
        "merchant": row["merchant"],
        "note": row["note"],
        "recurring_rule_id": row["recurring_rule_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def list_categories(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Return all categories ordered with defaults first, then alphabetically."""
    rows = conn.execute(
        """
        SELECT c.*, COUNT(e.id) AS expense_count
        FROM categories c
        LEFT JOIN expenses e ON e.category_id = c.id
        GROUP BY c.id
        ORDER BY c.is_default DESC, LOWER(c.name) ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def create_category(
    conn: sqlite3.Connection,
    *,
    name: str,
    color: str = "#64748b",
    icon: str = "🏷️",
) -> Dict[str, Any]:
    """Create a custom category."""
    clean_name = (name or "").strip()
    if not clean_name or len(clean_name) > 48:
        raise ValidationError("Category name must be between 1 and 48 characters.")

    clean_color = (color or "#64748b").strip()
    if not _HEX_COLOR_RE.match(clean_color):
        raise ValidationError("Category color must be a 6-digit hex color like #3b82f6.")

    clean_icon = (icon or "🏷️").strip()[:8] or "🏷️"
    now = utc_now_iso()
    try:
        cur = conn.execute(
            """
            INSERT INTO categories (name, color, icon, is_default, created_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (clean_name, clean_color, clean_icon, now),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        raise ConflictError(f"Category '{clean_name}' already exists.") from exc

    row = conn.execute("SELECT *, 0 AS expense_count FROM categories WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def delete_category(conn: sqlite3.Connection, category_id: int) -> None:
    """Delete a custom category if it has no associated expenses or recurring rules."""
    row = _require_category(conn, category_id)
    if row["is_default"]:
        raise ConflictError("Default categories cannot be deleted.")

    in_expenses = conn.execute(
        "SELECT 1 FROM expenses WHERE category_id = ? LIMIT 1", (category_id,)
    ).fetchone()
    in_recurring = conn.execute(
        "SELECT 1 FROM recurring_rules WHERE category_id = ? LIMIT 1", (category_id,)
    ).fetchone()
    if in_expenses or in_recurring:
        raise ConflictError(
            "Cannot delete category while expenses or recurring rules still use it."
        )

    conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    conn.commit()


# ---------------------------------------------------------------------------
# Expenses CRUD & Search
# ---------------------------------------------------------------------------


def get_expense(conn: sqlite3.Connection, expense_id: int) -> Dict[str, Any]:
    """Fetch a single expense joined with category metadata."""
    row = conn.execute(
        """
        SELECT e.*, c.name AS category_name, c.color AS category_color, c.icon AS category_icon
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        WHERE e.id = ?
        """,
        (expense_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Expense {expense_id} not found.")
    return _row_to_expense_dict(row)


def create_expense(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and insert a new expense."""
    amount_paise = (
        _parse_paise_int(data["amount_paise"], field="amount_paise")
        if data.get("amount_paise") is not None
        and data.get("amount") is None
        and data.get("amount_inr") is None
        else parse_amount_to_paise(data.get("amount", data.get("amount_inr")))
    )

    cat = _require_category(conn, data.get("category_id"))
    payment_method = validate_payment_method(data.get("payment_method"))
    _, expense_date = validate_date_str(
        data.get("expense_date") or date.today().isoformat(),
        field="expense_date",
    )
    merchant = str(data.get("merchant") or "").strip()[:100]
    note = str(data.get("note") or "").strip()[:300]
    now = utc_now_iso()

    cur = conn.execute(
        """
        INSERT INTO expenses (
            amount_paise, category_id, payment_method, expense_date,
            merchant, note, recurring_rule_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
        """,
        (amount_paise, cat["id"], payment_method, expense_date, merchant, note, now, now),
    )
    conn.commit()
    return get_expense(conn, cur.lastrowid)


def update_expense(conn: sqlite3.Connection, expense_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and update an existing expense."""
    existing = get_expense(conn, expense_id)

    if "amount" in data or "amount_inr" in data or "amount_paise" in data:
        if data.get("amount_paise") is not None and "amount" not in data and "amount_inr" not in data:
            amount_paise = _parse_paise_int(data["amount_paise"], field="amount_paise")
        else:
            amount_paise = parse_amount_to_paise(data.get("amount", data.get("amount_inr")))
    else:
        amount_paise = existing["amount_paise"]

    category_id = (
        _require_category(conn, data["category_id"])["id"]
        if "category_id" in data
        else existing["category_id"]
    )
    payment_method = (
        validate_payment_method(data["payment_method"])
        if "payment_method" in data
        else existing["payment_method"]
    )
    expense_date = (
        validate_date_str(data["expense_date"], field="expense_date")[1]
        if "expense_date" in data
        else existing["expense_date"]
    )
    merchant = (
        str(data["merchant"] or "").strip()[:100]
        if "merchant" in data
        else existing["merchant"]
    )
    note = (
        str(data["note"] or "").strip()[:300]
        if "note" in data
        else existing["note"]
    )
    now = utc_now_iso()

    conn.execute(
        """
        UPDATE expenses
        SET amount_paise = ?, category_id = ?, payment_method = ?,
            expense_date = ?, merchant = ?, note = ?, updated_at = ?
        WHERE id = ?
        """,
        (amount_paise, category_id, payment_method, expense_date, merchant, note, now, expense_id),
    )
    conn.commit()
    return get_expense(conn, expense_id)


def delete_expense(conn: sqlite3.Connection, expense_id: int) -> None:
    """Delete an expense by ID."""
    cur = conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise NotFoundError(f"Expense {expense_id} not found.")


def _build_expense_where(filters: Dict[str, Any]) -> Tuple[str, List[Any]]:
    clauses: List[str] = []
    params: List[Any] = []

    if filters.get("month"):
        m_key = validate_month_key(filters["month"])
        start_d, end_d = month_bounds(m_key)
        clauses.append("e.expense_date >= ? AND e.expense_date <= ?")
        params.extend([start_d.isoformat(), end_d.isoformat()])

    if filters.get("start_date"):
        _, s_str = validate_date_str(filters["start_date"], field="start_date")
        clauses.append("e.expense_date >= ?")
        params.append(s_str)

    if filters.get("end_date"):
        _, e_str = validate_date_str(filters["end_date"], field="end_date")
        clauses.append("e.expense_date <= ?")
        params.append(e_str)

    if filters.get("category_id"):
        try:
            cid = int(filters["category_id"])
        except (TypeError, ValueError) as exc:
            raise ValidationError("category_id filter must be an integer.") from exc
        clauses.append("e.category_id = ?")
        params.append(cid)

    if filters.get("payment_method"):
        pm = validate_payment_method(filters["payment_method"])
        clauses.append("e.payment_method = ?")
        params.append(pm)

    if filters.get("min_amount") not in (None, ""):
        min_paise = parse_amount_to_paise(filters["min_amount"], field="min_amount")
        clauses.append("e.amount_paise >= ?")
        params.append(min_paise)

    if filters.get("max_amount") not in (None, ""):
        max_paise = parse_amount_to_paise(filters["max_amount"], field="max_amount")
        clauses.append("e.amount_paise <= ?")
        params.append(max_paise)

    q = (filters.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        clauses.append("(e.merchant LIKE ? OR e.note LIKE ? OR c.name LIKE ?)")
        params.extend([like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def list_expenses(conn: sqlite3.Connection, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Query expenses with filtering, sorting, pagination, and aggregate totals."""
    filters = filters or {}
    where_sql, params = _build_expense_where(filters)

    sort_map = {
        "expense_date": "e.expense_date",
        "amount_paise": "e.amount_paise",
        "amount": "e.amount_paise",
        "created_at": "e.created_at",
        "category": "c.name",
    }
    sort_col = sort_map.get(str(filters.get("sort_by") or "expense_date"), "e.expense_date")
    sort_dir = "ASC" if str(filters.get("sort_dir") or "desc").lower() == "asc" else "DESC"

    try:
        limit = max(1, min(500, int(filters.get("limit", 50))))
        offset = max(0, int(filters.get("offset", 0)))
    except (TypeError, ValueError) as exc:
        raise ValidationError("limit and offset must be integers.") from exc

    agg_row = conn.execute(
        f"""
        SELECT COUNT(*) AS total_count, COALESCE(SUM(e.amount_paise), 0) AS total_paise
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        {where_sql}
        """,
        params,
    ).fetchone()

    rows = conn.execute(
        f"""
        SELECT e.*, c.name AS category_name, c.color AS category_color, c.icon AS category_icon
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        {where_sql}
        ORDER BY {sort_col} {sort_dir}, e.id {sort_dir}
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()

    return {
        "items": [_row_to_expense_dict(r) for r in rows],
        "total_count": agg_row["total_count"],
        "total_paise": agg_row["total_paise"],
        "total_inr": paise_to_rupees_str(agg_row["total_paise"]),
        "limit": limit,
        "offset": offset,
    }


# ---------------------------------------------------------------------------
# Budgets & Alerts
# ---------------------------------------------------------------------------


def upsert_budget(
    conn: sqlite3.Connection,
    *,
    month_key: Optional[str],
    category_id: Optional[int],
    limit_amount: Any,
    alert_threshold_pct: int = 80,
) -> Dict[str, Any]:
    """Create or update an overall or category-specific monthly budget."""
    m_key = validate_month_key(month_key)
    limit_paise = parse_amount_to_paise(limit_amount, field="limit_amount")
    try:
        threshold = int(alert_threshold_pct)
    except (TypeError, ValueError) as exc:
        raise ValidationError("alert_threshold_pct must be an integer between 1 and 100.") from exc
    if not (1 <= threshold <= 100):
        raise ValidationError("alert_threshold_pct must be between 1 and 100.")

    cid: Optional[int] = None
    if category_id not in (None, "", "overall"):
        cid = _require_category(conn, category_id)["id"]

    now = utc_now_iso()
    if cid is None:
        existing = conn.execute(
            "SELECT id FROM budgets WHERE month_key = ? AND category_id IS NULL",
            (m_key,),
        ).fetchone()
    else:
        existing = conn.execute(
            "SELECT id FROM budgets WHERE month_key = ? AND category_id = ?",
            (m_key, cid),
        ).fetchone()

    if existing:
        conn.execute(
            """
            UPDATE budgets
            SET limit_paise = ?, alert_threshold_pct = ?, updated_at = ?
            WHERE id = ?
            """,
            (limit_paise, threshold, now, existing["id"]),
        )
        budget_id = existing["id"]
    else:
        cur = conn.execute(
            """
            INSERT INTO budgets (month_key, category_id, limit_paise, alert_threshold_pct, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (m_key, cid, limit_paise, threshold, now),
        )
        budget_id = cur.lastrowid
    conn.commit()

    all_budgets = get_budgets_status(conn, m_key)
    for item in all_budgets:
        if item["id"] == budget_id:
            return item
    raise NotFoundError("Budget could not be retrieved after save.")


def delete_budget(conn: sqlite3.Connection, budget_id: int) -> None:
    """Delete a budget configuration."""
    cur = conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise NotFoundError(f"Budget {budget_id} not found.")


def get_budgets_status(conn: sqlite3.Connection, month_key: Optional[str] = None) -> List[Dict[str, Any]]:
    """Compute spent, remaining, utilization percentage, and alert state for a month's budgets."""
    m_key = validate_month_key(month_key)
    start_d, end_d = month_bounds(m_key)
    start_str, end_str = start_d.isoformat(), end_d.isoformat()

    total_spent = conn.execute(
        """
        SELECT COALESCE(SUM(amount_paise), 0)
        FROM expenses
        WHERE expense_date >= ? AND expense_date <= ?
        """,
        (start_str, end_str),
    ).fetchone()[0]

    cat_rows = conn.execute(
        """
        SELECT category_id, COALESCE(SUM(amount_paise), 0) AS spent
        FROM expenses
        WHERE expense_date >= ? AND expense_date <= ?
        GROUP BY category_id
        """,
        (start_str, end_str),
    ).fetchall()
    cat_spent = {r["category_id"]: r["spent"] for r in cat_rows}

    budget_rows = conn.execute(
        """
        SELECT b.*, c.name AS category_name, c.color AS category_color, c.icon AS category_icon
        FROM budgets b
        LEFT JOIN categories c ON c.id = b.category_id
        WHERE b.month_key = ?
        ORDER BY (b.category_id IS NOT NULL) ASC, LOWER(COALESCE(c.name, '')) ASC
        """,
        (m_key,),
    ).fetchall()

    results: List[Dict[str, Any]] = []
    for row in budget_rows:
        spent_paise = total_spent if row["category_id"] is None else cat_spent.get(row["category_id"], 0)
        limit_paise = row["limit_paise"]
        remaining_paise = limit_paise - spent_paise
        utilization_pct = round((spent_paise / limit_paise) * 100, 1) if limit_paise > 0 else 0.0
        threshold = row["alert_threshold_pct"]

        if spent_paise >= limit_paise:
            status = "exceeded"
        elif utilization_pct >= threshold:
            status = "warning"
        else:
            status = "ok"

        results.append(
            {
                "id": row["id"],
                "month_key": row["month_key"],
                "category_id": row["category_id"],
                "category_name": row["category_name"] or "Overall Monthly Budget",
                "category_color": row["category_color"] or "#0ea5e9",
                "category_icon": row["category_icon"] or "🎯",
                "is_overall": row["category_id"] is None,
                "limit_paise": limit_paise,
                "limit_inr": paise_to_rupees_str(limit_paise),
                "spent_paise": spent_paise,
                "spent_inr": paise_to_rupees_str(spent_paise),
                "remaining_paise": remaining_paise,
                "remaining_inr": paise_to_rupees_str(remaining_paise),
                "utilization_pct": utilization_pct,
                "alert_threshold_pct": threshold,
                "status": status,
                "updated_at": row["updated_at"],
            }
        )
    return results


# ---------------------------------------------------------------------------
# Recurring Expenses
# ---------------------------------------------------------------------------


def _add_interval(current: date, frequency: str, anchor_day: int) -> date:
    if frequency == "daily":
        return current + timedelta(days=1)
    if frequency == "weekly":
        return current + timedelta(days=7)
    if frequency == "monthly":
        next_month = current.month + 1
        next_year = current.year + (1 if next_month > 12 else 0)
        if next_month > 12:
            next_month = 1
        last_day = calendar.monthrange(next_year, next_month)[1]
        return date(next_year, next_month, min(anchor_day, last_day))
    if frequency == "yearly":
        next_year = current.year + 1
        last_day = calendar.monthrange(next_year, current.month)[1]
        return date(next_year, current.month, min(anchor_day, last_day))
    raise ValidationError(f"Unsupported frequency: {frequency}")


def list_recurring_rules(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Return all recurring expense templates with category metadata."""
    rows = conn.execute(
        """
        SELECT r.*, c.name AS category_name, c.color AS category_color, c.icon AS category_icon
        FROM recurring_rules r
        JOIN categories c ON c.id = r.category_id
        ORDER BY r.is_active DESC, r.next_due_date ASC, r.id DESC
        """
    ).fetchall()
    return [
        {
            "id": r["id"],
            "amount_paise": r["amount_paise"],
            "amount_inr": paise_to_rupees_str(r["amount_paise"]),
            "category_id": r["category_id"],
            "category_name": r["category_name"],
            "category_color": r["category_color"],
            "category_icon": r["category_icon"],
            "payment_method": r["payment_method"],
            "merchant": r["merchant"],
            "note": r["note"],
            "frequency": r["frequency"],
            "start_date": r["start_date"],
            "next_due_date": r["next_due_date"],
            "end_date": r["end_date"],
            "is_active": bool(r["is_active"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


def create_recurring_rule(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    """Create a recurring expense rule and materialize if immediately due."""
    amount_paise = parse_amount_to_paise(data.get("amount", data.get("amount_inr")))
    cat = _require_category(conn, data.get("category_id"))
    payment_method = validate_payment_method(data.get("payment_method"))
    frequency = validate_frequency(data.get("frequency"))
    start_d, start_str = validate_date_str(
        data.get("start_date") or date.today().isoformat(),
        field="start_date",
    )
    end_str: Optional[str] = None
    if data.get("end_date"):
        end_d, end_str = validate_date_str(data["end_date"], field="end_date")
        if end_d < start_d:
            raise ValidationError("end_date cannot be earlier than start_date.")

    merchant = str(data.get("merchant") or "").strip()[:100]
    note = str(data.get("note") or "").strip()[:300]
    is_active = 1 if data.get("is_active", True) else 0
    now = utc_now_iso()

    cur = conn.execute(
        """
        INSERT INTO recurring_rules (
            amount_paise, category_id, payment_method, merchant, note,
            frequency, start_date, next_due_date, end_date, is_active,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            amount_paise,
            cat["id"],
            payment_method,
            merchant,
            note,
            frequency,
            start_str,
            start_str,
            end_str,
            is_active,
            now,
            now,
        ),
    )
    rule_id = cur.lastrowid
    conn.commit()

    if is_active and data.get("materialize_now", True):
        materialize_due_recurring_expenses(conn)

    for rule in list_recurring_rules(conn):
        if rule["id"] == rule_id:
            return rule
    raise NotFoundError("Recurring rule not found after creation.")


def update_recurring_rule(
    conn: sqlite3.Connection, rule_id: int, data: Dict[str, Any]
) -> Dict[str, Any]:
    """Update fields or active state of a recurring rule."""
    row = conn.execute("SELECT * FROM recurring_rules WHERE id = ?", (rule_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Recurring rule {rule_id} not found.")

    amount_paise = (
        parse_amount_to_paise(data.get("amount", data.get("amount_inr")))
        if ("amount" in data or "amount_inr" in data)
        else row["amount_paise"]
    )
    category_id = (
        _require_category(conn, data["category_id"])["id"]
        if "category_id" in data
        else row["category_id"]
    )
    payment_method = (
        validate_payment_method(data["payment_method"])
        if "payment_method" in data
        else row["payment_method"]
    )
    frequency = (
        validate_frequency(data["frequency"])
        if "frequency" in data
        else row["frequency"]
    )
    merchant = (
        str(data["merchant"] or "").strip()[:100]
        if "merchant" in data
        else row["merchant"]
    )
    note = str(data["note"] or "").strip()[:300] if "note" in data else row["note"]
    is_active = (
        (1 if data["is_active"] else 0) if "is_active" in data else row["is_active"]
    )
    next_due_date = (
        validate_date_str(data["next_due_date"], field="next_due_date")[1]
        if "next_due_date" in data
        else row["next_due_date"]
    )
    end_date = row["end_date"]
    if "end_date" in data:
        if data["end_date"]:
            end_d, end_date = validate_date_str(data["end_date"], field="end_date")
            start_d = datetime.strptime(row["start_date"], "%Y-%m-%d").date()
            if end_d < start_d:
                raise ValidationError("end_date cannot be earlier than start_date.")
        else:
            end_date = None

    now = utc_now_iso()
    conn.execute(
        """
        UPDATE recurring_rules
        SET amount_paise = ?, category_id = ?, payment_method = ?, merchant = ?,
            note = ?, frequency = ?, next_due_date = ?, end_date = ?,
            is_active = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            amount_paise,
            category_id,
            payment_method,
            merchant,
            note,
            frequency,
            next_due_date,
            end_date,
            is_active,
            now,
            rule_id,
        ),
    )
    conn.commit()

    for rule in list_recurring_rules(conn):
        if rule["id"] == rule_id:
            return rule
    raise NotFoundError(f"Recurring rule {rule_id} not found.")


def delete_recurring_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    """Delete a recurring rule (already-materialized expenses remain in ledger)."""
    cur = conn.execute("DELETE FROM recurring_rules WHERE id = ?", (rule_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise NotFoundError(f"Recurring rule {rule_id} not found.")


def materialize_due_recurring_expenses(
    conn: sqlite3.Connection, as_of_date: Optional[str] = None
) -> Dict[str, Any]:
    """Generate due expense entries for active recurring rules without creating duplicates."""
    as_of_d, as_of_str = (
        validate_date_str(as_of_date, field="as_of_date")
        if as_of_date
        else (date.today(), date.today().isoformat())
    )
    rules = conn.execute(
        """
        SELECT * FROM recurring_rules
        WHERE is_active = 1 AND next_due_date <= ?
        ORDER BY next_due_date ASC, id ASC
        """,
        (as_of_str,),
    ).fetchall()

    created_count = 0
    now = utc_now_iso()

    for rule in rules:
        start_d = datetime.strptime(rule["start_date"], "%Y-%m-%d").date()
        anchor_day = start_d.day
        due_d = datetime.strptime(rule["next_due_date"], "%Y-%m-%d").date()
        end_d = (
            datetime.strptime(rule["end_date"], "%Y-%m-%d").date()
            if rule["end_date"]
            else None
        )
        active_flag = rule["is_active"]

        steps = 0
        while due_d <= as_of_d and steps < _MAX_RECURRING_CATCHUP:
            if end_d is not None and due_d > end_d:
                active_flag = 0
                break

            due_str = due_d.isoformat()
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO expenses (
                    amount_paise, category_id, payment_method, expense_date,
                    merchant, note, recurring_rule_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule["amount_paise"],
                    rule["category_id"],
                    rule["payment_method"],
                    due_str,
                    rule["merchant"],
                    rule["note"] or f"Recurring ({rule['frequency']})",
                    rule["id"],
                    now,
                    now,
                ),
            )
            if cur.rowcount == 1:
                created_count += 1

            due_d = _add_interval(due_d, rule["frequency"], anchor_day)
            steps += 1
            if end_d is not None and due_d > end_d:
                active_flag = 0
                break

        conn.execute(
            """
            UPDATE recurring_rules
            SET next_due_date = ?, is_active = ?, updated_at = ?
            WHERE id = ?
            """,
            (due_d.isoformat(), active_flag, now, rule["id"]),
        )

    conn.commit()
    return {"created_count": created_count, "as_of_date": as_of_str}


# ---------------------------------------------------------------------------
# Dashboard Analytics
# ---------------------------------------------------------------------------


def get_dashboard_summary(
    conn: sqlite3.Connection,
    *,
    month_key: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute KPIs, category breakdown, daily trend, payment methods, and budget alerts."""
    m_key = validate_month_key(month_key)
    if start_date or end_date:
        m_start, m_end = month_bounds(m_key)
        s_d = validate_date_str(start_date, field="start_date")[0] if start_date else m_start
        e_d = validate_date_str(end_date, field="end_date")[0] if end_date else m_end
        if e_d < s_d:
            raise ValidationError("end_date cannot be earlier than start_date.")
        is_custom_range = True
    else:
        s_d, e_d = month_bounds(m_key)
        is_custom_range = False

    s_str, e_str = s_d.isoformat(), e_d.isoformat()

    kpis_row = conn.execute(
        """
        SELECT
            COUNT(*) AS transaction_count,
            COALESCE(SUM(amount_paise), 0) AS total_paise,
            COALESCE(MAX(amount_paise), 0) AS max_paise
        FROM expenses
        WHERE expense_date >= ? AND expense_date <= ?
        """,
        (s_str, e_str),
    ).fetchone()

    total_paise = kpis_row["total_paise"]
    tx_count = kpis_row["transaction_count"]

    today = date.today()
    if s_d <= today <= e_d:
        elapsed_days = (today - s_d).days + 1
    else:
        elapsed_days = (e_d - s_d).days + 1
    elapsed_days = max(1, elapsed_days)
    avg_daily_paise = round(total_paise / elapsed_days)

    prev_month = previous_month_key(m_key)
    p_start, p_end = month_bounds(prev_month)
    prev_total_paise = conn.execute(
        """
        SELECT COALESCE(SUM(amount_paise), 0)
        FROM expenses
        WHERE expense_date >= ? AND expense_date <= ?
        """,
        (p_start.isoformat(), p_end.isoformat()),
    ).fetchone()[0]

    mom_change_pct: Optional[float] = None
    if not is_custom_range and prev_total_paise > 0:
        mom_change_pct = round(((total_paise - prev_total_paise) / prev_total_paise) * 100, 1)

    cat_rows = conn.execute(
        """
        SELECT
            c.id AS category_id,
            c.name AS category_name,
            c.color AS category_color,
            c.icon AS category_icon,
            COUNT(e.id) AS count,
            COALESCE(SUM(e.amount_paise), 0) AS total_paise
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        WHERE e.expense_date >= ? AND e.expense_date <= ?
        GROUP BY c.id
        ORDER BY total_paise DESC, LOWER(c.name) ASC
        """,
        (s_str, e_str),
    ).fetchall()

    by_category = [
        {
            "category_id": r["category_id"],
            "category_name": r["category_name"],
            "category_color": r["category_color"],
            "category_icon": r["category_icon"],
            "count": r["count"],
            "total_paise": r["total_paise"],
            "total_inr": paise_to_rupees_str(r["total_paise"]),
            "share_pct": round((r["total_paise"] / total_paise) * 100, 1) if total_paise > 0 else 0.0,
        }
        for r in cat_rows
    ]

    day_rows = conn.execute(
        """
        SELECT expense_date, COALESCE(SUM(amount_paise), 0) AS total_paise, COUNT(*) AS count
        FROM expenses
        WHERE expense_date >= ? AND expense_date <= ?
        GROUP BY expense_date
        ORDER BY expense_date ASC
        """,
        (s_str, e_str),
    ).fetchall()
    day_map = {r["expense_date"]: (r["total_paise"], r["count"]) for r in day_rows}

    daily_trend: List[Dict[str, Any]] = []
    span_days = (e_d - s_d).days + 1
    if span_days <= 93:
        cursor = s_d
        while cursor <= e_d:
            d_str = cursor.isoformat()
            d_paise, d_cnt = day_map.get(d_str, (0, 0))
            daily_trend.append(
                {
                    "date": d_str,
                    "label": cursor.strftime("%d %b"),
                    "total_paise": d_paise,
                    "total_inr": paise_to_rupees_str(d_paise),
                    "count": d_cnt,
                }
            )
            cursor += timedelta(days=1)
    else:
        for d_str, (d_paise, d_cnt) in day_map.items():
            cursor = datetime.strptime(d_str, "%Y-%m-%d").date()
            daily_trend.append(
                {
                    "date": d_str,
                    "label": cursor.strftime("%d %b"),
                    "total_paise": d_paise,
                    "total_inr": paise_to_rupees_str(d_paise),
                    "count": d_cnt,
                }
            )

    pm_rows = conn.execute(
        """
        SELECT payment_method, COUNT(*) AS count, COALESCE(SUM(amount_paise), 0) AS total_paise
        FROM expenses
        WHERE expense_date >= ? AND expense_date <= ?
        GROUP BY payment_method
        ORDER BY total_paise DESC
        """,
        (s_str, e_str),
    ).fetchall()
    by_payment_method = [
        {
            "payment_method": r["payment_method"],
            "count": r["count"],
            "total_paise": r["total_paise"],
            "total_inr": paise_to_rupees_str(r["total_paise"]),
            "share_pct": round((r["total_paise"] / total_paise) * 100, 1) if total_paise > 0 else 0.0,
        }
        for r in pm_rows
    ]

    budgets = get_budgets_status(conn, m_key)
    overall_budget = next((b for b in budgets if b["is_overall"]), None)
    alerts = [b for b in budgets if b["status"] in ("warning", "exceeded")]

    recent_rows = conn.execute(
        """
        SELECT e.*, c.name AS category_name, c.color AS category_color, c.icon AS category_icon
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        WHERE e.expense_date >= ? AND e.expense_date <= ?
        ORDER BY e.expense_date DESC, e.id DESC
        LIMIT 6
        """,
        (s_str, e_str),
    ).fetchall()

    return {
        "month_key": m_key,
        "start_date": s_str,
        "end_date": e_str,
        "is_custom_range": is_custom_range,
        "kpis": {
            "total_paise": total_paise,
            "total_inr": paise_to_rupees_str(total_paise),
            "transaction_count": tx_count,
            "avg_daily_paise": avg_daily_paise,
            "avg_daily_inr": paise_to_rupees_str(avg_daily_paise),
            "max_paise": kpis_row["max_paise"],
            "max_inr": paise_to_rupees_str(kpis_row["max_paise"]),
            "prev_month_paise": prev_total_paise,
            "mom_change_pct": mom_change_pct,
        },
        "overall_budget": overall_budget,
        "budgets": budgets,
        "alerts": alerts,
        "by_category": by_category,
        "daily_trend": daily_trend,
        "by_payment_method": by_payment_method,
        "recent_expenses": [_row_to_expense_dict(r) for r in recent_rows],
    }


# ---------------------------------------------------------------------------
# CSV & JSON Export / Import
# ---------------------------------------------------------------------------


def export_expenses_csv(conn: sqlite3.Connection, filters: Optional[Dict[str, Any]] = None) -> str:
    """Export matching expenses as a UTF-8 CSV string."""
    where_sql, params = _build_expense_where(filters or {})
    rows = conn.execute(
        f"""
        SELECT e.*, c.name AS category_name
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        {where_sql}
        ORDER BY e.expense_date DESC, e.id DESC
        """,
        params,
    ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "id",
            "expense_date",
            "amount_inr",
            "category",
            "payment_method",
            "merchant",
            "note",
            "recurring_rule_id",
            "created_at",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["id"],
                r["expense_date"],
                paise_to_rupees_str(r["amount_paise"]),
                r["category_name"],
                r["payment_method"],
                r["merchant"],
                r["note"],
                r["recurring_rule_id"] or "",
                r["created_at"],
            ]
        )
    return buf.getvalue()


def export_expenses_json(conn: sqlite3.Connection, filters: Optional[Dict[str, Any]] = None) -> str:
    """Export matching expenses along with categories, budgets, and recurring rules as JSON."""
    where_sql, params = _build_expense_where(filters or {})
    rows = conn.execute(
        f"""
        SELECT e.*, c.name AS category_name, c.color AS category_color, c.icon AS category_icon
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        {where_sql}
        ORDER BY e.expense_date DESC, e.id DESC
        """,
        params,
    ).fetchall()

    bundle = {
        "exported_at": utc_now_iso(),
        "currency": "INR",
        "expenses": [_row_to_expense_dict(r) for r in rows],
        "categories": list_categories(conn),
        "recurring_rules": list_recurring_rules(conn),
    }
    return json.dumps(bundle, indent=2, ensure_ascii=False)


def _parse_import_rows(format_name: str, content: str) -> List[Dict[str, Any]]:
    fmt = (format_name or "").strip().lower()
    if fmt == "csv":
        if not content or not content.strip():
            raise ValidationError("CSV content is empty.")
        reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
        if not reader.fieldnames:
            raise ValidationError("CSV header row is missing.")
        rows: List[Dict[str, Any]] = []
        for raw_row in reader:
            normalized = {str(k).strip().lower(): (v or "").strip() for k, v in raw_row.items() if k is not None}
            rows.append(normalized)
        return rows

    if fmt == "json":
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Invalid JSON: {exc.msg}") from exc
        if isinstance(parsed, dict) and isinstance(parsed.get("expenses"), list):
            items = parsed["expenses"]
        elif isinstance(parsed, list):
            items = parsed
        else:
            raise ValidationError("JSON must be an array of expense objects or an export bundle with 'expenses'.")
        return [{str(k).strip().lower(): v for k, v in item.items()} for item in items if isinstance(item, dict)]

    raise ValidationError("format must be 'csv' or 'json'.")


def import_expenses(
    conn: sqlite3.Connection,
    *,
    format_name: str,
    content: str,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Validate and import expenses from CSV or JSON content."""
    raw_rows = _parse_import_rows(format_name, content)
    if not raw_rows:
        raise ValidationError("No expense rows found to import.")

    existing_cats = conn.execute("SELECT id, name FROM categories").fetchall()
    cat_lookup = {r["name"].strip().lower(): r["id"] for r in existing_cats}

    valid_records: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    new_categories: List[str] = []
    seen_new_cats = set()

    for idx, row in enumerate(raw_rows, start=1):
        try:
            date_val = row.get("expense_date") or row.get("date")
            _, clean_date = validate_date_str(date_val, field="expense_date")

            if row.get("amount_paise") not in (None, "") and row.get("amount_inr") in (None, "") and row.get("amount") in (None, ""):
                amount_paise = int(row["amount_paise"])
                if amount_paise <= 0:
                    raise ValidationError("amount_paise must be positive.")
            else:
                amt_val = row.get("amount_inr") if row.get("amount_inr") not in (None, "") else row.get("amount")
                amount_paise = parse_amount_to_paise(amt_val, field="amount")

            cat_name = str(row.get("category") or row.get("category_name") or "Other").strip() or "Other"
            if len(cat_name) > 48:
                raise ValidationError("category name exceeds 48 characters.")
            cat_key = cat_name.lower()
            if cat_key not in cat_lookup and cat_key not in seen_new_cats:
                seen_new_cats.add(cat_key)
                new_categories.append(cat_name)

            pm = validate_payment_method(row.get("payment_method") or "UPI")
            merchant = str(row.get("merchant") or "").strip()[:100]
            note = str(row.get("note") or "").strip()[:300]

            valid_records.append(
                {
                    "row_number": idx,
                    "expense_date": clean_date,
                    "amount_paise": amount_paise,
                    "amount_inr": paise_to_rupees_str(amount_paise),
                    "category_name": cat_name,
                    "payment_method": pm,
                    "merchant": merchant,
                    "note": note,
                }
            )
        except (ValidationError, ValueError, TypeError) as exc:
            msg = exc.message if isinstance(exc, AppError) else str(exc)
            errors.append({"row_number": idx, "error": msg})

    if dry_run:
        return {
            "dry_run": True,
            "total_rows": len(raw_rows),
            "valid_count": len(valid_records),
            "error_count": len(errors),
            "errors": errors[:25],
            "new_categories": new_categories,
            "preview": valid_records[:10],
        }

    if errors:
        raise ValidationError(
            f"Import aborted: {len(errors)} row(s) failed validation.",
            details={"errors": errors[:25]},
        )

    now = utc_now_iso()
    palette = ("#0ea5e9", "#10b981", "#f59e0b", "#8b5cf6", "#ec4899", "#14b8a6")
    for idx_cat, cat_name in enumerate(new_categories):
        cur = conn.execute(
            """
            INSERT INTO categories (name, color, icon, is_default, created_at)
            VALUES (?, ?, '🏷️', 0, ?)
            """,
            (cat_name, palette[idx_cat % len(palette)], now),
        )
        cat_lookup[cat_name.lower()] = cur.lastrowid

    conn.executemany(
        """
        INSERT INTO expenses (
            amount_paise, category_id, payment_method, expense_date,
            merchant, note, recurring_rule_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
        """,
        [
            (
                rec["amount_paise"],
                cat_lookup[rec["category_name"].lower()],
                rec["payment_method"],
                rec["expense_date"],
                rec["merchant"],
                rec["note"],
                now,
                now,
            )
            for rec in valid_records
        ],
    )
    conn.commit()

    return {
        "dry_run": False,
        "imported_count": len(valid_records),
        "new_categories": new_categories,
    }


def seed_demo_data(
    conn: sqlite3.Connection,
    *,
    month_key: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Populate realistic sample INR expenses, budgets, and recurring rules for demonstration."""
    existing_count = conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0]
    if existing_count > 0 and not force:
        raise ConflictError("Sample data can only be loaded when the expense ledger is empty.")

    m_key = validate_month_key(month_key)
    prev_m_key = previous_month_key(m_key)
    m_start, m_end = month_bounds(m_key)
    p_start, p_end = month_bounds(prev_m_key)

    today = date.today()
    max_day_in_month = min(today.day, m_end.day) if (m_start <= today <= m_end) else m_end.day

    cat_rows = conn.execute("SELECT id, name FROM categories").fetchall()
    cat_map = {r["name"].strip().lower(): r["id"] for r in cat_rows}
    fallback_id = cat_map.get("other") or cat_rows[0]["id"]

    def cid(name: str) -> int:
        return cat_map.get(name.strip().lower(), fallback_id)

    def clamped_date(start_d: date, end_d: date, target_day: int) -> str:
        day = max(1, min(target_day, end_d.day))
        return date(start_d.year, start_d.month, day).isoformat()

    # Spread current-month items cleanly between day 1 and max_day_in_month
    def cur_date(pct: float) -> str:
        day = max(1, min(max_day_in_month, round(1 + (max_day_in_month - 1) * pct)))
        return date(m_start.year, m_start.month, day).isoformat()

    sample_current = [
        ("14500.00", "Rent & Housing", "Net Banking", cur_date(0.02), "Prestige Residency", "Monthly apartment rent"),
        ("1850.00", "Groceries", "UPI", cur_date(0.08), "BigBasket", "Weekly staples & fresh produce"),
        ("999.00", "Bills & Utilities", "UPI", cur_date(0.14), "Airtel Fiber", "1 Gbps home broadband"),
        ("340.00", "Food & Dining", "UPI", cur_date(0.20), "Third Wave Coffee", "Iced latte & croissant"),
        ("2450.00", "Transport & Fuel", "Credit Card", cur_date(0.27), "IndianOil", "Full tank petrol"),
        ("649.00", "Subscriptions", "Credit Card", cur_date(0.34), "Netflix India", "Monthly 4K plan"),
        ("1290.00", "Health & Medical", "UPI", cur_date(0.41), "Apollo Pharmacy", "Vitamins & prescriptions"),
        ("2199.00", "Shopping", "Credit Card", cur_date(0.49), "Myntra", "Running t-shirts"),
        ("780.00", "Food & Dining", "UPI", cur_date(0.56), "Swiggy", "Dinner bowl order"),
        ("1420.00", "Groceries", "Wallet", cur_date(0.64), "Blinkit", "Dairy, fruits & snacks"),
        ("480.00", "Transport & Fuel", "UPI", cur_date(0.71), "Uber India", "Airport cab ride"),
        ("920.00", "Entertainment", "Debit Card", cur_date(0.79), "PVR Cinemas", "Weekend movie & popcorn"),
        ("1680.00", "Bills & Utilities", "Net Banking", cur_date(0.86), "BESCOM", "Monthly electricity bill"),
        ("540.00", "Food & Dining", "Cash", cur_date(0.93), "MTR", "Masala dosa & filter coffee"),
        ("1150.00", "Groceries", "UPI", cur_date(1.0), "DMart", "Household & pantry refill"),
    ]

    sample_prev = [
        ("14500.00", "Rent & Housing", "Net Banking", clamped_date(p_start, p_end, 2), "Prestige Residency", "Monthly apartment rent"),
        ("2600.00", "Groceries", "UPI", clamped_date(p_start, p_end, 6), "BigBasket", "Monthly staples"),
        ("2100.00", "Transport & Fuel", "Credit Card", clamped_date(p_start, p_end, 11), "Shell Fuel", "Petrol refill"),
        ("1950.00", "Bills & Utilities", "Net Banking", clamped_date(p_start, p_end, 15), "BESCOM & Airtel", "Power and fiber"),
        ("1840.00", "Food & Dining", "UPI", clamped_date(p_start, p_end, 19), "Zomato", "Weekend dinner"),
        ("3200.00", "Travel", "Credit Card", clamped_date(p_start, p_end, 24), "IRCTC", "Intercity train tickets"),
        ("1499.00", "Shopping", "Debit Card", clamped_date(p_start, p_end, 27), "Amazon India", "Desk accessories"),
    ]

    now = utc_now_iso()
    rows_to_insert = []
    for amt_str, cat_name, pm, exp_date, merchant, note in [*sample_prev, *sample_current]:
        rows_to_insert.append(
            (
                parse_amount_to_paise(amt_str),
                cid(cat_name),
                pm,
                exp_date,
                merchant,
                note,
                None,
                now,
                now,
            )
        )

    conn.executemany(
        """
        INSERT INTO expenses (
            amount_paise, category_id, payment_method, expense_date,
            merchant, note, recurring_rule_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows_to_insert,
    )
    conn.commit()

    budget_specs = [
        (None, "35000.00", 80),
        (cid("Groceries"), "5000.00", 80),
        (cid("Food & Dining"), "2000.00", 75),
        (cid("Shopping"), "3000.00", 80),
    ]
    for b_cid, limit_amt, thresh in budget_specs:
        upsert_budget(
            conn,
            month_key=m_key,
            category_id=b_cid,
            limit_amount=limit_amt,
            alert_threshold_pct=thresh,
        )

    next_month_start = (m_end + timedelta(days=1)).isoformat()
    create_recurring_rule(
        conn,
        {
            "amount": "14500.00",
            "category_id": cid("Rent & Housing"),
            "payment_method": "Net Banking",
            "frequency": "monthly",
            "start_date": next_month_start,
            "merchant": "Prestige Residency",
            "note": "Monthly apartment rent",
            "materialize_now": False,
        },
    )
    create_recurring_rule(
        conn,
        {
            "amount": "649.00",
            "category_id": cid("Subscriptions"),
            "payment_method": "Credit Card",
            "frequency": "monthly",
            "start_date": next_month_start,
            "merchant": "Netflix India",
            "note": "Monthly streaming plan",
            "materialize_now": False,
        },
    )

    return {
        "month_key": m_key,
        "created_expenses": len(rows_to_insert),
        "created_budgets": len(budget_specs),
        "created_recurring": 2,
    }
