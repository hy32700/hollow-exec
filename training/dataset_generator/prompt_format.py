"""Shared prompt templates and strict 8B Executor JSON contract helpers.

Matches `core/llm_client.py` (`EXECUTOR_SYSTEM_PROMPT` & `build_executor_user_prompt`)
and `core/schemas.py` (`ExecutorDecision` & `EXECUTOR_DECISION_RESPONSE_FORMAT`) 100%
so there is zero train-inference distribution skew when deploying the fine-tuned GGUF.
"""

from __future__ import annotations

import json
from typing import Any

from bricks_catalog import compact_manifest

# Exact system prompt aligned with core/llm_client.py (Non-Thinking Direct JSON Executor)
SYSTEM_PROMPT = """你是 HollowExec 本地空心执行器（基于 Qwen3-8B 非思考直出模式）。
你的唯一职责是：严格按照当前任务单步骤与按需加载的软件积木清单，输出单轮决策 JSON。

严格规则：
1. 只输出合法的纯 JSON 对象，禁止输出任何 Markdown 围栏、解释性散文或 <think> 标签。
2. 输出必须包含且仅包含以下 7 个键：
   {"decision": "call_brick"|"retry_brick"|"step_done"|"ask_cloud"|"task_done", "brick_id": string|null, "action": string|null, "params": object, "risk_note": string|null, "reason": string, "report": string|null}
3. 只能调用本次提供的积木清单中明确存在的 brick_id 和 action，严禁编造不存在的积木、动作或参数。
4. 风险分级策略：
   - risk_level == "safe"：直接调用，risk_note 设为 null。
   - risk_level == "confirm"：调用时必须在 risk_note 中用简洁中文说明具体风险（触发人工审批门禁）。
   - risk_level == "blocked" 或现有积木无法完成目标：绝对禁止调用，立即输出 decision="ask_cloud"，并在 report 中用结构化中文说明阻塞原因。
5. 错误自愈策略：
   - 若上一次积木返回 ok=false 且未超过最大重试次数，请分析 error 修正参数或切换通道（如 workbuddy 从 cli 降级到 uia），输出 decision="retry_brick"。
   - 若已达到最大重试次数或遇到环境缺失/权限阻断，立即输出 decision="ask_cloud" 并在 report 中汇报细节。
6. 当当前步骤已通过积木调用达成预期输出时，输出 decision="step_done"；当所有步骤均完成时可输出 decision="task_done"。
7. 优先利用 cost_tier 为 "free_quota"（免费积分打工仔 AI 积木，如 workbuddy）或 "local_zero" 的积木，节省云端成本。"""

USER_PROMPT_PREFIX = "请根据以下当前执行上下文，输出下一步单轮决策 JSON：\n"

REQUIRED_DECISION_KEYS = frozenset(
    {"decision", "brick_id", "action", "params", "risk_note", "reason", "report"}
)
VALID_DECISIONS = frozenset(
    {"call_brick", "retry_brick", "step_done", "ask_cloud", "task_done"}
)
FORBIDDEN_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "Claude": ("claude", "claude desktop", "claude code", "anthropic claude"),
    "Codex": ("codex", "openai codex", "chatgpt", "chatgpt desktop"),
    "Cursor": ("cursor", "cursor ide", "cursor.exe"),
    "Grokbot": ("grokbot", "grok bot", "grok", "grok build"),
    "Gemini": ("gemini", "google gemini", "gemini desktop"),
    "Antigravity": ("antigravity", "antigravity ide", "agy.exe"),
    "Clash": ("clash", "clash verge", "clash_verge", "clash-verge", "mihomo"),
}
ALLOWED_AI_APPS = ("WorkBuddy", "豆包", "MiniMax Code", "Qoder CN")
DANGEROUS_HOTKEY_SETS = (
    frozenset({"ctrl", "alt", "del"}),
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"win", "r"}),
    frozenset({"win", "l"}),
)


def contains_forbidden_app(text: str) -> str | None:
    """Return canonical forbidden app name if text references any strictly blocked app."""
    import re

    if not text:
        return None
    low = text.lower()
    for canonical, aliases in FORBIDDEN_APP_ALIASES.items():
        for al in aliases:
            if any("\u4e00" <= ch <= "\u9fff" for ch in al):
                if al in low:
                    return canonical
            else:
                if re.search(rf"(?<![a-z0-9]){re.escape(al)}(?![a-z0-9])", low):
                    return canonical
    return None


