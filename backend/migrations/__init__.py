"""Lightweight SQL migration runner for VideoPlayTool Linux MySQL schema.

Usage:
    python -m backend.migrations           # Apply all pending migrations
    python -m backend.migrations --status  # Show applied & pending migrations
"""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor

from backend.config_store import AppSettings

logger = logging.getLogger(__name__)
VERSIONS_DIR = Path(__file__).resolve().parent / "versions"


def _connect_mysql(settings: AppSettings) -> pymysql.Connection:
    return pymysql.connect(
        host=settings.mysql_host,
        port=settings.mysql_port,
        user=settings.mysql_user,
        password=settings.mysql_password,
        database=settings.mysql_database,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
        connect_timeout=5,
    )


def _split_sql_statements(sql_text: str) -> list[str]:
    lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]


def list_migration_files() -> list[tuple[str, str, Path]]:
    """Return sorted (version, name, path) tuples for all .sql migration files."""
    if not VERSIONS_DIR.exists():
        return []
    out: list[tuple[str, str, Path]] = []
    for path in sorted(VERSIONS_DIR.glob("*.sql")):
        stem = path.stem
        version, _, name = stem.partition("_")
        out.append((version, name or stem, path))
    return out


def run_migrations(settings: AppSettings, attempts: int = 15, delay: float = 2.0) -> list[str]:
    """Apply all pending SQL migrations to MySQL and return list of newly applied versions."""
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            with _connect_mysql(settings) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS schema_migrations (
                            version VARCHAR(64) PRIMARY KEY,
                            name VARCHAR(255) NOT NULL,
                            applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                        """
                    )
                    cur.execute("SELECT version FROM schema_migrations")
                    applied = {row["version"] for row in cur.fetchall()}

                    newly_applied: list[str] = []
                    for version, name, sql_path in list_migration_files():
                        if version in applied:
                            continue
                        sql_text = sql_path.read_text(encoding="utf-8")
                        for stmt in _split_sql_statements(sql_text):
                            cur.execute(stmt)
                        cur.execute(
                            "INSERT INTO schema_migrations (version, name) VALUES (%s, %s)",
                            (version, name),
                        )
                        newly_applied.append(version)
                        logger.info("Applied migration %s (%s)", version, name)
                    return newly_applied
        except Exception as exc:
            last_err = exc
            logger.warning(
                "Waiting for MySQL migrations at %s:%s (attempt %d/%d): %s",
                settings.mysql_host,
                settings.mysql_port,
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                time.sleep(delay)

    raise RuntimeError(f"Failed to run MySQL migrations: {last_err}")


def get_migration_status(settings: AppSettings) -> dict[str, list[str]]:
    """Return applied and pending migration versions."""
    with _connect_mysql(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version VARCHAR(64) PRIMARY KEY,
                    name VARCHAR(255) NOT NULL,
                    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                """
            )
            cur.execute("SELECT version FROM schema_migrations ORDER BY version ASC")
            applied = [row["version"] for row in cur.fetchall()]

    applied_set = set(applied)
    pending = [v for v, _, _ in list_migration_files() if v not in applied_set]
    return {"applied": applied, "pending": pending}


def main() -> None:
    parser = argparse.ArgumentParser(description="VideoPlayTool Linux MySQL Migration Runner")
    parser.add_argument("--config", type=Path, default=None, help="Path to settings.ini")
    parser.add_argument("--status", action="store_true", help="Show applied and pending migrations")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    settings = AppSettings.load(args.config)

    if args.status:
        status = get_migration_status(settings)
        print("Applied:", status["applied"])
        print("Pending:", status["pending"])
        return

    applied = run_migrations(settings, attempts=3, delay=1.0)
    print(f"Migrations complete. Newly applied: {applied or 'none (up to date)'}")


if __name__ == "__main__":
    main()
