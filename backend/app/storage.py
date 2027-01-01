import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # PostgreSQL driver is optional for local SQLite runtime.
    psycopg = None
    dict_row = None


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
      id TEXT PRIMARY KEY, filename TEXT NOT NULL, size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
      uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS decisions (
      id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
      title TEXT NOT NULL, rationale TEXT NOT NULL, decision TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tasks (
      id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
      title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
      priority INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
      requires_approval INTEGER NOT NULL DEFAULT 0, result_summary TEXT,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS memories (
      id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
      memory_type TEXT NOT NULL, content TEXT NOT NULL,
      source TEXT NOT NULL DEFAULT 'user_or_agent', created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS audit_events (
      id TEXT PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
      resource TEXT NOT NULL, outcome TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}',
      created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS plans (
      id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
      goal TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
      requires_approval INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS plan_steps (
      id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
      position INTEGER NOT NULL CHECK (position > 0), title TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending', evidence TEXT, created_at TEXT NOT NULL,
      UNIQUE(plan_id, position)
    );
    CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
    CREATE INDEX IF NOT EXISTS idx_memories_project_type ON memories(project_id, memory_type);
    CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_events(created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_local_files_created_at ON local_files(created_at DESC);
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
    if psycopg is None or dict_row is None:
        raise RuntimeError(
            "PostgreSQL DATABASE_URL requires the optional psycopg driver; "
            "use a sqlite:/// DATABASE_URL for the local Android runtime."
        )
    with psycopg.connect(_database_dsn(), row_factory=dict_row) as conn:
        yield conn


def _sqlite() -> bool:
    return os.getenv("DATABASE_URL", "").startswith("sqlite:///")


def _normalize_task_record(record: dict[str, Any]) -> dict[str, Any]:
    """Return task approval flags as real booleans for every database backend."""
    normalized = dict(record)
    if "requires_approval" in normalized:
        normalized["requires_approval"] = bool(normalized["requires_approval"])
    return normalized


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


def _insert_agent_record(table: str, values: dict[str, Any]) -> dict[str, Any]:
    allowed = {"tasks", "decisions", "memories"}
    if table not in allowed:
        raise ValueError("Unsupported record type")
    with connection() as conn:
        if _sqlite():
            now = datetime.now(timezone.utc).isoformat()
            row = {"id": str(uuid4()), **values, "created_at": now}
            if table == "tasks":
                row["updated_at"] = now
                columns = ", ".join(row)
                placeholders = ", ".join("?" for _ in row)
                conn.execute(f"INSERT INTO tasks ({columns}) VALUES ({placeholders})", tuple(row.values()))
            else:
                columns = ", ".join(row)
                placeholders = ", ".join("?" for _ in row)
                conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(row.values()))
            return _normalize_task_record(row) if table == "tasks" else row
        columns = list(values)
        placeholders = ", ".join("%s" for _ in columns)
        names = ", ".join(columns)
        returning = "id, " + names + ", created_at"
        if table == "tasks":
            returning += ", updated_at"
        row = conn.execute(
            f"INSERT INTO {table} ({names}) VALUES ({placeholders}) RETURNING {returning}",
            tuple(values.values()),
        ).fetchone()
        if row is None:
            raise RuntimeError("Record insert returned no row")
        result = dict(row)
        return _normalize_task_record(result) if table == "tasks" else result


def list_agent_records(table: str, project_id: str | None = None) -> list[dict[str, Any]]:
    if table not in {"tasks", "decisions", "memories"}:
        raise ValueError("Unsupported record type")
    with connection() as conn:
        if project_id:
            placeholder = "?" if _sqlite() else "%s"
            rows = conn.execute(
                f"SELECT * FROM {table} WHERE project_id = {placeholder} ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM {table} ORDER BY created_at DESC"
            ).fetchall()
        records = [dict(row) for row in rows]
        return [_normalize_task_record(row) for row in records] if table == "tasks" else records


def create_task(title: str, project_id: str | None, status: str, priority: int,
                requires_approval: bool, result_summary: str | None) -> dict[str, Any]:
    return _insert_agent_record("tasks", {
        "project_id": project_id, "title": title, "status": status,
        "priority": priority, "requires_approval": int(requires_approval) if _sqlite() else requires_approval,
        "result_summary": result_summary,
    })


def create_decision(title: str, rationale: str, decision: str,
                    project_id: str | None) -> dict[str, Any]:
    return _insert_agent_record("decisions", {
        "project_id": project_id, "title": title, "rationale": rationale, "decision": decision,
    })


def create_memory(memory_type: str, content: str, source: str,
                  project_id: str | None) -> dict[str, Any]:
    return _insert_agent_record("memories", {
        "project_id": project_id, "memory_type": memory_type, "content": content, "source": source,
    })

def update_task(task_id: str, status: str) -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError("Task not found")
            if bool(row["requires_approval"]) and status == "in_progress":
                raise PermissionError("Task approval is required before execution")
            now = datetime.now(timezone.utc).isoformat()
            conn.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?", (status, now, task_id))
            updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM tasks WHERE id = %s", (task_id,)).fetchone()
            if row is None:
                raise KeyError("Task not found")
            if row["requires_approval"] and status == "in_progress":
                raise PermissionError("Task approval is required before execution")
            updated = conn.execute(
                "UPDATE tasks SET status = %s, updated_at = now() WHERE id = %s RETURNING *",
                (status, task_id),
            ).fetchone()
        return _normalize_task_record(dict(updated))


def approve_task(task_id: str) -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                raise KeyError("Task not found")
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "UPDATE tasks SET requires_approval = 0, status = 'queued', updated_at = ? WHERE id = ?",
                (now, task_id),
            )
            return _normalize_task_record(dict(conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()))
        row = conn.execute(
            "UPDATE tasks SET requires_approval = false, status = 'queued', updated_at = now() "
            "WHERE id = %s RETURNING *", (task_id,)
        ).fetchone()
        if row is None:
            raise KeyError("Task not found")
        return _normalize_task_record(dict(row))


def record_audit(actor: str, action: str, resource: str, outcome: str,
                 details: str = "{}") -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            row = {"id": str(uuid4()), "actor": actor, "action": action,
                   "resource": resource, "outcome": outcome, "details": details,
                   "created_at": datetime.now(timezone.utc).isoformat()}
            conn.execute(
                "INSERT INTO audit_events (id, actor, action, resource, outcome, details, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", tuple(row.values())
            )
            return row
        row = conn.execute(
            "INSERT INTO audit_events (actor, action, resource, outcome, details) "
            "VALUES (%s, %s, %s, %s, %s::jsonb) RETURNING id, actor, action, resource, outcome, details, created_at",
            (actor, action, resource, outcome, details),
        ).fetchone()
        if row is None:
            raise RuntimeError("Audit insert returned no row")
        return dict(row)


def list_audit_events(limit: int = 100) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, actor, action, resource, outcome, details, created_at "
            "FROM audit_events ORDER BY created_at DESC LIMIT " + ("?" if _sqlite() else "%s"),
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]



def create_plan(goal: str, steps: list[str], created_by: str,
                project_id: str | None = None) -> dict[str, Any]:
    plan_id = str(uuid4()) if _sqlite() else uuid4()
    with connection() as conn:
        now = datetime.now(timezone.utc).isoformat() if _sqlite() else None
        if _sqlite():
            conn.execute(
                "INSERT INTO plans (id, project_id, goal, status, requires_approval, created_by, created_at, updated_at) "
                "VALUES (?, ?, ?, 'draft', 1, ?, ?, ?)",
                (plan_id, project_id, goal, created_by, now, now),
            )
            for position, title in enumerate(steps, start=1):
                conn.execute(
                    "INSERT INTO plan_steps (id, plan_id, position, title, status, created_at) "
                    "VALUES (?, ?, ?, ?, 'pending', ?)",
                    (str(uuid4()), plan_id, position, title, now),
                )
        else:
            postgres_project_id = UUID(project_id) if project_id else None
            row = conn.execute(
                "INSERT INTO plans (project_id, goal, status, requires_approval, created_by) "
                "VALUES (%s, %s, 'draft', true, %s) RETURNING id",
                (postgres_project_id, goal, created_by),
            ).fetchone()
            plan_id = row["id"]
            for position, title in enumerate(steps, start=1):
                conn.execute(
                    "INSERT INTO plan_steps (plan_id, position, title) VALUES (%s, %s, %s)",
                    (plan_id, position, title),
                )
    return get_plan(str(plan_id))


def get_plan(plan_id: str) -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            lookup_id: Any = plan_id
            placeholder = "?"
        else:
            try:
                lookup_id = UUID(plan_id)
            except (TypeError, ValueError, AttributeError) as exc:
                raise KeyError("Plan not found") from exc
            placeholder = "%s"
        plan = conn.execute(
            f"SELECT * FROM plans WHERE id = {placeholder}", (lookup_id,)
        ).fetchone()
        if plan is None:
            raise KeyError("Plan not found")
        steps = conn.execute(
            f"SELECT id, position, title, status, evidence, created_at FROM plan_steps "
            f"WHERE plan_id = {placeholder} ORDER BY position",
            (lookup_id,),
        ).fetchall()
        result = dict(plan)
        result["requires_approval"] = bool(result["requires_approval"])
        result["steps"] = [dict(step) for step in steps]
        result["execution_enabled"] = False
        return result


def list_plans() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute("SELECT id FROM plans ORDER BY created_at DESC").fetchall()
    return [get_plan(str(row["id"])) for row in rows]


def approve_plan(plan_id: str) -> dict[str, Any]:
    with connection() as conn:
        if _sqlite():
            row = conn.execute("SELECT id FROM plans WHERE id = ?", (plan_id,)).fetchone()
            if row is None:
                raise KeyError("Plan not found")
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "UPDATE plans SET status = 'approved', requires_approval = 0, updated_at = ? WHERE id = ?",
                (now, plan_id),
            )
        else:
            try:
                lookup_id = UUID(plan_id)
            except (TypeError, ValueError, AttributeError) as exc:
                raise KeyError("Plan not found") from exc
            row = conn.execute(
                "UPDATE plans SET status = 'approved', requires_approval = false, updated_at = now() "
                "WHERE id = %s RETURNING id", (lookup_id,)
            ).fetchone()
            if row is None:
                raise KeyError("Plan not found")
    return get_plan(plan_id)


def complete_plan_step(plan_id: str, step_id: str, evidence: str) -> dict[str, Any]:
    """Persist one verified step; only approved plans may advance."""
    with connection() as conn:
        if _sqlite():
            plan = conn.execute("SELECT status, requires_approval FROM plans WHERE id = ?", (plan_id,)).fetchone()
            if plan is None:
                raise KeyError("Plan not found")
            if bool(plan["requires_approval"]) or plan["status"] not in {"approved", "in_progress"}:
                raise PermissionError("Plan approval is required")
            step = conn.execute(
                "SELECT status FROM plan_steps WHERE id = ? AND plan_id = ?", (step_id, plan_id)
            ).fetchone()
            if step is None:
                raise KeyError("Plan step not found")
            if step["status"] != "pending":
                raise ValueError("Plan step is not pending")
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "UPDATE plan_steps SET status = 'completed', evidence = ? WHERE id = ? AND plan_id = ? AND status = 'pending'",
                (evidence, step_id, plan_id),
            )
            pending = conn.execute(
                "SELECT COUNT(*) AS count FROM plan_steps WHERE plan_id = ? AND status != 'completed'", (plan_id,)
            ).fetchone()["count"]
            conn.execute(
                "UPDATE plans SET status = ?, updated_at = ? WHERE id = ?",
                ("completed" if pending == 0 else "in_progress", now, plan_id),
            )
        else:
            lookup_id = UUID(plan_id)
            plan = conn.execute("SELECT status, requires_approval FROM plans WHERE id = %s", (lookup_id,)).fetchone()
            if plan is None:
                raise KeyError("Plan not found")
            if plan["requires_approval"] or plan["status"] not in {"approved", "in_progress"}:
                raise PermissionError("Plan approval is required")
            step = conn.execute(
                "SELECT status FROM plan_steps WHERE id = %s AND plan_id = %s", (UUID(step_id), lookup_id)
            ).fetchone()
            if step is None:
                raise KeyError("Plan step not found")
            if step["status"] != "pending":
                raise ValueError("Plan step is not pending")
            conn.execute(
                "UPDATE plan_steps SET status = 'completed', evidence = %s WHERE id = %s AND plan_id = %s AND status = 'pending'",
                (evidence, UUID(step_id), lookup_id),
            )
            pending = conn.execute(
                "SELECT COUNT(*) AS count FROM plan_steps WHERE plan_id = %s AND status != 'completed'", (lookup_id,)
            ).fetchone()["count"]
            conn.execute(
                "UPDATE plans SET status = %s, updated_at = now() WHERE id = %s",
                ("completed" if pending == 0 else "in_progress", lookup_id),
            )
    return get_plan(plan_id)
