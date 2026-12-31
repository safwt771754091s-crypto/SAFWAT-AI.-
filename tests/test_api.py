from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app import storage
from backend.app.main import app


client = TestClient(app)


def test_health_endpoint_reports_service_status():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "safwat-ai"}


def test_identity_endpoint_reports_approved_agent_identity():
    response = client.get("/api/v1/identity")
    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "SAFWAT AI"
    assert payload["language"] == "ar"
    assert payload["autonomy"] == "high_with_approval_gates"


def test_readiness_endpoint_checks_database(monkeypatch):
    monkeypatch.setattr(storage, "check_database", lambda: True)
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "connected"}


def test_readiness_endpoint_returns_503_when_database_is_unavailable(monkeypatch):
    def fail():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(storage, "check_database", fail)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["detail"] == "Database is not ready"


def test_projects_can_be_listed(monkeypatch):
    project = {
        "id": str(uuid4()),
        "name": "مشروع تجريبي",
        "description": "",
        "status": "active",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    monkeypatch.setattr(storage, "list_projects", lambda: [project])
    response = client.get("/api/v1/projects")
    assert response.status_code == 200
    assert response.json()[0]["name"] == "مشروع تجريبي"


def test_project_can_be_created(monkeypatch):
    project = {
        "id": str(uuid4()),
        "name": "مشروع جديد",
        "description": "وصف",
        "status": "active",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    captured = {}

    def create(name, description):
        captured["values"] = (name, description)
        return project

    monkeypatch.setattr(storage, "create_project", create)
    response = client.post(
        "/api/v1/projects",
        json={"name": " مشروع جديد ", "description": " وصف "},
    )
    assert response.status_code == 201
    assert captured["values"] == ("مشروع جديد", "وصف")
    assert response.json()["name"] == "مشروع جديد"


def test_project_name_must_not_be_empty():
    response = client.post("/api/v1/projects", json={"name": "   "})
    assert response.status_code == 422
