"""Tests for the protection middleware, RBAC, rate limiting, crypto, and MySQL store."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.config_store import AppSettings
from backend.crypto import (
    CredentialCipher,
    create_access_token,
    hash_password,
    verify_access_token,
    verify_password,
)
from backend.db import MySQLStore
from backend.main import create_app


def test_credential_cipher_roundtrip() -> None:
    cipher = CredentialCipher("super-secret-key")
    enc = cipher.encrypt("pipoca88")
    assert enc != "pipoca88"
    assert cipher.decrypt(enc) == "pipoca88"
    assert CredentialCipher("wrong-key").decrypt(enc) == ""


def test_password_hashing_and_tokens() -> None:
    h = hash_password("my-pass-123")
    assert verify_password("my-pass-123", h) is True
    assert verify_password("wrong", h) is False

    token = create_access_token("alice", "admin", "secret-1", ttl_minutes=10)
    claims = verify_access_token(token, "secret-1")
    assert claims is not None
    assert claims["sub"] == "alice"
    assert claims["role"] == "admin"
    assert verify_access_token(token, "wrong-secret") is None
    assert verify_access_token(token + "x", "secret-1") is None


def test_protection_middleware_auth_rbac_headers_and_ratelimit(tmp_path: Path) -> None:
    settings = AppSettings(
        recordings_dir=tmp_path / "rec",
        snapshots_dir=tmp_path / "snap",
        config_dir=tmp_path / "cfg",
        auth_enabled=True,
        auth_secret="test-auth-secret",
        admin_user="admin",
        admin_password="admin-pass",
        rate_limit_per_min=50,
        login_rate_limit_per_min=5,
    )
    app = create_app(settings=settings)

    with TestClient(app) as tc:
        # Public routes work without token and include security headers
        h = tc.get("/api/health")
        assert h.status_code == 200
        assert h.headers.get("x-content-type-options") == "nosniff"
        assert h.headers.get("x-frame-options") == "SAMEORIGIN"
        assert h.headers.get("cache-control") == "no-store"
        assert h.json()["auth_enabled"] is True

        # Protected API rejects unauthenticated access
        unauth = tc.get("/api/devices")
        assert unauth.status_code == 401

        # Login as admin
        login_rsp = tc.post("/api/auth/login", json={"username": "admin", "password": "admin-pass"})
        assert login_rsp.status_code == 200
        admin_token = login_rsp.json()["token"]
        admin_hdrs = {"Authorization": f"Bearer {admin_token}"}

        # Admin can list devices, create a viewer user, and inspect audit logs
        assert tc.get("/api/devices", headers=admin_hdrs).status_code == 200
        u_rsp = tc.post(
            "/api/auth/users",
            headers=admin_hdrs,
            json={"username": "viewer1", "password": "view-pass", "role": "viewer"},
        )
        assert u_rsp.status_code == 200

        # Login as viewer
        v_login = tc.post("/api/auth/login", json={"username": "viewer1", "password": "view-pass"})
        assert v_login.status_code == 200
        viewer_hdrs = {"Authorization": f"Bearer {v_login.json()['token']}"}

        # Viewer can read devices, but cannot create devices or view audit logs
        assert tc.get("/api/devices", headers=viewer_hdrs).status_code == 200
        assert (
            tc.post("/api/devices", headers=viewer_hdrs, json={"name": "Cam", "host": "10.0.0.5"}).status_code
            == 403
        )
        assert tc.get("/api/auth/audit", headers=viewer_hdrs).status_code == 403

        # Admin can view audit logs and update users
        audit = tc.get("/api/auth/audit", headers=admin_hdrs)
        assert audit.status_code == 200
        assert len(audit.json()["logs"]) >= 1

        # Viewer can update their own profile (My Data) with current_password
        me_bad = tc.put(
            "/api/auth/me",
            headers=viewer_hdrs,
            json={"current_password": "wrong", "new_username": "viewer2"},
        )
        assert me_bad.status_code == 403

        me_ok = tc.put(
            "/api/auth/me",
            headers=viewer_hdrs,
            json={"current_password": "view-pass", "new_username": "viewer2", "new_password": "new-view-pass"},
        )
        assert me_ok.status_code == 200
        assert me_ok.json()["user"]["username"] == "viewer2"

        # Admin can update user role / disable user
        upd = tc.put("/api/auth/users/viewer2", headers=admin_hdrs, json={"role": "admin", "is_active": False})
        assert upd.status_code == 200
        assert upd.json()["user"]["role"] == "admin"
        assert upd.json()["user"]["is_active"] is False

        # Login rate limiter triggers 429 after 5 attempts/min
        for _ in range(3):
            tc.post("/api/auth/login", json={"username": "admin", "password": "bad"})
        limited = tc.post("/api/auth/login", json={"username": "admin", "password": "bad"})
        assert limited.status_code == 429
        assert "retry-after" in limited.headers


def test_ip_allowlist_blocks_unauthorized_ip(tmp_path: Path) -> None:
    settings = AppSettings(
        recordings_dir=tmp_path / "rec",
        snapshots_dir=tmp_path / "snap",
        config_dir=tmp_path / "cfg",
        allowed_ips="10.99.0.0/16",
    )
    app = create_app(settings=settings)
    with TestClient(app) as tc:
        # TestClient sends client="testclient", which is not in 10.99.0.0/16
        rsp = tc.get("/api/health")
        assert rsp.status_code == 403


def test_mysql_store_encrypts_camera_password(tmp_path: Path) -> None:
    settings = AppSettings(
        recordings_dir=tmp_path / "rec",
        snapshots_dir=tmp_path / "snap",
        config_dir=tmp_path / "cfg",
        db_backend="mysql",
        encryption_key="mysql-test-key",
    )

    executed: list[tuple[str, tuple | None]] = []
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = [{"username": "admin", "role": "admin", "is_active": 1, "created_at": "now"}]

    def _exec(sql, params=None):
        executed.append((sql, params))
        return 1

    mock_cursor.execute.side_effect = _exec
    mock_conn = MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with patch("backend.db.pymysql.connect", return_value=mock_conn), patch(
        "backend.migrations.pymysql.connect", return_value=mock_conn
    ):
        store = MySQLStore(settings)
        dev = store.add(name="Gate", host="192.168.1.87", username="sacada77", password="pipoca88")
        assert dev.password == "pipoca88"

        insert_calls = [p for sql, p in executed if "INSERT INTO devices" in sql]
        assert len(insert_calls) == 1
        params = insert_calls[0]
        assert params is not None
        # Index 6 is password_enc: must be encrypted, never plaintext
        assert params[6] != "pipoca88"
        assert store.cipher.decrypt(params[6]) == "pipoca88"


def test_migrations_and_seeders(tmp_path: Path) -> None:
    import json
    from backend.config_store import DeviceStore
    from backend.db import JsonAuthAuditStore
    from backend.migrations import run_migrations
    from backend.seeders import run_seeders

    settings = AppSettings(
        recordings_dir=tmp_path / "rec",
        snapshots_dir=tmp_path / "snap",
        config_dir=tmp_path / "cfg",
        db_backend="mysql",
        admin_user="rootadmin",
        admin_password="secret",
    )

    executed: list[str] = []
    mock_cursor = MagicMock()
    # First run: schema_migrations returns empty -> 001 should apply
    mock_cursor.fetchall.return_value = []

    def _exec(sql, params=None):
        executed.append(sql)
        return 1

    mock_cursor.execute.side_effect = _exec
    mock_conn = MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with patch("backend.migrations.pymysql.connect", return_value=mock_conn):
        applied = run_migrations(settings, attempts=1, delay=0)
        assert "001" in applied
        assert any("CREATE TABLE IF NOT EXISTS users" in s for s in executed)

        # Second run: 001 already recorded -> should be skipped
        mock_cursor.fetchall.return_value = [{"version": "001"}]
        applied_again = run_migrations(settings, attempts=1, delay=0)
        assert applied_again == []

    # Test seeder with optional viewer + devices.json import
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "cfg" / "devices.json").write_text(
        json.dumps([{"id": "cam1", "name": "Front", "host": "192.168.1.87", "port": 34567}]),
        encoding="utf-8",
    )
    dev_store = DeviceStore(tmp_path / "cfg" / "target_devices.json")
    auth_store = JsonAuthAuditStore(tmp_path / "cfg" / "users.json", "rootadmin", "secret")
    res = run_seeders(settings, dev_store, auth_store, with_viewer=True, import_json=True)
    assert res["viewer_created"] is True
    assert res["devices_imported"] == 1
    assert auth_store.get_user("viewer") is not None
    assert len(dev_store.list_devices()) == 1
