import hashlib
from datetime import datetime, timezone
from uuid import uuid4
from fastapi.testclient import TestClient
from backend.app import auth, storage
from backend.app.main import app

client = TestClient(app)

def configure(monkeypatch):
    salt = b"0123456789abcdef"
    digest = hashlib.pbkdf2_hmac("sha256", b"test-password", salt, 310000).hex()
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 48)
    monkeypatch.setenv("AUTH_USERNAME", "owner")
    monkeypatch.setenv("AUTH_PASSWORD_HASH", f"pbkdf2_sha256$310000${salt.hex()}${digest}")

def token(monkeypatch):
    configure(monkeypatch)
    return auth.issue_token("owner")

def test_health_endpoint_reports_service_status():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "safwat-ai"}

def test_login_issues_token(monkeypatch):
    configure(monkeypatch)
    response = client.post("/api/v1/auth/login", json={"username": "owner", "password": "test-password"})
    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"

def test_login_rejects_wrong_password(monkeypatch):
    configure(monkeypatch)
    assert client.post("/api/v1/auth/login", json={"username": "owner", "password": "bad"}).status_code == 401

def test_identity_requires_token(monkeypatch):
    signed = token(monkeypatch)
    assert client.get("/api/v1/identity").status_code == 401
    response = client.get("/api/v1/identity", headers={"Authorization": f"Bearer {signed}"})
    assert response.status_code == 200
    assert response.json()["authenticated_as"] == "owner"

def test_token_accepts_username_containing_dot(monkeypatch):
    configure(monkeypatch)
    signed = auth.issue_token("owner.account")
    response = client.get("/api/v1/identity", headers={"Authorization": f"Bearer {signed}"})
    assert response.status_code == 200
    assert response.json()["authenticated_as"] == "owner.account"

def test_readiness_endpoint_checks_database(monkeypatch):
    monkeypatch.setattr(storage, "check_database", lambda: True)
    assert client.get("/health/ready").status_code == 200

def test_readiness_endpoint_returns_503_when_database_is_unavailable(monkeypatch):
    monkeypatch.setattr(storage, "check_database", lambda: (_ for _ in ()).throw(RuntimeError()))
    assert client.get("/health/ready").status_code == 503

def test_projects_require_authentication():
    assert client.get("/api/v1/projects").status_code == 401

