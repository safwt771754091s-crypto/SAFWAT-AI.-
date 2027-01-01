from fastapi.testclient import TestClient

from backend.app import model_gateway
from backend.app.main import app
from backend.app.auth import issue_token

client = TestClient(app)


def auth_headers(monkeypatch):
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 48)
    return {"Authorization": "Bearer " + issue_token("owner")}


def test_agent_status_requires_authentication():
    assert client.get("/api/v1/agent/status").status_code == 401


def test_agent_status_reports_model_availability(monkeypatch):
    headers = auth_headers(monkeypatch)
    monkeypatch.setattr(model_gateway, "model_status", lambda: {
        "available": False, "provider": "llama.cpp", "model": "test", "loaded_models": []
    })
    response = client.get("/api/v1/agent/status", headers=headers)
    assert response.status_code == 200
    assert response.json()["available"] is False
    assert response.json()["execution_tools_enabled"] is True
    assert response.json()["tool_execution_mode"] == "allowlist_one_tool_per_turn"


def test_agent_chat_requires_authentication():
    assert client.post("/api/v1/agent/chat", json={"message": "مرحبا"}).status_code == 401


def test_agent_chat_returns_local_model_answer(monkeypatch):
    headers = auth_headers(monkeypatch)
    monkeypatch.setattr(model_gateway, "chat", lambda message, history: {
        "answer": "أهلاً بك", "model": "test-local", "provider": "llama.cpp"
    })
    response = client.post("/api/v1/agent/chat", json={"message": "مرحبا"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["answer"] == "أهلاً بك"


def test_agent_chat_reports_unavailable_model(monkeypatch):
    headers = auth_headers(monkeypatch)
    def unavailable(*_args, **_kwargs):
        raise model_gateway.ModelUnavailable("Local model is unavailable")
    monkeypatch.setattr(model_gateway, "chat", unavailable)
    response = client.post("/api/v1/agent/chat", json={"message": "مرحبا"}, headers=headers)
    assert response.status_code == 503


def test_agent_start_and_stop_are_fixed_operations(monkeypatch):
    headers = auth_headers(monkeypatch)
    monkeypatch.setattr(model_gateway, "start_model", lambda: {"started": True, "pid": 123})
    monkeypatch.setattr(model_gateway, "stop_model", lambda: {"stopped": True})
    assert client.post("/api/v1/agent/start", headers=headers).json()["started"] is True
    assert client.post("/api/v1/agent/stop", headers=headers).json()["stopped"] is True


def test_agent_execute_requires_authentication():
    assert client.post("/api/v1/agent/execute", json={"message": "اعرض حالة الجهاز"}).status_code == 401


def test_agent_execute_audits_successful_tool(monkeypatch):
    from backend.app import agent_runtime, storage
    headers = auth_headers(monkeypatch)
    captured = {}
    monkeypatch.setattr(agent_runtime, "execute", lambda *_args, **_kwargs: {
        "kind": "tool_result", "tool": "system.info", "result": {"safe": True}
    })
    monkeypatch.setattr(storage, "record_audit", lambda *args, **kwargs: captured.update({"args": args}))
    response = client.post("/api/v1/agent/execute", json={"message": "اعرض حالة الجهاز"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["kind"] == "tool_result"
    assert captured["args"][1] == "agent.tool.executed"


def test_agent_write_requires_explicit_approval_and_executes_fixed_tool(monkeypatch):
    from backend.app import agent_tools, storage
    headers = auth_headers(monkeypatch)
    captured = {}
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args: captured.update({"name": name, "args": args}) or {"created": True})
    monkeypatch.setattr(storage, "record_audit", lambda *args, **kwargs: None)
    response = client.post("/api/v1/agent/approve-write", headers=headers, json={
        "tool": "workspace.write", "arguments": {"path": "approved.txt", "content": "safe"}
    })
    assert response.status_code == 200
    assert response.json()["approval"] == "explicit_owner_confirmation"
    assert captured == {"name": "workspace.write", "args": {"path": "approved.txt", "content": "safe"}}


def test_agent_write_approval_rejects_other_tools(monkeypatch):
    headers = auth_headers(monkeypatch)
    response = client.post("/api/v1/agent/approve-write", headers=headers, json={
        "tool": "system.shell", "arguments": {"command": "id"}
    })
    assert response.status_code == 400


def test_agent_edit_approval_requires_authentication():
    assert client.post("/api/v1/agent/approve-edit", json={"proposal_id": "00000000-0000-4000-8000-000000000000"}).status_code == 401


def test_agent_edit_approval_applies_staged_edit(monkeypatch):
    headers = auth_headers(monkeypatch)
    captured = {}
    monkeypatch.setattr(agent_tools := __import__("backend.app.agent_tools", fromlist=["agent_tools"]),
                        "approve_workspace_edit", lambda proposal_id: captured.update({"id": proposal_id}) or {"applied": True, "path": "notes.txt", "backup": ".backups/x.bak"})
    from backend.app import storage
    monkeypatch.setattr(storage, "record_audit", lambda *args, **kwargs: None)
    proposal_id = "00000000-0000-4000-8000-000000000000"
    response = client.post("/api/v1/agent/approve-edit", headers=headers, json={"proposal_id": proposal_id})
    assert response.status_code == 200
    assert response.json()["kind"] == "edit_applied"
    assert captured["id"] == proposal_id
