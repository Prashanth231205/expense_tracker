"""HTTP integration tests for the ThreadingHTTPServer REST API and static assets."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from backend.server import create_server


class ApiIntegrationTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "api_test.sqlite"
        self.server = create_server(host="127.0.0.1", port=0, db_path=self.db_path, quiet=True)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp_dir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Any, Dict[str, str]]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                body = json.loads(raw.decode("utf-8")) if "application/json" in ctype else raw.decode("utf-8")
                return resp.status, body, dict(resp.headers)
        except urllib.error.HTTPError as err:
            raw = err.read()
            ctype = err.headers.get("Content-Type", "")
            body = json.loads(raw.decode("utf-8")) if "application/json" in ctype else raw.decode("utf-8")
            return err.code, body, dict(err.headers)

    def test_static_files_and_health(self) -> None:
        status, html, _ = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("RupeeLedger", html)

        status_css, _, _ = self._request("GET", "/styles.css")
        self.assertEqual(status_css, 200)

        status_trav, _, _ = self._request("GET", "/../run.py")
        self.assertIn(status_trav, (403, 404))

        status_h, health, _ = self._request("GET", "/api/health")
        self.assertEqual(status_h, 200)
        self.assertEqual(health["status"], "ok")

        status_m, meta, _ = self._request("GET", "/api/meta")
        self.assertEqual(status_m, 200)
        self.assertEqual(meta["currency"], "INR")
        self.assertIn("UPI", meta["payment_methods"])

    def test_expenses_budgets_recurring_and_io_endpoints(self) -> None:
        _, cats_res, _ = self._request("GET", "/api/categories")
        cat_id = cats_res["items"][0]["id"]

        # Create custom category + duplicate conflict
        s_cat, custom_cat, _ = self._request(
            "POST", "/api/categories", {"name": "Gifts", "color": "#ec4899", "icon": "🎁"}
        )
        self.assertEqual(s_cat, 201)
        s_dup, _, _ = self._request("POST", "/api/categories", {"name": "gifts"})
        self.assertEqual(s_dup, 409)

        # Validation error on bad amount_paise returns 400 (not 500)
        s_bad, bad_body, _ = self._request(
            "POST",
            "/api/expenses",
            {"amount_paise": "not-an-int", "category_id": cat_id, "expense_date": "2026-04-01"},
        )
        self.assertEqual(s_bad, 400)
        self.assertEqual(bad_body["error"]["code"], "validation_error")

        # Create, update, list, delete expense
        s_create, created, _ = self._request(
            "POST",
            "/api/expenses",
            {
                "amount": "350.75",
                "category_id": cat_id,
                "payment_method": "UPI",
                "expense_date": "2026-04-10",
                "merchant": "Swiggy",
            },
        )
        self.assertEqual(s_create, 201)
        self.assertEqual(created["amount_paise"], 35075)

        s_upd, updated, _ = self._request(
            "PUT", f"/api/expenses/{created['id']}", {"amount": "400.00", "note": "Dinner"}
        )
        self.assertEqual(s_upd, 200)
        self.assertEqual(updated["amount_paise"], 40000)

        # Budget upsert and alert status
        s_bud, budget, _ = self._request(
            "PUT",
            "/api/budgets",
            {"month_key": "2026-04", "category_id": None, "limit_amount": "500.00", "alert_threshold_pct": 80},
        )
        self.assertEqual(s_bud, 200)
        self.assertEqual(budget["status"], "warning")

        s_dash, dash, _ = self._request("GET", "/api/dashboard?month=2026-04")
        self.assertEqual(s_dash, 200)
        self.assertEqual(dash["kpis"]["total_paise"], 40000)
        self.assertEqual(len(dash["alerts"]), 1)

        # Recurring rule creation & processing
        s_rec, rec, _ = self._request(
            "POST",
            "/api/recurring",
            {
                "amount": "199.00",
                "category_id": custom_cat["id"],
                "payment_method": "Credit Card",
                "frequency": "monthly",
                "start_date": "2026-04-01",
                "materialize_now": False,
            },
        )
        self.assertEqual(s_rec, 201)

        s_proc, proc_res, _ = self._request(
            "POST", "/api/recurring/process", {"as_of_date": "2026-04-10"}
        )
        self.assertEqual(s_proc, 200)
        self.assertEqual(proc_res["created_count"], 1)

        # Export CSV and JSON
        s_csv, csv_text, csv_hdrs = self._request("GET", "/api/export?format=csv")
        self.assertEqual(s_csv, 200)
        self.assertIn("text/csv", csv_hdrs.get("Content-Type", ""))
        self.assertIn("400.00", csv_text)

        s_json, json_bundle, _ = self._request("GET", "/api/export?format=json")
        self.assertEqual(s_json, 200)
        self.assertEqual(len(json_bundle["expenses"]), 2)

        # Import dry-run & commit
        s_imp, imp_res, _ = self._request(
            "POST",
            "/api/import",
            {
                "format": "csv",
                "content": "expense_date,amount_inr,category,payment_method,merchant,note\n2026-04-11,90.00,Groceries,Cash,Shop,Milk",
                "dry_run": False,
            },
        )
        self.assertEqual(s_imp, 200)
        self.assertEqual(imp_res["imported_count"], 1)

        # Clean up expense, budget, recurring
        s_del, _, _ = self._request("DELETE", f"/api/expenses/{created['id']}")
        self.assertEqual(s_del, 200)
        self.assertEqual(self._request("DELETE", f"/api/budgets/{budget['id']}")[0], 200)
        self.assertEqual(self._request("DELETE", f"/api/recurring/{rec['id']}")[0], 200)

    def test_demo_seed_endpoint(self) -> None:
        s_ok, body, _ = self._request("POST", "/api/demo/seed", {"month_key": "2026-04"})
        self.assertEqual(s_ok, 201)
        self.assertGreater(body["created_expenses"], 10)

        s_conflict, err_body, _ = self._request("POST", "/api/demo/seed", {"month_key": "2026-04"})
        self.assertEqual(s_conflict, 409)
        self.assertEqual(err_body["error"]["code"], "conflict")


if __name__ == "__main__":
    unittest.main()
