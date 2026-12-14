"""Application entry point for the Expense Tracker web app."""

from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path

from backend.db import DEFAULT_DB_PATH
from backend.server import create_server


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Expense Tracker local web app.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"SQLite database file path (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Automatically open the app in your default web browser.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    server = create_server(host=args.host, port=args.port, db_path=args.db)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}"

    print(f"Expense Tracker running at {url}")
    print(f"SQLite database: {Path(args.db).resolve()}")
    print("Press Ctrl+C to stop the server.")

    if args.open:
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
