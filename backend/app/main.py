import json
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from backend.app import auth, file_storage, storage, planner, model_gateway, agent_runtime, agent_tools

app = FastAPI(title="SAFWAT AI", version="0.5.0")


@app.get("/", include_in_schema=False)
def command_center() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html", media_type="text/html; charset=utf-8")


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=1024)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)

    @field_validator("name")
    @classmethod
    def name_must_contain_non_whitespace(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Project name must not be empty")
        return normalized


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "safwat-ai"}


@app.get("/health/ready", tags=["system"])
def readiness() -> dict[str, str]:
    try:
        if not storage.check_database():
            raise RuntimeError("Database readiness query failed")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is not ready") from exc
    return {"status": "ready", "database": "connected"}


@app.post("/api/v1/auth/login", tags=["auth"])
def login(payload: LoginRequest) -> dict[str, str | int]:
    import os
    expected_user = os.getenv("AUTH_USERNAME", "owner")
    if payload.username != expected_user or not auth.password_matches(payload.password):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return {"access_token": auth.issue_token(payload.username), "token_type": "bearer", "expires_in": auth.TOKEN_TTL_SECONDS}


@app.get("/api/v1/identity", tags=["agent"])
def identity(user: str = Depends(auth.require_user)) -> dict[str, object]:
    return {
        "name": "SAFWAT AI", "language": "ar", "mode": "standalone",
        "autonomy": "high_with_approval_gates", "authenticated_as": user,
        "operating_cycle": ["understand", "inspect", "analyze", "decide", "execute", "verify", "document"],
    }


@app.get("/api/v1/projects", tags=["projects"])
def get_projects(_: str = Depends(auth.require_user)) -> list[dict[str, Any]]:
    try:
        return storage.list_projects()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Project storage is unavailable") from exc


