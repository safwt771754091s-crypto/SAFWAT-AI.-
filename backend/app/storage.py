import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row


def _database_dsn() -> str:
    dsn = os.getenv("DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("DATABASE_URL is not configured")
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1)


@contextmanager
def connection() -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(_database_dsn(), row_factory=dict_row) as conn:
        yield conn


def check_database() -> bool:
    with connection() as conn:
        row = conn.execute("SELECT 1 AS ready").fetchone()
        return bool(row and row["ready"] == 1)


def list_projects() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, name, description, status, created_at, updated_at "
            "FROM projects ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def create_project(name: str, description: str) -> dict[str, Any]:
    with connection() as conn:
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
        row = conn.execute(
            "INSERT INTO local_files (id, filename, size_bytes, uploaded_by) "
            "VALUES (%s, %s, %s, %s) "
            "RETURNING id, filename, size_bytes, uploaded_by, created_at",
            (file_id, filename, size_bytes, username),
        ).fetchone()
        if row is None:
            raise RuntimeError("File registration returned no row")
        return dict(row)


def list_files() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, filename, size_bytes, uploaded_by, created_at "
            "FROM local_files ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def get_file(file_id: str) -> dict[str, Any]:
    with connection() as conn:
        row = conn.execute(
            "SELECT id, filename, size_bytes, uploaded_by, created_at "
            "FROM local_files WHERE id = %s",
            (file_id,),
        ).fetchone()
        if row is None:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="File not found")
        return dict(row)