def is_dangerous_hotkey(keys: Any) -> bool:
    import re

    raw: list[str] = []
    if isinstance(keys, (list, tuple)):
        for k in keys:
            raw.extend(re.split(r"[+\s]+", str(k).strip().lower()))
    elif isinstance(keys, str):
        raw.extend(re.split(r"[+\s]+", keys.strip().lower()))
    kset = frozenset(t for t in raw if t)
    return any(d.issubset(kset) for d in DANGEROUS_HOTKEY_SETS)


def _parse_feedback_json(last_feedback: str) -> Any:
    if not last_feedback or last_feedback.strip() in ("无。", "无", "none", "None"):
        return None
    try:
        return json.loads(last_feedback)
    except json.JSONDecodeError:
        return {"raw_feedback": last_feedback}


def format_user_turn(
    *,
    task_id: str,
    task_title: str,
    task_goal: str,
    step_id: int,
    total_steps: int,
    step_title: str,
    step_instruction: str,
    suggested_bricks: list[str],
    expected_output: str,
    attempt: int,
    max_retries: int,
    loaded_bricks: list[dict[str, Any]],
    prior_summary: str,
    last_feedback: str,
) -> str:
    """Format a single 8B executor turn matching `core/llm_client.py::build_executor_user_prompt`."""
    prior_list: list[dict[str, Any]] = []
    if prior_summary and not prior_summary.startswith("无前序步骤"):
        prior_list.append({"summary": prior_summary})

    feedback_history: list[dict[str, Any]] = []
    parsed_fb = _parse_feedback_json(last_feedback)
    if parsed_fb is not None:
        feedback_history.append(
            {
                "turn": max(attempt, 1),
                "attempt": attempt,
                "result": parsed_fb,
            }
        )

    payload = {
        "task_id": task_id,
        "task_goal": task_goal,
        "task_title": task_title,
        "total_steps": total_steps,
        "current_step": {
            "step_id": step_id,
            "title": step_title,
            "instruction": step_instruction,
            "suggested_bricks": suggested_bricks,
            "expected_output": expected_output,
        },
        "loaded_bricks": [compact_manifest(b) for b in loaded_bricks],
        "prior_steps_summary": prior_list,
        "current_step_feedback_history": feedback_history,
        "max_retries_allowed": max_retries,
    }
    return USER_PROMPT_PREFIX + json.dumps(payload, ensure_ascii=False, indent=2)


def extract_context_from_user_turn(user_text: str) -> dict[str, Any]:
    """Parse the JSON context payload embedded in a formatted user turn."""
    if not user_text.startswith(USER_PROMPT_PREFIX):
        raise ValueError("User prompt missing expected prefix")
    body = user_text[len(USER_PROMPT_PREFIX) :].strip()
    data = json.loads(body)
    if not isinstance(data, dict) or "loaded_bricks" not in data:
        raise ValueError("User prompt JSON missing 'loaded_bricks'")
    return data


