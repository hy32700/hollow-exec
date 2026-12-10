"""Strict shared Pydantic schemas for HollowExec bricks, task sheets, 8B decisions, and runs."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

BrickType = Literal["tool_brick", "worker_ai_brick"]
DriverMode = Literal["python", "cli", "cdp", "uia", "dual_cli_uia", "mcp"]
CostTier = Literal["local_zero", "free_quota", "paid"]
RiskLevel = Literal["safe", "confirm", "blocked"]
DecisionType = Literal["call_brick", "retry_brick", "step_done", "ask_cloud", "task_done"]
RunStatus = Literal["running", "waiting_approval", "completed", "failed", "cancelled"]
StepStatus = Literal[
    "pending",
    "running",
    "waiting_approval",
    "completed",
    "failed",
    "escalated",
    "skipped",
    "cancelled",
]
ExecutionMode = Literal["live", "mock"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class BrickActionSpec(BaseModel):
    name: str
    description: str
    risk_level: RiskLevel = "safe"
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})


class BrickManifest(BaseModel):
    brick_id: str
    name: str
    version: str = "0.1.0"
    brick_type: BrickType
    driver_mode: DriverMode
    cost_tier: CostTier
    description: str
    keywords: list[str] = Field(default_factory=list)
    timeout_seconds: int = 60
    actions: list[BrickActionSpec] = Field(default_factory=list)


class BrickHealth(BaseModel):
    available: bool
    driver_mode: str
    details: str = ""


class BrickResult(BaseModel):
    ok: bool
    output: Any = None
    artifacts: list[str] = Field(default_factory=list)
    error: Optional[str] = None
    driver_used: str = ""


class TaskStep(BaseModel):
    step_id: int
    title: str
    instruction: str
    suggested_bricks: list[str] = Field(default_factory=list)
    expected_output: str = ""

    @field_validator("suggested_bricks", mode="before")
    @classmethod
    def _normalize_bricks(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [v] if v.strip() else []
        return [str(x).strip() for x in v if str(x).strip()]


class TaskSheet(BaseModel):
    task_id: str = Field(default_factory=lambda: f"task-{uuid.uuid4().hex[:8]}")
    title: str
    goal: str
    steps: list[TaskStep] = Field(min_length=1)


class ExecutorDecision(BaseModel):
    """Exact single-turn JSON schema emitted by the local Qwen3-8B Hollow Executor."""

    decision: DecisionType
    brick_id: Optional[str] = None
    action: Optional[str] = None
    params: dict[str, Any] = Field(default_factory=dict)
    risk_note: Optional[str] = None
    reason: str
    report: Optional[str] = None

    @field_validator("params", mode="before")
    @classmethod
    def _ensure_params_dict(cls, v: Any) -> dict[str, Any]:
        if v is None:
            return {}
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
            return {"raw": v}
        if isinstance(v, dict):
            return v
        return {"value": v}


# OpenAI-compatible response_format JSON Schema (llama-server / Ollama compatible)
EXECUTOR_DECISION_RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "executor_decision",
        "strict": False,
        "schema": {
            "type": "object",
            "properties": {
                "decision": {
                    "type": "string",
                    "enum": ["call_brick", "retry_brick", "step_done", "ask_cloud", "task_done"],
                },
                "brick_id": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "action": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "params": {"type": "object"},
                "risk_note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "reason": {"type": "string"},
                "report": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
            "required": ["decision", "brick_id", "action", "params", "risk_note", "reason", "report"],
            "additionalProperties": False,
        },
    },
}


class PendingApproval(BaseModel):
    step_id: int
    brick_id: str
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    risk_note: str
    risk_level: RiskLevel = "confirm"
    reason: str = ""


class StepExecutionState(BaseModel):
    step_id: int
    title: str
    instruction: str = ""
    expected_output: str = ""
    status: StepStatus = "pending"
    loaded_bricks: list[str] = Field(default_factory=list)
    attempts: int = 0
    brick_id: Optional[str] = None
    action: Optional[str] = None
    driver_used: Optional[str] = None
    cost_tier: Optional[str] = None
    decision: Optional[dict[str, Any]] = None
    result: Optional[dict[str, Any]] = None
    history: list[dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
    duration_ms: int = 0


class RunEvent(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    level: Literal["info", "warn", "error", "success"] = "info"
    event_type: str
    step_id: Optional[int] = None
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class RunState(BaseModel):
    run_id: str
    status: RunStatus = "running"
    mode: ExecutionMode = "mock"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    task_sheet: TaskSheet
    steps: list[StepExecutionState] = Field(default_factory=list)
    events: list[RunEvent] = Field(default_factory=list)
    pending_approval: Optional[PendingApproval] = None
    final_report_markdown: Optional[str] = None
    artifacts: list[str] = Field(default_factory=list)
    escalated: bool = False
    log_file: Optional[str] = None


class CreateRunRequest(BaseModel):
    raw_input: str
    mode: Optional[ExecutionMode] = None


class ApproveRequest(BaseModel):
    approved: bool
    comment: Optional[str] = None


_FENCED_JSON_RE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)```", re.DOTALL)


def _extract_balanced_json(text: str) -> Optional[str]:
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : idx + 1]
    return None


def parse_task_sheet(raw_input: str) -> TaskSheet:
    """Parse a TaskSheet from pure JSON or Markdown containing a fenced ```json block."""
    if not raw_input or not raw_input.strip():
        raise ValueError("任务单输入不能为空。")

    text = raw_input.strip()
    candidates: list[str] = []

    # 1. Try fenced code blocks first (most common when pasting from Cloud Brain)
    for match in _FENCED_JSON_RE.finditer(text):
        block = match.group(1).strip()
        if block.startswith("{"):
            candidates.append(block)

    # 2. Try raw input directly
    if text.startswith("{"):
        candidates.append(text)

    # 3. Try outermost balanced JSON object
    balanced = _extract_balanced_json(text)
    if balanced and balanced not in candidates:
        candidates.append(balanced)

    last_error: Optional[Exception] = None
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
            if not isinstance(payload, dict):
                continue
            # Support wrapper {"task_sheet": {...}} if Cloud Brain wraps it
            if "task_sheet" in payload and isinstance(payload["task_sheet"], dict):
                payload = payload["task_sheet"]
            if not payload.get("task_id"):
                payload["task_id"] = f"task-{uuid.uuid4().hex[:8]}"
            if not payload.get("title") and payload.get("goal"):
                payload["title"] = str(payload["goal"])[:48]
            if not payload.get("goal") and payload.get("title"):
                payload["goal"] = str(payload["title"])
            steps = payload.get("steps")
            if isinstance(steps, list):
                for idx, step in enumerate(steps, start=1):
                    if isinstance(step, dict):
                        step.setdefault("step_id", idx)
                        step.setdefault("title", f"步骤 {idx}")
                        step.setdefault("instruction", step.get("title", ""))
                        step.setdefault("suggested_bricks", [])
                        step.setdefault("expected_output", "")
            return TaskSheet.model_validate(payload)
        except Exception as exc:  # noqa: BLE001
            last_error = exc

    raise ValueError(
        f"无法解析任务单 JSON（请粘贴合法 JSON 或包含 ```json 代码块的云端大脑任务单）：{last_error or '未找到 JSON 对象'}"
    )
