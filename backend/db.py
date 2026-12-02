"""Database layer: MySQL 8.0 persistence (with encrypted camera credentials) + JSON fallback."""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pymysql
from pymysql.cursors import DictCursor

from backend.config_store import AppSettings, DeviceProfile, DeviceStore
from backend.crypto import CredentialCipher, hash_password, verify_password

logger = logging.getLogger(__name__)


@dataclass
class UserAccount:
    username: str
    role: str = "admin"
    is_active: bool = True
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "role": self.role,
            "is_active": self.is_active,
            "created_at": self.created_at,
        }


class JsonAuthAuditStore:
    """File-backed user store & ring-buffer audit log for non-MySQL local mode."""

    def __init__(self, users_file: Path, admin_user: str, admin_password: str) -> None:
        self.users_file = users_file
        self.users_file.parent.mkdir(parents=True, exist_ok=True)
        self._users: dict[str, dict[str, Any]] = {}
        self._audit: deque[dict[str, Any]] = deque(maxlen=500)
        self._load()
        if not self._users:
            self.create_user(admin_user, admin_password, role="admin")

    def _load(self) -> None:
        if not self.users_file.exists():
            return
        try:
            data = json.loads(self.users_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._users = data
        except Exception:
            self._users = {}

    def _save(self) -> None:
        self.users_file.write_text(json.dumps(self._users, indent=2), encoding="utf-8")

    def authenticate_user(self, username: str, password: str) -> UserAccount | None:
        rec = self._users.get(username)
        if not rec or not rec.get("is_active", True):
            return None
        if not verify_password(password, rec.get("password_hash", "")):
            return None
        return UserAccount(
            username=username,
            role=rec.get("role", "viewer"),
            is_active=bool(rec.get("is_active", True)),
            created_at=rec.get("created_at", ""),
        )

    def get_user(self, username: str) -> UserAccount | None:
        rec = self._users.get(username)
        if not rec:
            return None
        return UserAccount(
            username=username,
            role=rec.get("role", "viewer"),
            is_active=bool(rec.get("is_active", True)),
            created_at=rec.get("created_at", ""),
        )

    def list_users(self) -> list[UserAccount]:
        return [
            UserAccount(
                username=u,
                role=rec.get("role", "viewer"),
                is_active=bool(rec.get("is_active", True)),
                created_at=rec.get("created_at", ""),
            )
            for u, rec in self._users.items()
        ]

    def create_user(self, username: str, password: str, role: str = "viewer") -> UserAccount:
        uname = username.strip()
        if not uname:
            raise ValueError("Username cannot be empty")
        if role not in ("admin", "viewer"):
            raise ValueError("Role must be 'admin' or 'viewer'")
        now = datetime.now().isoformat(timespec="seconds")
        self._users[uname] = {
            "password_hash": hash_password(password),
            "role": role,
            "is_active": True,
            "created_at": now,
        }
        self._save()
        return UserAccount(username=uname, role=role, is_active=True, created_at=now)

    def update_user(
        self,
        username: str,
        role: str | None = None,
        is_active: bool | None = None,
        new_password: str | None = None,
    ) -> UserAccount | None:
        rec = self._users.get(username)
        if not rec:
            return None
        if role is not None:
            if role not in ("admin", "viewer"):
                raise ValueError("Role must be 'admin' or 'viewer'")
            rec["role"] = role
        if is_active is not None:
            rec["is_active"] = bool(is_active)
        if new_password:
            rec["password_hash"] = hash_password(new_password)
        self._save()
        return self.get_user(username)

    def update_my_profile(
        self,
        current_username: str,
        current_password: str,
        new_username: str | None = None,
        new_password: str | None = None,
    ) -> UserAccount:
        rec = self._users.get(current_username)
        if not rec or not verify_password(current_password, rec.get("password_hash", "")):
            raise PermissionError("Current password is incorrect")

        target_name = current_username
        if new_username is not None and new_username.strip() and new_username.strip() != current_username:
            clean_new = new_username.strip()
            if clean_new in self._users:
                raise ValueError("Username already exists")
            self._users[clean_new] = self._users.pop(current_username)
            rec = self._users[clean_new]
            target_name = clean_new

        if new_password:
            rec["password_hash"] = hash_password(new_password)

        self._save()
        user = self.get_user(target_name)
        assert user is not None
        return user

    def delete_user(self, username: str) -> bool:
        if username in self._users:
            del self._users[username]
            self._save()
            return True
        return False

    def log_audit(
        self,
        username: str,
        client_ip: str,
        method: str,
        path: str,
        status_code: int,
        detail: str = "",
    ) -> None:
        self._audit.appendleft(
            {
                "username": username,
                "client_ip": client_ip,
                "method": method,
                "path": path,
                "status_code": status_code,
                "detail": detail,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        return list(self._audit)[:limit]


class MySQLStore:
    """MySQL 8.0 store for encrypted camera credentials, dashboard users, and audit logs."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.cipher = CredentialCipher(settings.encryption_key)
        self._init_schema_with_retry()
        if not self.list_users():
            self.create_user(settings.admin_user, settings.admin_password, role="admin")
            logger.info("Seeded initial MySQL admin user '%s'", settings.admin_user)

    def _connect(self) -> pymysql.Connection:
        return pymysql.connect(
            host=self.settings.mysql_host,
            port=self.settings.mysql_port,
            user=self.settings.mysql_user,
            password=self.settings.mysql_password,
            database=self.settings.mysql_database,
            charset="utf8mb4",
            cursorclass=DictCursor,
            autocommit=True,
            connect_timeout=5,
        )

    def _init_schema_with_retry(self, attempts: int = 15, delay: float = 2.0) -> None:
        last_err: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                with self._connect() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            CREATE TABLE IF NOT EXISTS users (
                                id INT AUTO_INCREMENT PRIMARY KEY,
                                username VARCHAR(64) NOT NULL UNIQUE,
                                password_hash VARCHAR(255) NOT NULL,
                                role VARCHAR(16) NOT NULL DEFAULT 'viewer',
                                is_active TINYINT(1) NOT NULL DEFAULT 1,
                                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                            """
                        )
                        cur.execute(
                            """
                            CREATE TABLE IF NOT EXISTS devices (
                                id VARCHAR(32) PRIMARY KEY,
                                name VARCHAR(128) NOT NULL,
                                host VARCHAR(128) NOT NULL,
                                port INT NOT NULL DEFAULT 34567,
                                http_port INT NOT NULL DEFAULT 80,
                                username VARCHAR(64) NOT NULL DEFAULT 'admin',
                                password_enc TEXT NOT NULL,
                                channels INT NOT NULL DEFAULT 1,
                                mac VARCHAR(32) NOT NULL DEFAULT '',
                                serial VARCHAR(64) NOT NULL DEFAULT '',
                                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                            """
                        )
                        cur.execute(
                            """
                            CREATE TABLE IF NOT EXISTS audit_logs (
                                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                                username VARCHAR(64) NOT NULL DEFAULT 'anonymous',
                                client_ip VARCHAR(64) NOT NULL DEFAULT '',
                                method VARCHAR(16) NOT NULL,
                                path VARCHAR(255) NOT NULL,
                                status_code INT NOT NULL,
                                detail VARCHAR(512) NOT NULL DEFAULT '',
                                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                                INDEX idx_audit_created (created_at)
                            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                            """
                        )
                return
            except Exception as exc:
                last_err = exc
                logger.warning(
                    "Waiting for MySQL at %s:%s (attempt %d/%d): %s",
                    self.settings.mysql_host,
                    self.settings.mysql_port,
                    attempt,
                    attempts,
                    exc,
                )
                time.sleep(delay)
        raise RuntimeError(f"Failed to initialize MySQL schema: {last_err}")

    def _row_to_device(self, row: dict[str, Any]) -> DeviceProfile:
        return DeviceProfile(
            id=row["id"],
            name=row["name"],
            host=row["host"],
            port=int(row["port"]),
            http_port=int(row["http_port"]),
            username=row["username"],
            password=self.cipher.decrypt(row.get("password_enc", "")),
            channels=int(row["channels"]),
            mac=row.get("mac", ""),
            serial=row.get("serial", ""),
        )

    # ------------------------------------------------------------------
    # DeviceStore-compatible interface
    # ------------------------------------------------------------------
    def list_devices(self) -> list[DeviceProfile]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM devices ORDER BY created_at ASC, name ASC")
                return [self._row_to_device(r) for r in cur.fetchall()]

    def get(self, device_id: str) -> DeviceProfile | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM devices WHERE id = %s", (device_id,))
                row = cur.fetchone()
                return self._row_to_device(row) if row else None

    def add(
        self,
        name: str,
        host: str,
        port: int = 34567,
        http_port: int = 80,
        username: str = "admin",
        password: str = "",
        channels: int = 1,
        mac: str = "",
        serial: str = "",
        device_id: str | None = None,
    ) -> DeviceProfile:
        dev_id = device_id or uuid.uuid4().hex[:12]
        clean_name = name.strip() or host
        clean_host = host.strip()
        enc_pw = self.cipher.encrypt(password)
        ch_count = max(1, int(channels))

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO devices
                        (id, name, host, port, http_port, username, password_enc, channels, mac, serial)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (dev_id, clean_name, clean_host, port, http_port, username, enc_pw, ch_count, mac, serial),
                )
        return DeviceProfile(
            id=dev_id,
            name=clean_name,
            host=clean_host,
            port=port,
            http_port=http_port,
            username=username,
            password=password,
            channels=ch_count,
            mac=mac,
            serial=serial,
        )

    def update(self, device_id: str, **updates: Any) -> DeviceProfile | None:
        existing = self.get(device_id)
        if not existing:
            return None

        fields: list[str] = []
        values: list[Any] = []
        allowed = ("name", "host", "port", "http_port", "username", "channels", "mac", "serial")
        for key in allowed:
            if key in updates and updates[key] is not None:
                fields.append(f"{key} = %s")
                values.append(updates[key])

        if "password" in updates and updates["password"] is not None:
            fields.append("password_enc = %s")
            values.append(self.cipher.encrypt(str(updates["password"])))

        if fields:
            values.append(device_id)
            sql = f"UPDATE devices SET {', '.join(fields)} WHERE id = %s"
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, tuple(values))

        return self.get(device_id)

    def delete(self, device_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                affected = cur.execute("DELETE FROM devices WHERE id = %s", (device_id,))
                return affected > 0

    # ------------------------------------------------------------------
    # Users & Audit Log
    # ------------------------------------------------------------------
    def authenticate_user(self, username: str, password: str) -> UserAccount | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM users WHERE username = %s", (username,))
                row = cur.fetchone()
        if not row or not row.get("is_active"):
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        return UserAccount(
            username=row["username"],
            role=row["role"],
            is_active=bool(row["is_active"]),
            created_at=str(row["created_at"]),
        )

    def get_user(self, username: str) -> UserAccount | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT username, role, is_active, created_at FROM users WHERE username = %s", (username,))
                row = cur.fetchone()
        if not row:
            return None
        return UserAccount(
            username=row["username"],
            role=row["role"],
            is_active=bool(row["is_active"]),
            created_at=str(row["created_at"]),
        )

    def list_users(self) -> list[UserAccount]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT username, role, is_active, created_at FROM users ORDER BY id ASC")
                return [
                    UserAccount(
                        username=r["username"],
                        role=r["role"],
                        is_active=bool(r["is_active"]),
                        created_at=str(r["created_at"]),
                    )
                    for r in cur.fetchall()
                ]

    def create_user(self, username: str, password: str, role: str = "viewer") -> UserAccount:
        uname = username.strip()
        if not uname:
            raise ValueError("Username cannot be empty")
        if role not in ("admin", "viewer"):
            raise ValueError("Role must be 'admin' or 'viewer'")
        pw_hash = hash_password(password)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users (username, password_hash, role, is_active) VALUES (%s, %s, %s, 1)",
                    (uname, pw_hash, role),
                )
        user = self.get_user(uname)
        assert user is not None
        return user

    def update_user(
        self,
        username: str,
        role: str | None = None,
        is_active: bool | None = None,
        new_password: str | None = None,
    ) -> UserAccount | None:
        if not self.get_user(username):
            return None
        fields: list[str] = []
        values: list[Any] = []
        if role is not None:
            if role not in ("admin", "viewer"):
                raise ValueError("Role must be 'admin' or 'viewer'")
            fields.append("role = %s")
            values.append(role)
        if is_active is not None:
            fields.append("is_active = %s")
            values.append(1 if is_active else 0)
        if new_password:
            fields.append("password_hash = %s")
            values.append(hash_password(new_password))

        if fields:
            values.append(username)
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"UPDATE users SET {', '.join(fields)} WHERE username = %s", tuple(values))
        return self.get_user(username)

    def update_my_profile(
        self,
        current_username: str,
        current_password: str,
        new_username: str | None = None,
        new_password: str | None = None,
    ) -> UserAccount:
        if not self.authenticate_user(current_username, current_password):
            raise PermissionError("Current password is incorrect")

        fields: list[str] = []
        values: list[Any] = []
        target_name = current_username

        if new_username is not None and new_username.strip() and new_username.strip() != current_username:
            clean_new = new_username.strip()
            if self.get_user(clean_new):
                raise ValueError("Username already exists")
            fields.append("username = %s")
            values.append(clean_new)
            target_name = clean_new

        if new_password:
            fields.append("password_hash = %s")
            values.append(hash_password(new_password))

        if fields:
            values.append(current_username)
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"UPDATE users SET {', '.join(fields)} WHERE username = %s", tuple(values))

        user = self.get_user(target_name)
        assert user is not None
        return user

    def delete_user(self, username: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                return cur.execute("DELETE FROM users WHERE username = %s", (username,)) > 0

    def log_audit(
        self,
        username: str,
        client_ip: str,
        method: str,
        path: str,
        status_code: int,
        detail: str = "",
    ) -> None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO audit_logs (username, client_ip, method, path, status_code, detail)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (username[:64], client_ip[:64], method[:16], path[:255], int(status_code), detail[:512]),
                    )
        except Exception as exc:
            logger.debug("Audit log write failed: %s", exc)

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT username, client_ip, method, path, status_code, detail, created_at "
                    "FROM audit_logs ORDER BY id DESC LIMIT %s",
                    (int(limit),),
                )
                rows = cur.fetchall()
                for r in rows:
                    r["created_at"] = str(r["created_at"])
                return rows


def build_stores(settings: AppSettings) -> tuple[DeviceStore | MySQLStore, JsonAuthAuditStore | MySQLStore]:
    """Instantiate configured storage backend ('mysql' or 'json')."""
    if settings.db_backend == "mysql":
        mysql_store = MySQLStore(settings)
        return mysql_store, mysql_store

    dev_store = DeviceStore(settings.config_dir / "devices.json")
    auth_store = JsonAuthAuditStore(
        settings.config_dir / "users.json",
        admin_user=settings.admin_user,
        admin_password=settings.admin_password,
    )
    return dev_store, auth_store
