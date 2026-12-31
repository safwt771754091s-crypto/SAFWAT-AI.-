from fastapi.testclient import TestClient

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