def test_projects_can_be_listed(monkeypatch):
    signed = token(monkeypatch)
    project = {"id": str(uuid4()), "name": "مشروع تجريبي", "description": "", "status": "active",
               "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    monkeypatch.setattr(storage, "list_projects", lambda: [project])
    response = client.get("/api/v1/projects", headers={"Authorization": f"Bearer {signed}"})
    assert response.status_code == 200 and response.json()[0]["name"] == "مشروع تجريبي"

def test_project_can_be_created(monkeypatch):
    signed = token(monkeypatch)
    project = {"id": str(uuid4()), "name": "مشروع جديد", "description": "وصف", "status": "active",
               "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    captured = {}
    def create(name, description):
        captured["values"] = (name, description)
        return project
    monkeypatch.setattr(storage, "create_project", create)
    response = client.post("/api/v1/projects", json={"name": " مشروع جديد ", "description": " وصف "},
                           headers={"Authorization": f"Bearer {signed}"})
    assert response.status_code == 201
    assert captured["values"] == ("مشروع جديد", "وصف")

def test_project_name_must_not_be_empty(monkeypatch):
    signed = token(monkeypatch)
    response = client.post("/api/v1/projects", json={"name": "   "},
                           headers={"Authorization": f"Bearer {signed}"})
    assert response.status_code == 422

def test_local_file_upload_and_download(monkeypatch, tmp_path):
    signed = token(monkeypatch)
    monkeypatch.setenv("LOCAL_FILES_DIR", str(tmp_path))
    metadata = {}
    def register(file_id, filename, size_bytes, username):
        metadata.update({"id": file_id, "filename": filename, "size_bytes": size_bytes, "uploaded_by": username})
        return metadata
    monkeypatch.setattr(storage, "register_file", register)
    headers = {"Authorization": f"Bearer {signed}"}
    response = client.post("/api/v1/files", files={"upload": ("hello.txt", b"hello local device", "text/plain")}, headers=headers)
    assert response.status_code == 201
    file_id = response.json()["id"]
    monkeypatch.setattr(storage, "get_file", lambda requested_id: metadata)
    downloaded = client.get(f"/api/v1/files/{file_id}/download", headers=headers)
    assert downloaded.status_code == 200 and downloaded.content == b"hello local device"


def test_sqlite_local_storage_persists_projects_and_files(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'safwat.db'}")
    assert storage.check_database() is True
    project = storage.create_project("مشروع الهاتف", "بيانات محلية")
    assert storage.list_projects()[0]["id"] == project["id"]
    metadata = storage.register_file(str(uuid4()), "محضر.pdf", 1200, "owner")
    assert storage.get_file(metadata["id"])["filename"] == "محضر.pdf"
    assert storage.list_files()[0]["id"] == metadata["id"]


def test_sqlite_schema_initializes_agent_tables_and_is_idempotent(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'safwat.db'}")
    assert storage.check_database() is True
    with storage.connection() as conn:
        names = {
            row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"projects", "local_files", "tasks", "decisions", "memories", "audit_events"} <= names
    # Opening the same database again must preserve its existing records.
    project = storage.create_project("مشروع مستمر", "")
    assert storage.check_database() is True
    assert any(item["id"] == project["id"] for item in storage.list_projects())


def test_local_agent_records_can_be_created_and_listed(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'agent.db'}")
    project = storage.create_project("مشروع الوكيل", "")
    task = storage.create_task("تحليل المتطلبات", project["id"], "queued", 2, True, None)
    decision = storage.create_decision("اعتماد التشغيل المحلي", "حماية البيانات", "اعتماد SQLite", project["id"])
    memory = storage.create_memory("preference", "اللغة العربية", "user", project["id"])
    assert storage.list_agent_records("tasks", project["id"])[0]["id"] == task["id"]
    assert storage.list_agent_records("decisions", project["id"])[0]["id"] == decision["id"]
    assert storage.list_agent_records("memories", project["id"])[0]["id"] == memory["id"]


def test_agent_record_api_requires_auth_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'api-agent.db'}")
    signed = token(monkeypatch)
    headers = {"Authorization": f"Bearer {signed}"}
    assert client.get("/api/v1/tasks").status_code == 401
    created = client.post("/api/v1/tasks", json={"title": "اختبار الوكيل", "priority": 1}, headers=headers)
    assert created.status_code == 201
    assert created.json()["title"] == "اختبار الوكيل"
    assert client.get("/api/v1/tasks", headers=headers).json()[0]["id"] == created.json()["id"]
    decision = client.post("/api/v1/decisions", json={
        "title": "قرار", "rationale": "سبب", "decision": "تنفيذ"
    }, headers=headers)
    assert decision.status_code == 201
    memory = client.post("/api/v1/memories", json={
        "memory_type": "preference", "content": "محلي أولاً"
    }, headers=headers)
    assert memory.status_code == 201
    assert client.get("/api/v1/memories", headers=headers).json()[0]["content"] == "محلي أولاً"



def test_task_requires_explicit_approval_and_records_audit(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'approval.db'}")
    signed = token(monkeypatch)
    headers = {"Authorization": f"Bearer {signed}"}
    created = client.post("/api/v1/tasks", json={
        "title": "مهمة حساسة", "requires_approval": True
    }, headers=headers)
    assert created.status_code == 201
    task_id = created.json()["id"]
    assert created.json()["status"] == "blocked"
    assert created.json()["requires_approval"] is True

    denied = client.patch(f"/api/v1/tasks/{task_id}", json={"status": "in_progress"}, headers=headers)
    assert denied.status_code == 403
    assert client.get("/api/v1/audit", headers=headers).json()[0]["action"] == "task.status_change_denied"

    approved = client.post(f"/api/v1/tasks/{task_id}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "queued"
    assert approved.json()["requires_approval"] is False

    started = client.patch(f"/api/v1/tasks/{task_id}", json={"status": "in_progress"}, headers=headers)
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"
    events = client.get("/api/v1/audit", headers=headers).json()
    assert any(event["action"] == "task.approved" for event in events)


def test_task_update_rejects_missing_task(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'missing-task.db'}")
    signed = token(monkeypatch)
    response = client.patch("/api/v1/tasks/not-found", json={"status": "completed"},
                            headers={"Authorization": f"Bearer {signed}"})
    assert response.status_code == 404


def test_plan_creation_requires_auth_and_approval(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'plans.db'}")
    assert client.get("/api/v1/plans").status_code == 401
    signed = token(monkeypatch)
    headers = {"Authorization": f"Bearer {signed}"}

    created = client.post("/api/v1/plans", json={
        "goal": "تجهيز بيئة محلية",
        "steps": ["فحص المتطلبات", "إعداد البيئة", "التحقق"]
    }, headers=headers)
    assert created.status_code == 201
    plan = created.json()
    assert plan["status"] == "draft"
    assert plan["requires_approval"] is True
    assert plan["execution_enabled"] is False
    assert [step["position"] for step in plan["steps"]] == [1, 2, 3]

    approved = client.post(f"/api/v1/plans/{plan['id']}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["requires_approval"] is False
    assert approved.json()["execution_enabled"] is False
    assert client.get("/api/v1/plans", headers=headers).json()[0]["id"] == plan["id"]


def test_plan_rejects_blank_steps_and_unknown_approval(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'invalid-plans.db'}")
    signed = token(monkeypatch)
    headers = {"Authorization": f"Bearer {signed}"}
    invalid = client.post("/api/v1/plans", json={
        "goal": "هدف", "steps": [" ", ""]
    }, headers=headers)
    assert invalid.status_code == 422
    assert client.post("/api/v1/plans/not-found/approve", headers=headers).status_code == 404


def test_plan_execution_requires_approval_and_runs_one_safe_step(monkeypatch, tmp_path):
    from backend.app import agent_tools
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'plan-run.db'}")
    headers = {"Authorization": f"Bearer {token(monkeypatch)}"}
    created = client.post("/api/v1/plans", json={
        "goal": "فحص الجهاز", "steps": ["system.info", "repository.status"]
    }, headers=headers)
    assert created.status_code == 201
    plan = created.json()
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args: calls.append((name, args)) or {"ok": True})
    blocked = client.post(f"/api/v1/plans/{plan['id']}/execute-next", headers=headers)
    assert blocked.status_code == 409
    assert calls == []
    approved = client.post(f"/api/v1/plans/{plan['id']}/approve", headers=headers)
    assert approved.status_code == 200
    first = client.post(f"/api/v1/plans/{plan['id']}/execute-next", headers=headers)
    assert first.status_code == 200
    assert first.json()["executed"] is True
    assert first.json()["tool"] == "system.info"
    assert first.json()["plan"]["status"] == "in_progress"
    assert first.json()["plan"]["steps"][0]["status"] == "completed"
    assert len(calls) == 1
    second = client.post(f"/api/v1/plans/{plan['id']}/execute-next", headers=headers)
    assert second.status_code == 200
    assert second.json()["tool"] == "repository.status"
    assert second.json()["plan"]["status"] == "completed"
    assert len(calls) == 2
    finished = client.post(f"/api/v1/plans/{plan['id']}/execute-next", headers=headers)
    assert finished.status_code == 200
    assert finished.json()["executed"] is False
    assert len(calls) == 2


def test_plan_execution_blocks_unsupported_step(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'plan-unsafe.db'}")
    headers = {"Authorization": f"Bearer {token(monkeypatch)}"}
    created = client.post("/api/v1/plans", json={
        "goal": "تعديل ملف", "steps": ["احذف الملفات القديمة"]
    }, headers=headers)
    plan = created.json()
    client.post(f"/api/v1/plans/{plan['id']}/approve", headers=headers)
    response = client.post(f"/api/v1/plans/{plan['id']}/execute-next", headers=headers)
    assert response.status_code == 409
    current = client.get("/api/v1/plans", headers=headers).json()[0]
    assert current["steps"][0]["status"] == "pending"