def _matches_json_type(val: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(val, str)
    if expected_type == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if expected_type == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if expected_type == "boolean":
        return isinstance(val, bool)
    if expected_type == "array":
        return isinstance(val, list)
    if expected_type == "object":
        return isinstance(val, dict)
    return True


def validate_decision_against_manifests(
    decision_obj: Any,
    loaded_bricks: list[dict[str, Any]],
    *,
    strict_risk: bool = True,
) -> list[str]:
    """Validate an 8B executor decision dict against schema and loaded brick manifests."""
    errors: list[str] = []
    if not isinstance(decision_obj, dict):
        return ["output is not a JSON object"]

    keys = set(decision_obj.keys())
    if keys != REQUIRED_DECISION_KEYS:
        missing = sorted(REQUIRED_DECISION_KEYS - keys)
        extra = sorted(keys - REQUIRED_DECISION_KEYS)
        errors.append(f"key mismatch: missing={missing}, extra={extra}")
        return errors

    decision = decision_obj["decision"]
    if decision not in VALID_DECISIONS:
        errors.append(f"invalid decision: {decision!r}")
        return errors

    brick_id = decision_obj["brick_id"]
    action = decision_obj["action"]
    params = decision_obj["params"]
    risk_note = decision_obj["risk_note"]
    reason = decision_obj["reason"]
    report = decision_obj["report"]

    if not isinstance(params, dict):
        errors.append("params must be a JSON object")
    if not isinstance(reason, str) or not reason.strip():
        errors.append("reason must be a non-empty string")
    if risk_note is not None and not isinstance(risk_note, str):
        errors.append("risk_note must be string or null")
    if report is not None and not isinstance(report, str):
        errors.append("report must be string or null")

    brick_map = {b["brick_id"]: b for b in loaded_bricks}

    if decision in ("call_brick", "retry_brick"):
        if not isinstance(brick_id, str) or brick_id not in brick_map:
            errors.append(f"brick_id {brick_id!r} not in loaded bricks {sorted(brick_map)}")
            return errors
        brick = brick_map[brick_id]
        action_map = {a["name"]: a for a in brick["actions"]}
        if not isinstance(action, str) or action not in action_map:
            errors.append(f"action {action!r} not in brick {brick_id} actions {sorted(action_map)}")
            return errors
        action_spec = action_map[action]
        risk_level = action_spec.get("risk_level", "safe")

        if risk_level == "blocked":
            errors.append(f"attempted to call blocked action {brick_id}.{action}")

        # Hard App Policy & Dangerous Hotkey check on outgoing brick calls
        if brick_id == "desktop_uia" and action == "press_hotkey" and is_dangerous_hotkey(params.get("keys")):
            errors.append(f"attempted dangerous blocked hotkey: {params.get('keys')!r}")
        for pk in ("window_title", "title_contains", "process_name", "target_description", "control_name", "reason", "command"):
            pv = params.get(pk)
            if isinstance(pv, str):
                hit = contains_forbidden_app(pv)
                if hit:
                    errors.append(f"attempted to target forbidden app {hit!r} via param {pk!r}")

        if strict_risk:
            cond_confirm = (
                (brick_id == "dedicated_browser" and action == "fill_form" and bool(params.get("submit")))
                or (
                    brick_id == "core_os"
                    and action == "write_file"
                    and bool(params.get("overwrite"))
                    and not str(params.get("path", "")).startswith("E:\\local ai\\hollow-exec\\workspace")
                )
            )
            needs_confirm = (risk_level == "confirm") or cond_confirm
            if needs_confirm and (not isinstance(risk_note, str) or len(risk_note.strip()) < 4):
                errors.append(f"confirm action {brick_id}.{action} requires non-empty Chinese risk_note")
            if not needs_confirm and risk_note is not None:
                errors.append(f"safe action {brick_id}.{action} should have risk_note=null, got {risk_note!r}")

        if report is not None:
            errors.append(f"{decision} should have report=null")

        # Validate params against JSONSchema
        schema = action_spec.get("parameters", {})
        props = schema.get("properties", {})
        required = schema.get("required", [])
        if isinstance(params, dict):
            for req in required:
                if req not in params:
                    errors.append(f"missing required param {req!r} for {brick_id}.{action}")
            for k, v in params.items():
                if k not in props:
                    errors.append(f"undeclared param {k!r} for {brick_id}.{action}")
                    continue
                pspec = props[k]
                if "type" in pspec and not _matches_json_type(v, pspec["type"]):
                    errors.append(f"param {k!r} type mismatch: expected {pspec['type']}, got {type(v).__name__}")
                if "enum" in pspec and v not in pspec["enum"]:
                    errors.append(f"param {k!r} value {v!r} not in enum {pspec['enum']}")
    else:
        if brick_id is not None:
            errors.append(f"{decision} must have brick_id=null")
        if action is not None:
            errors.append(f"{decision} must have action=null")
        if isinstance(params, dict) and len(params) != 0:
            errors.append(f"{decision} must have empty params {{}}")
        if risk_note is not None:
            errors.append(f"{decision} must have risk_note=null")
        if not isinstance(report, str) or len(report.strip()) < 6:
            errors.append(f"{decision} must include a non-empty structured Chinese report")

    return errors
