"""Read-only system endpoints that back the Overview, Execution Monitor, Tool Registry and Settings pages."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.hyperagent.executions import execution_store
from app.hyperagent.tool_runtime import REGISTRY, describe_tools, run_tool

router = APIRouter(tags=["System"])


class ToolTestRequest(BaseModel):
    input: str = Field(default="", max_length=2000)


@router.get("/tools")
async def list_tools():
    return describe_tools()


@router.post("/tools/{name}/test")
async def test_tool(name: str, body: ToolTestRequest):
    spec = REGISTRY.get(name)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown tool '{name}'.")
    return run_tool(name, body.input or spec.example_input).to_dict()


@router.get("/executions")
async def list_executions(limit: int = 50):
    return execution_store.list(max(1, min(limit, 200)))


@router.get("/executions/{task_id}")
async def get_execution(task_id: str):
    rec = execution_store.get(task_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Execution '{task_id}' not found.")
    return rec


@router.get("/stats")
async def stats():
    return {"executions": execution_store.stats()}


@router.get("/settings")
async def public_settings():
    """Non-secret configuration only. Never returns API keys."""
    return {
        "mock_mode": settings.MOCK_MODE,
        "llm_ready": settings.llm_ready,
        "llm_provider": "openai" if settings.OPENAI_API_KEY else None,
        "llm_model": settings.OPENAI_MODEL if settings.llm_ready else None,
        "gemini_key_present_but_unsupported": bool(settings.GEMINI_API_KEY),
        "cors_open_to_all": settings.ALLOWED_ORIGINS.strip() in ("", "*"),
    }
