"""Zero-dependency ThreadingHTTPServer serving static assets and JSON REST APIs."""

from __future__ import annotations

import json
import mimetypes
import re
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from . import services
from .db import (
    DEFAULT_DB_PATH,
    PAYMENT_METHODS,
    PROJECT_ROOT,
    RECURRING_FREQUENCIES,
    get_connection,
    init_db,
)

STATIC_DIR = PROJECT_ROOT / "static"
MAX_BODY_BYTES = 5 * 1024 * 1024

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

_EXPENSE_ID_RE = re.compile(r"^/api/expenses/(\d+)$")
_CATEGORY_ID_RE = re.compile(r"^/api/categories/(\d+)$")
_BUDGET_ID_RE = re.compile(r"^/api/budgets/(\d+)$")
_RECURRING_ID_RE = re.compile(r"^/api/recurring/(\d+)$")


class ExpenseTrackerServer(ThreadingHTTPServer):
    """HTTP server carrying database path and static root configuration."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        db_path: Path | str = DEFAULT_DB_PATH,
        static_dir: Path = STATIC_DIR,
    ) -> None:
        self.db_path = db_path
        self.static_dir = static_dir.resolve()
        super().__init__(server_address, ExpenseRequestHandler)


class ExpenseRequestHandler(BaseHTTPRequestHandler):
    """REST API and static file request handler."""

    server: ExpenseTrackerServer

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress noisy stderr logs during tests while keeping standard output tidy."""
        if getattr(self.server, "quiet", False):
            return
        super().log_message(format, *args)

    def _send_bytes(
        self,
        status: int,
        payload: bytes,
        content_type: str,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for key, val in extra_headers.items():
                self.send_header(key, val)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_error_json(
        self, status: int, code: str, message: str, details: Any = None
    ) -> None:
        err: Dict[str, Any] = {"code": code, "message": message}
        if details is not None:
            err["details"] = details
        self._send_json(status, {"error": err})

    def _read_json_body(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return {}
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise services.ValidationError("Invalid Content-Length header.") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise services.ValidationError("Request payload exceeds maximum allowed size.")
        if length == 0:
            return {}
        raw_bytes = self.rfile.read(length)
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise services.ValidationError("Request body must be valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise services.ValidationError("JSON body must be an object.")
        return parsed

    @staticmethod
    def _single_query_params(query_str: str) -> Dict[str, str]:
        parsed = parse_qs(query_str, keep_blank_values=False)
        return {k: v[0] for k, v in parsed.items() if v}

    def _serve_static(self, req_path: str) -> None:
        clean_path = unquote(req_path.lstrip("/"))
        if not clean_path:
            clean_path = "index.html"
        target = (self.server.static_dir / clean_path).resolve()
        try:
            target.relative_to(self.server.static_dir)
        except ValueError:
            self._send_error_json(HTTPStatus.FORBIDDEN, "forbidden", "Access denied.")
            return

        if target.is_dir():
            target = (target / "index.html").resolve()
        if not target.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "File not found.")
            return

        ext = target.suffix.lower()
        ctype = _CONTENT_TYPES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._send_bytes(HTTPStatus.OK, target.read_bytes(), ctype)

    def _handle_api(self, method: str, path: str, query_str: str) -> None:
        q = self._single_query_params(query_str)

        with closing(get_connection(self.server.db_path)) as conn:
            if method == "GET" and path == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "ok"})
                return

            if method == "GET" and path == "/api/meta":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "currency": "INR",
                        "currency_symbol": "₹",
                        "locale": "en-IN",
                        "payment_methods": list(PAYMENT_METHODS),
                        "recurring_frequencies": list(RECURRING_FREQUENCIES),
                    },
                )
                return

            if method == "GET" and path == "/api/dashboard":
                data = services.get_dashboard_summary(
                    conn,
                    month_key=q.get("month"),
                    start_date=q.get("start_date"),
                    end_date=q.get("end_date"),
                )
                self._send_json(HTTPStatus.OK, data)
                return

            if path == "/api/expenses":
                if method == "GET":
                    self._send_json(HTTPStatus.OK, services.list_expenses(conn, q))
                    return
                if method == "POST":
                    body = self._read_json_body()
                    created = services.create_expense(conn, body)
                    self._send_json(HTTPStatus.CREATED, created)
                    return

            if m := _EXPENSE_ID_RE.match(path):
                expense_id = int(m.group(1))
                if method == "GET":
                    self._send_json(HTTPStatus.OK, services.get_expense(conn, expense_id))
                    return
                if method == "PUT":
                    body = self._read_json_body()
                    self._send_json(HTTPStatus.OK, services.update_expense(conn, expense_id, body))
                    return
                if method == "DELETE":
                    services.delete_expense(conn, expense_id)
                    self._send_json(HTTPStatus.OK, {"deleted": True, "id": expense_id})
                    return

            if path == "/api/categories":
                if method == "GET":
                    self._send_json(HTTPStatus.OK, {"items": services.list_categories(conn)})
                    return
                if method == "POST":
                    body = self._read_json_body()
                    created = services.create_category(
                        conn,
                        name=body.get("name", ""),
                        color=body.get("color", "#64748b"),
                        icon=body.get("icon", "🏷️"),
                    )
                    self._send_json(HTTPStatus.CREATED, created)
                    return

            if m := _CATEGORY_ID_RE.match(path):
                category_id = int(m.group(1))
                if method == "DELETE":
                    services.delete_category(conn, category_id)
                    self._send_json(HTTPStatus.OK, {"deleted": True, "id": category_id})
                    return

            if path == "/api/budgets":
                if method == "GET":
                    items = services.get_budgets_status(conn, q.get("month"))
                    self._send_json(HTTPStatus.OK, {"items": items})
                    return
                if method == "PUT":
                    body = self._read_json_body()
                    saved = services.upsert_budget(
                        conn,
                        month_key=body.get("month_key") or body.get("month"),
                        category_id=body.get("category_id"),
                        limit_amount=body.get("limit_amount", body.get("limit_inr")),
                        alert_threshold_pct=body.get("alert_threshold_pct", 80),
                    )
                    self._send_json(HTTPStatus.OK, saved)
                    return

            if m := _BUDGET_ID_RE.match(path):
                budget_id = int(m.group(1))
                if method == "DELETE":
                    services.delete_budget(conn, budget_id)
                    self._send_json(HTTPStatus.OK, {"deleted": True, "id": budget_id})
                    return

            if path == "/api/recurring":
                if method == "GET":
                    self._send_json(HTTPStatus.OK, {"items": services.list_recurring_rules(conn)})
                    return
                if method == "POST":
                    body = self._read_json_body()
                    created = services.create_recurring_rule(conn, body)
                    self._send_json(HTTPStatus.CREATED, created)
                    return

            if path == "/api/recurring/process" and method == "POST":
                body = self._read_json_body()
                result = services.materialize_due_recurring_expenses(
                    conn, as_of_date=body.get("as_of_date")
                )
                self._send_json(HTTPStatus.OK, result)
                return

            if m := _RECURRING_ID_RE.match(path):
                rule_id = int(m.group(1))
                if method == "PUT":
                    body = self._read_json_body()
                    self._send_json(
                        HTTPStatus.OK, services.update_recurring_rule(conn, rule_id, body)
                    )
                    return
                if method == "DELETE":
                    services.delete_recurring_rule(conn, rule_id)
                    self._send_json(HTTPStatus.OK, {"deleted": True, "id": rule_id})
                    return

            if method == "GET" and path == "/api/export":
                fmt = (q.get("format") or "csv").strip().lower()
                if fmt == "csv":
                    csv_text = services.export_expenses_csv(conn, q)
                    self._send_bytes(
                        HTTPStatus.OK,
                        csv_text.encode("utf-8"),
                        "text/csv; charset=utf-8",
                        {"Content-Disposition": 'attachment; filename="expenses-export.csv"'},
                    )
                    return
                if fmt == "json":
                    json_text = services.export_expenses_json(conn, q)
                    self._send_bytes(
                        HTTPStatus.OK,
                        json_text.encode("utf-8"),
                        "application/json; charset=utf-8",
                        {"Content-Disposition": 'attachment; filename="expenses-export.json"'},
                    )
                    return
                raise services.ValidationError("Export format must be 'csv' or 'json'.")

            if method == "POST" and path == "/api/import":
                body = self._read_json_body()
                res = services.import_expenses(
                    conn,
                    format_name=body.get("format", ""),
                    content=body.get("content", ""),
                    dry_run=bool(body.get("dry_run", False)),
                )
                self._send_json(HTTPStatus.OK, res)
                return

            if method == "POST" and path == "/api/demo/seed":
                body = self._read_json_body()
                res = services.seed_demo_data(
                    conn,
                    month_key=body.get("month_key") or body.get("month"),
                    force=bool(body.get("force", False)),
                )
                self._send_json(HTTPStatus.CREATED, res)
                return

        self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Endpoint {method} {path} not found.")

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/"):
            try:
                self._handle_api(method, path, parsed.query)
            except services.AppError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message, exc.details)
            except Exception as exc:  # pragma: no cover - defensive fallback
                self._send_error_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "internal_error",
                    f"Unexpected server error: {exc}",
                )
            return

        if method == "GET":
            self._serve_static(path)
            return

        self._send_error_json(HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed", "Method not allowed.")

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Path | str = DEFAULT_DB_PATH,
    static_dir: Path = STATIC_DIR,
    quiet: bool = False,
) -> ExpenseTrackerServer:
    """Initialize SQLite DB, materialize due recurring expenses, and return server instance."""
    init_db(db_path)
    with closing(get_connection(db_path)) as conn:
        services.materialize_due_recurring_expenses(conn)
    srv = ExpenseTrackerServer((host, port), db_path=db_path, static_dir=static_dir)
    srv.quiet = quiet  # type: ignore[attr-defined]
    return srv
