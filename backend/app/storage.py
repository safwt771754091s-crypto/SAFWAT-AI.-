import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row


def _database_dsn() -> str:
    dsn = os.getenv("DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("DATABASE_URL is not configured")
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1)


def _sqlite_path() -> Path:
    dsn = os.getenv("DATABASE_URL", "")
    raw = dsn.removeprefix("sqlite:///")
    path = Path(raw).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _ensure_sqlite_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS projects (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS local_files (
      id TEXT PRIMARY KEY, filename TEXT NOT NULL, size_bytes INTEGER NOT NULL,
      uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL
    );
    """)
    conn.commit()


@contextmanager
def connection() -> Iterator[Any]:
    dsn = os.getenv("DATABASE_URL", "").strip()
    if dsn.startswith("sqlite:///"):
        conn = sqlite3.connect(_sqlite_path())
        conn.row_factory = sqlite3.Row
        _ensure_sqlite_schema(conn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return
    with psycopg.connect(_database_dsn(), row_factory=dict_row) as conn:
        yield conn


def _sqlite() -> bool:
    return os.getenv("DATABASE_URL", "").startswith("sqlite:///")


def check_database() -> bool:
    with connection() as conn:
        row = conn.execute("SELECT 1 AS ready").fetchone()
        return bool(row and row["ready"] == 1)


def list_projects() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, name, description, status, created_at, updated_at FROM projects ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def create_project(name: str, description: str) -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            now = datetime.now(timezone.utc).isoformat()
            row = {"id": str(uuid4()), "name": name, "description": description,
                   "status": "active", "created_at": now, "updated_at": now}
            conn.execute(
                "INSERT INTO projects (id, name, description, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                tuple(row.values()),
            )
            return row
        row = conn.execute(
            "INSERT INTO projects (name, description) VALUES (%s, %s) "
            "RETURNING id, name, description, status, created_at, updated_at",
            (name, description),
        ).fetchone()
        if row is None:
            raise RuntimeError("Project insert returned no row")
        return dict(row)


def register_file(file_id: str, filename: str, size_bytes: int, username: str) -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            now = datetime.now(timezone.utc).isoformat()
            row = {"id": file_id, "filename": filename, "size_bytes": size_bytes,
                   "uploaded_by": username, "created_at": now}
            conn.execute(
                "INSERT INTO local_files (id, filename, size_bytes, uploaded_by, created_at) VALUES (?, ?, ?, ?, ?)",
                tuple(row.values()),
            )
            return row
        row = conn.execute(
            "INSERT INTO local_files (id, filename, size_bytes, uploaded_by) VALUES (%s, %s, %s, %s) "
            "RETURNING id, filename, size_bytes, uploaded_by, created_at",
            (file_id, filename, size_bytes, username),
        ).fetchone()
        if row is None:
            raise RuntimeError("File registration returned no row")
        return dict(row)


def list_files() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, filename, size_bytes, uploaded_by, created_at FROM local_files ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def get_file(file_id: str) -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            row = conn.execute(
                "SELECT id, filename, size_bytes, uploaded_by, created_at FROM local_files WHERE id = ?",
                (file_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id, filename, size_bytes, uploaded_by, created_at FROM local_files WHERE id = %s",
                (file_id,),
            ).fetchone()
        if row is None:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="File not found")
        return dict(row)