@app.post("/api/v1/projects", status_code=201, tags=["projects"])
def post_project(project: ProjectCreate, _: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        return storage.create_project(project.name, project.description.strip())
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Project storage is unavailable") from exc




class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    project_id: str | None = None
    status: str = Field(default="queued", pattern="^(queued|in_progress|blocked|completed|cancelled)$")
    priority: int = Field(default=3, ge=1, le=5)
    requires_approval: bool = False
    result_summary: str | None = Field(default=None, max_length=4000)

    @field_validator("title")
    @classmethod
    def task_title_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Task title must not be empty")
        return value.strip()


class PlanCreate(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    steps: list[str] = Field(min_length=1, max_length=50)
    project_id: str | None = None

    @field_validator("goal")
    @classmethod
    def normalize_goal(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Plan goal must not be empty")
        return value.strip()

    @field_validator("steps")
    @classmethod
    def normalize_steps(cls, value: list[str]) -> list[str]:
        normalized = [step.strip() for step in value if step.strip()]
        if not normalized:
            raise ValueError("At least one non-empty plan step is required")
        return normalized


@app.get("/api/v1/plans", tags=["planning"])
def get_plans(_: str = Depends(auth.require_user)) -> list[dict[str, Any]]:
    try:
        return storage.list_plans()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Plan storage is unavailable") from exc


@app.post("/api/v1/plans", status_code=201, tags=["planning"])
def post_plan(payload: PlanCreate, user: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        draft = planner.build_plan(payload.goal, payload.steps)
        plan = storage.create_plan(draft["goal"], [step["title"] for step in draft["steps"]],
                                   user, payload.project_id)
        storage.record_audit(user, "plan.created", f"plan:{plan['id']}", "success")
        return plan
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Plan creation failed") from exc


@app.post("/api/v1/plans/{plan_id}/execute-next", tags=["planning"])
def execute_next_plan_step(plan_id: str, user: str = Depends(auth.require_user)) -> dict[str, Any]:
    """Execute exactly one explicitly named, read-only registered tool."""
    safe_steps = {
        "system.info": ("system.info", {}),
        "معلومات الجهاز": ("system.info", {}),
        "repository.status": ("repository.status", {}),
        "حالة المستودع": ("repository.status", {}),
        "files.list": ("files.list", {}),
        "قائمة الملفات": ("files.list", {}),
        "workspace.list": ("workspace.list", {}),
        "قائمة مساحة العمل": ("workspace.list", {}),
    }
    try:
        plan = storage.get_plan(plan_id)
        pending = next((step for step in plan["steps"] if step["status"] == "pending"), None)
        if pending is None:
            return {"plan": plan, "executed": False, "message": "لا توجد خطوة معلقة."}
        if plan["requires_approval"] or plan["status"] not in {"approved", "in_progress"}:
            raise HTTPException(status_code=409, detail="Plan requires approval before execution")
        action = safe_steps.get(pending["title"].strip().lower())
        if action is None:
            storage.record_audit(user, "plan.step.blocked", f"plan:{plan_id}/step:{pending['id']}", "approval_required")
            raise HTTPException(status_code=409, detail="This step is not an approved read-only action; it remains pending for explicit handling")
        tool_name, arguments = action
        result = agent_tools.run_tool(tool_name, arguments)
        evidence = json.dumps({"tool": tool_name, "result": result}, ensure_ascii=False, default=str)
        updated = storage.complete_plan_step(plan_id, str(pending["id"]), evidence)
        storage.record_audit(user, "plan.step.executed", f"plan:{plan_id}/step:{pending['id']}", "success",
                             json.dumps({"tool": tool_name}, ensure_ascii=False))
        return {"plan": updated, "executed": True, "step": pending["title"],
                "tool": tool_name, "result": result}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Plan or plan step not found") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail="Plan approval is required") from exc
    except (ValueError, OSError, TimeoutError) as exc:
        storage.record_audit(user, "plan.step.failed", f"plan:{plan_id}", "failed")
        raise HTTPException(status_code=502, detail="Plan step execution failed") from exc


@app.post("/api/v1/plans/{plan_id}/approve", tags=["planning"])
def post_plan_approval(plan_id: str, user: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        plan = storage.approve_plan(plan_id)
        storage.record_audit(user, "plan.approved", f"plan:{plan_id}", "success")
        return plan
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Plan not found") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Plan approval failed") from exc


class DecisionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    rationale: str = Field(min_length=1, max_length=8000)
    decision: str = Field(min_length=1, max_length=8000)
    project_id: str | None = None


class MemoryCreate(BaseModel):
    memory_type: str = Field(min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=12000)
    source: str = Field(default="user_or_agent", max_length=120)
    project_id: str | None = None


@app.get("/api/v1/tasks", tags=["tasks"])
def get_tasks(project_id: str | None = None, _: str = Depends(auth.require_user)) -> list[dict[str, Any]]:
    try:
        return storage.list_agent_records("tasks", project_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Task storage is unavailable") from exc


@app.post("/api/v1/tasks", status_code=201, tags=["tasks"])
def post_task(payload: TaskCreate, _: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        task_status = "blocked" if payload.requires_approval else payload.status
        task = storage.create_task(payload.title, payload.project_id, task_status, payload.priority,
                                   payload.requires_approval, payload.result_summary)
        storage.record_audit(_, "task.created", f"task:{task['id']}", "success",
                             '{"requires_approval":' + str(payload.requires_approval).lower() + '}')
        return task
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Task storage is unavailable") from exc



class TaskStatusUpdate(BaseModel):
    status: str = Field(pattern="^(queued|in_progress|blocked|completed|cancelled)$")


@app.patch("/api/v1/tasks/{task_id}", tags=["tasks"])
def patch_task(task_id: str, payload: TaskStatusUpdate,
               user: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        task = storage.update_task(task_id, payload.status)
        storage.record_audit(user, "task.status_changed", f"task:{task_id}", "success",
                             '{"status":"' + payload.status + '"}')
        return task
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    except PermissionError as exc:
        storage.record_audit(user, "task.status_change_denied", f"task:{task_id}", "denied")
        raise HTTPException(status_code=403, detail="Task approval is required before execution") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Task storage is unavailable") from exc


@app.post("/api/v1/tasks/{task_id}/approve", tags=["tasks"])
def post_task_approval(task_id: str, user: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        task = storage.approve_task(task_id)
        storage.record_audit(user, "task.approved", f"task:{task_id}", "success")
        return task
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Task approval failed") from exc


@app.get("/api/v1/audit", tags=["audit"])
def get_audit(limit: int = 50, user: str = Depends(auth.require_user)) -> list[dict[str, Any]]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="Limit must be between 1 and 200")
    try:
        return storage.list_audit_events(limit)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Audit log is unavailable") from exc


@app.get("/api/v1/decisions", tags=["decisions"])
def get_decisions(project_id: str | None = None, _: str = Depends(auth.require_user)) -> list[dict[str, Any]]:
    try:
        return storage.list_agent_records("decisions", project_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Decision storage is unavailable") from exc


@app.post("/api/v1/decisions", status_code=201, tags=["decisions"])
def post_decision(payload: DecisionCreate, _: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        return storage.create_decision(payload.title.strip(), payload.rationale.strip(),
                                       payload.decision.strip(), payload.project_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Decision storage is unavailable") from exc


@app.get("/api/v1/memories", tags=["memory"])
def get_memories(project_id: str | None = None, _: str = Depends(auth.require_user)) -> list[dict[str, Any]]:
    try:
        return storage.list_agent_records("memories", project_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Memory storage is unavailable") from exc


@app.post("/api/v1/memories", status_code=201, tags=["memory"])
def post_memory(payload: MemoryCreate, _: str = Depends(auth.require_user)) -> dict[str, Any]:
    try:
        return storage.create_memory(payload.memory_type.strip(), payload.content.strip(),
                                     payload.source.strip(), payload.project_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Memory storage is unavailable") from exc


@app.post("/api/v1/files", status_code=201, tags=["files"])
async def upload_file(
    upload: UploadFile = File(...), user: str = Depends(auth.require_user)
) -> dict[str, Any]:
    saved = await file_storage.save_upload(upload)
    try:
        return storage.register_file(
            saved["id"], saved["filename"], saved["size_bytes"], user
        )
    except Exception as exc:
        file_storage.file_path(saved["id"]).unlink(missing_ok=True)
        raise HTTPException(status_code=503, detail="File metadata storage is unavailable") from exc


@app.get("/api/v1/files", tags=["files"])
def get_files(_: str = Depends(auth.require_user)) -> list[dict[str, Any]]:
    try:
        return storage.list_files()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="File metadata storage is unavailable") from exc


@app.get("/api/v1/files/{file_id}/download", tags=["files"])
def download_file(file_id: str, _: str = Depends(auth.require_user)) -> FileResponse:
    metadata = storage.get_file(file_id)
    path = file_storage.file_path(file_id)
    return FileResponse(path, filename=metadata["filename"], media_type="application/octet-stream")


class AgentChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=6000)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=8)

    @field_validator("message")
    @classmethod
    def normalize_agent_message(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Message must not be empty")
        return normalized


@app.get("/api/v1/agent/status", tags=["agent"])
def agent_status(_: str = Depends(auth.require_user)) -> dict[str, object]:
    status_data = model_gateway.model_status()
    status_data["execution_tools_enabled"] = True
    status_data["tool_execution_mode"] = "allowlist_one_tool_per_turn"
    status_data["mode"] = "local_model_with_guarded_tools"
    return status_data


@app.post("/api/v1/agent/chat", tags=["agent"])
def agent_chat(payload: AgentChatRequest, _: str = Depends(auth.require_user)) -> dict[str, str]:
    try:
        return model_gateway.chat(payload.message, payload.history)
    except model_gateway.ModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/agent/start", tags=["agent"])
def agent_start_model(_: str = Depends(auth.require_user)) -> dict[str, object]:
    try:
        return model_gateway.start_model()
    except model_gateway.ModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/v1/agent/stop", tags=["agent"])
def agent_stop_model(_: str = Depends(auth.require_user)) -> dict[str, object]:
    try:
        return model_gateway.stop_model()
    except model_gateway.ModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/v1/agent/tools", tags=["agent"])
def agent_tools_list(_: str = Depends(auth.require_user)) -> list[dict[str, object]]:
    return agent_tools.TOOL_DESCRIPTIONS


class AgentWriteApproval(BaseModel):
    tool: str = Field(min_length=1, max_length=80)
    arguments: dict[str, Any]


@app.post("/api/v1/agent/approve-write", tags=["agent"])
def agent_approve_write(payload: AgentWriteApproval, user: str = Depends(auth.require_user)) -> dict[str, object]:
    """Execute only the fixed workspace.create operation after an explicit owner action."""
    if payload.tool != "workspace.write":
        raise HTTPException(status_code=400, detail="Only workspace.write can be approved here")
    try:
        result = agent_tools.run_tool("workspace.write", payload.arguments)
        storage.record_audit(user, "agent.tool.approved_and_executed", "workspace.write", "success")
        return {"kind": "tool_result", "tool": "workspace.write", "result": result,
                "approval": "explicit_owner_confirmation"}
    except (ValueError, OSError) as exc:
        storage.record_audit(user, "agent.tool.approved_failed", "workspace.write", "failed")
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class AgentEditApproval(BaseModel):
    proposal_id: str = Field(min_length=36, max_length=36)


@app.post("/api/v1/agent/approve-edit", tags=["agent"])
def agent_approve_edit(payload: AgentEditApproval, user: str = Depends(auth.require_user)) -> dict[str, object]:
    """Apply a staged workspace edit after the owner explicitly approves it."""
    try:
        result = agent_tools.approve_workspace_edit(payload.proposal_id)
        storage.record_audit(user, "agent.workspace_edit.approved_and_applied",
                             str(result.get("path")), "success",
                             json.dumps({"proposal_id": payload.proposal_id,
                                         "backup": result.get("backup")}, ensure_ascii=False))
        return {"kind": "edit_applied", "approval": "explicit_owner_confirmation",
                "result": result}
    except (ValueError, OSError) as exc:
        storage.record_audit(user, "agent.workspace_edit.approval_failed",
                             payload.proposal_id, "failed")
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/v1/agent/execute", tags=["agent"])
def agent_execute(payload: AgentChatRequest, user: str = Depends(auth.require_user)) -> dict[str, object]:
    try:
        result = agent_runtime.execute(payload.message, payload.history)
        if result.get("kind") == "tool_result":
            storage.record_audit(user, "agent.tool.executed", str(result.get("tool")), "success")
        elif result.get("kind") == "tool_error":
            storage.record_audit(user, "agent.tool.failed", str(result.get("tool")), "failed")
        return result
    except model_gateway.ModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
