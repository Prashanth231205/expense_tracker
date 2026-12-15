# RupeeLedger — Expense Tracker (HTML/CSS/JS + SQLite)

A local-first personal expense tracking web application built with **HTML, CSS, JavaScript**, and a zero-dependency **Python 3.12 + SQLite** backend (`INR ₹` default currency).

---

## Screenshots

### Overview Dashboard
![RupeeLedger Overview Dashboard](docs/screenshots/overview.png)

### Expenses Ledger & Quick Add
![RupeeLedger Expenses Ledger](docs/screenshots/ledger.png)

---

## Features

- **Expense Recording (CRUD)**: Quick-add bar and modal with `₹` amounts stored as exact integer paise, categories, payment methods (`UPI`, `Cash`, `Credit Card`, `Debit Card`, `Net Banking`, `Wallet`, `Other`), merchant, and notes.
- **Interactive Dashboard & Charts**: Monthly/custom-range KPI summary cards, category breakdown donut chart, daily spend bar chart with average line & peak readout, and payment method breakdown.
- **Monthly Budgets & Alerts**: Overall monthly budget plus per-category limits with configurable warning threshold alerts (default 80%) and exceeded alerts (100%).
- **Recurring Expenses**: Daily, weekly, monthly, and yearly recurring templates that materialize due entries automatically without duplication.
- **Search & Multi-Filter Ledger**: Instant search, date presets, category/payment/amount filters, column sorting, and pagination.
- **CSV & JSON Export / Import**: Download filtered or full expense data and import CSV/JSON files with dry-run validation preview.

---

## Project Structure

```text
expense tracker/
├── backend/
│   ├── __init__.py
│   ├── db.py            # SQLite schema, indexes & default categories
│   ├── services.py      # Business logic, budgets, recurring & CSV/JSON I/O
│   └── server.py        # ThreadingHTTPServer REST API & static file server
├── static/
│   ├── index.html
│   ├── styles.css
│   └── js/              # api.js, charts.js, app.js
├── tests/               # Unit & HTTP integration tests
├── docs/screenshots/    # Demo screenshots for README
├── run.py               # CLI entry point
└── start_app.bat        # Windows double-click launcher
```

---

## Quick Start

1. Double-click **`start_app.bat`** (Windows), **or** run from a terminal:
   ```powershell
   python run.py --open
   ```
2. Open `http://127.0.0.1:8000` in your browser.
3. All data is stored locally in `data/expenses.sqlite` (created automatically on first launch).

### Optional CLI Flags

```powershell
python run.py --host 127.0.0.1 --port 8000 --db data/expenses.sqlite --open
```

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
