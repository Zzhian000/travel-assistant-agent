from __future__ import annotations

import argparse
import json
import sqlite3
from urllib.parse import quote

from sqlalchemy import text
from sqlalchemy.exc import OperationalError, ProgrammingError

from .config import get_settings
from .database import Database


def main() -> None:
    parser = argparse.ArgumentParser(description="Idempotently initialize the database")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only run connectivity/schema checks and print migration status.",
    )
    args = parser.parse_args()
    settings = get_settings()
    sqlite_path = Database._resolve_sqlite_path(settings.database_url)
    if args.check and sqlite_path is not None:
        # Open SQLite in immutable/read-only URI mode so --check never creates
        # a database, changes WAL state, or writes a migration ledger.
        versions: list[str] = []
        if sqlite_path.exists():
            uri_path = quote(str(sqlite_path), safe="/:")
            connection = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True)
            try:
                versions = [
                    str(row[0])
                    for row in connection.execute(
                        "SELECT version FROM schema_migrations ORDER BY version"
                    ).fetchall()
                ]
            except sqlite3.Error:
                versions = []
            finally:
                connection.close()
        print(
            json.dumps(
                {
                    "status": "ready" if versions else "not_initialized",
                    "check_only": True,
                    "database_dialect": "sqlite",
                    "migrations": versions,
                },
                ensure_ascii=False,
            )
        )
        raise SystemExit(0 if versions else 1)
    database = Database(settings)
    try:
        if not args.check:
            database.init()
        with database.session() as session:
            versions = [
                row[0]
                for row in session.execute(
                    text("SELECT version FROM schema_migrations ORDER BY version")
                ).all()
            ]
    except (OperationalError, ProgrammingError):
        database.dispose()
        print(
            json.dumps(
                {
                    "status": "not_initialized",
                    "check_only": args.check,
                    "database_dialect": settings.database_url.split(":", 1)[0],
                    "migrations": [],
                },
                ensure_ascii=False,
            )
        )
        raise SystemExit(1) from None
    database.dispose()
    print(
        json.dumps(
            {
                "status": "ready",
                "check_only": args.check,
                "database_dialect": settings.database_url.split(":", 1)[0],
                "migrations": versions,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
