"""Idempotent database seeders for VideoPlayTool Linux (users + optional JSON camera import).

Usage:
    python -m backend.seeders                # Seed admin user & import devices.json if present
    python -m backend.seeders --with-viewer  # Also seed a read-only 'viewer' user
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def seed_admin_user(auth_store: Any, username: str, password: str) -> bool:
    """Create the initial admin account if it does not already exist. Returns True if created."""
    if auth_store.get_user(username):
        return False
    auth_store.create_user(username, password, role="admin")
    logger.info("Seeded admin user '%s'", username)
    return True


def seed_viewer_user(
    auth_store: Any,
    username: str = "viewer",
    password: str = "muito#435454ffs",
) -> bool:
    """Optionally seed a read-only viewer account. Returns True if created."""
    if auth_store.get_user(username):
        return False
    auth_store.create_user(username, password, role="viewer")
    logger.info("Seeded viewer user '%s'", username)
    return True


def import_devices_from_json(device_store: Any, json_path: Path) -> int:
    """Import camera profiles from a local devices.json file if not already in the store."""
    if not json_path.exists():
        return 0
    try:
        items = json.loads(json_path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return 0
    except Exception as exc:
        logger.warning("Could not parse %s for seeding: %s", json_path, exc)
        return 0

    existing_hosts = {(d.host, d.port) for d in device_store.list_devices()}
    imported = 0
    for item in items:
        host = str(item.get("host", "")).strip()
        port = int(item.get("port", 34567) or 34567)
        if not host or (host, port) in existing_hosts:
            continue
        device_store.add(
            name=str(item.get("name", host)),
            host=host,
            port=port,
            http_port=int(item.get("http_port", 80) or 80),
            username=str(item.get("username", "admin")),
            password=str(item.get("password", "")),
            channels=int(item.get("channels", 1) or 1),
            mac=str(item.get("mac", "")),
            serial=str(item.get("serial", "")),
            device_id=item.get("id"),
        )
        existing_hosts.add((host, port))
        imported += 1
    if imported:
        logger.info("Imported %d camera profile(s) from %s", imported, json_path)
    return imported


def run_seeders(
    settings: Any,
    device_store: Any,
    auth_store: Any,
    with_viewer: bool | None = None,
    import_json: bool = True,
) -> dict[str, Any]:
    """Run all idempotent seeders against the active store."""
    seed_viewer = (
        with_viewer
        if with_viewer is not None
        else os.environ.get("VPT_SEED_VIEWER", "false").strip().lower() in ("1", "true", "yes")
    )

    admin_created = False
    if not auth_store.list_users():
        admin_created = seed_admin_user(auth_store, settings.admin_user, settings.admin_password)

    viewer_created = False
    if seed_viewer:
        viewer_kwargs: dict[str, Any] = {"username": os.environ.get("VPT_VIEWER_USER", "viewer")}
        if os.environ.get("VPT_VIEWER_PASSWORD"):
            viewer_kwargs["password"] = os.environ["VPT_VIEWER_PASSWORD"]
        viewer_created = seed_viewer_user(auth_store, **viewer_kwargs)

    imported_count = 0
    if import_json and settings.db_backend == "mysql":
        imported_count = import_devices_from_json(device_store, settings.config_dir / "devices.json")

    return {
        "backend": settings.db_backend,
        "admin_created": admin_created,
        "viewer_created": viewer_created,
        "devices_imported": imported_count,
    }


def main() -> None:
    from backend.config_store import AppSettings
    from backend.db import build_stores

    parser = argparse.ArgumentParser(description="VideoPlayTool Linux Database Seeder")
    parser.add_argument("--config", type=Path, default=None, help="Path to settings.ini")
    parser.add_argument("--with-viewer", action="store_true", help="Also seed a read-only viewer user")
    parser.add_argument("--no-import", action="store_true", help="Skip importing devices.json into MySQL")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    settings = AppSettings.load(args.config)
    dev_store, auth_store = build_stores(settings, seed=False)
    result = run_seeders(
        settings,
        dev_store,
        auth_store,
        with_viewer=args.with_viewer or None,
        import_json=not args.no_import,
    )
    print("Seeders complete:", result)


if __name__ == "__main__":
    main()
