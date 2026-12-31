from typing import Any

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from backend.app import storage

app = FastAPI(title="SAFWAT AI", version="0.2.0")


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
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not ready",
        ) from exc
    return {"status": "ready", "database": "connected"}


@app.get("/api/v1/identity", tags=["agent"])
def identity() -> dict[str, object]:
    return {
        "name": "SAFWAT AI",
        "language": "ar",
        "mode": "standalone",
        "autonomy": "high_with_approval_gates",
        "operating_cycle": [
            "understand", "inspect", "analyze", "decide", "execute", "verify", "document"
        ],
    }


@app.get("/api/v1/projects", tags=["projects"])
def get_projects() -> list[dict[str, Any]]:
    try:
        return storage.list_projects()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Project storage is unavailable",
        ) from exc


@app.post("/api/v1/projects", status_code=status.HTTP_201_CREATED, tags=["projects"])
def post_project(project: ProjectCreate) -> dict[str, Any]:
    try:
        return storage.create_project(project.name.strip(), project.description.strip())
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Project storage is unavailable",
        ) from exc
