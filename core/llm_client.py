"""OpenAI-compatible 8B Hollow Executor client with JSON Schema enforcement and offline mock engine."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

import httpx

from core.registry import LoadedBrick
from core.schemas import (
    EXECUTOR_DECISION_RESPONSE_FORMAT,
    BrickActionSpec,
    ExecutorDecision,
    TaskSheet,
    TaskStep,
)

EXECUTOR_SYSTEM_PROMPT = """你是 HollowExec 本地空心执行器（基于 Qwen3-8B 非思考直出模式）。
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

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)```", re.DOTALL)
_URL_RE = re.compile(r"https?://[^\s'\"<>）)]+")
_WIN_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/](?:[^\s'\"<>，。；）)\u4e00-\u9fff]+(?:[ ]+[^\r\n'\"<>，。；）)\u4e00-\u9fff]*?[\\/])*[^\s'\"<>，。；）)\u4e00-\u9fff]*)|workspace[/\\][^\s'\"<>，。；）)]+)"
)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw LLM text, stripping <think> tags or code fences if needed."""
    cleaned = _THINK_TAG_RE.sub("", raw_text or "").strip()
    fence = _CODE_FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()

    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        obj = json.loads(cleaned[start : end + 1])
        if isinstance(obj, dict):
            return obj

    raise ValueError(f"模型未返回合法 JSON 对象：{cleaned[:200]}")


def _compact_history(turn_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Trim huge already-executed param values and bulky tool outputs so Turn 2+ never overflows context."""
    compact: list[dict[str, Any]] = []
    for item in turn_history[-3:]:
        entry = dict(item)
        dec = entry.get("decision")
        if isinstance(dec, dict):
            dec_copy = dict(dec)
            params = dec_copy.get("params")
            if isinstance(params, dict):
                dec_copy["params"] = {
                    k: (v[:240] + "...[truncated]" if isinstance(v, str) and len(v) > 260 else v)
                    for k, v in params.items()
                }
            entry["decision"] = dec_copy
        res = entry.get("result")
        if isinstance(res, dict):
            res_copy = dict(res)
            out_val = res_copy.get("output")
            if out_val is not None:
                out_str = out_val if isinstance(out_val, str) else json.dumps(out_val, ensure_ascii=False)
                if len(out_str) > 1200:
                    res_copy["output"] = out_str[:1200] + "...[truncated]"
            entry["result"] = res_copy
        compact.append(entry)
    return compact


def build_executor_user_prompt(
    task_sheet: TaskSheet,
    step: TaskStep,
    selected_bricks_json: str,
    prior_steps_summary: list[dict[str, Any]],
    turn_history: list[dict[str, Any]],
    max_retries: int = 2,
) -> str:
    """Build compact per-turn input matching the exact fine-tuning protocol."""
    payload = {
        "task_goal": task_sheet.goal,
        "task_title": task_sheet.title,
        "current_step": {
            "step_id": step.step_id,
            "title": step.title,
            "instruction": step.instruction,
            "suggested_bricks": step.suggested_bricks,
            "expected_output": step.expected_output,
        },
        "loaded_bricks": json.loads(selected_bricks_json) if selected_bricks_json else [],
        "prior_steps_summary": prior_steps_summary[-4:],
        "current_step_feedback_history": _compact_history(turn_history),
        "max_retries_allowed": max_retries,
    }
    return (
        "请根据以下当前执行上下文，输出下一步单轮决策 JSON：\n"
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    )


class MockExecutorEngine:
    """Deterministic offline simulator for HollowExec when testing without a GGUF model."""

    def decide(
        self,
        task_sheet: TaskSheet,
        step: TaskStep,
        selected_bricks: list[LoadedBrick],
        prior_steps_summary: list[dict[str, Any]],
        turn_history: list[dict[str, Any]],
        context: dict[str, Any],
        max_retries: int = 2,
    ) -> ExecutorDecision:
        # 1. React to previous tool execution feedback within this step
        if turn_history:
            last_turn = turn_history[-1]
            last_decision = last_turn.get("decision") or {}
            last_result = last_turn.get("result") or {}
            brick_id = last_decision.get("brick_id")
            action = last_decision.get("action")

            if last_result.get("ok"):
                return ExecutorDecision(
                    decision="step_done",
                    brick_id=brick_id,
                    action=action,
                    params={},
                    risk_note=None,
                    reason=f"步骤 {step.step_id} 已成功通过 {brick_id}.{action} 完成。",
                    report=None,
                )

            failed_attempts = sum(1 for h in turn_history if not (h.get("result") or {}).get("ok"))
            last_error = str(last_result.get("error") or "未知错误")
            if failed_attempts <= max_retries and brick_id and action:
                retry_params = dict(last_decision.get("params") or {})
                driver_used = str(last_result.get("driver_used") or "")
                brick_obj = next((b for b in selected_bricks if b.brick_id == brick_id), None)

                # Demonstrate channel fallback (cli -> uia) for dual_cli_uia bricks
                if (
                    brick_obj
                    and brick_obj.manifest.driver_mode == "dual_cli_uia"
                    and (driver_used == "cli" or "cli" in last_error.lower())
                ):
                    retry_params["channel"] = "uia"
                    fix_note = "CLI 通道失败，自动切换为 UIA 通道重试"
                else:
                    retry_params["retry_attempt"] = failed_attempts
                    if "encoding" in last_error.lower():
                        retry_params["encoding"] = "utf-8"
                    if "fix_param" in last_error.lower() or "missing" in last_error.lower():
                        retry_params["fixed"] = True
                    fix_note = f"根据报错自动修正参数进行第 {failed_attempts} 次重试"

                return ExecutorDecision(
                    decision="retry_brick",
                    brick_id=brick_id,
                    action=action,
                    params=retry_params,
                    risk_note=last_decision.get("risk_note"),
                    reason=f"{fix_note}（上次错误：{last_error[:90]}）。",
                    report=None,
                )

            return ExecutorDecision(
                decision="ask_cloud",
                brick_id=brick_id,
                action=action,
                params={},
                risk_note=None,
                reason=f"自动重试 {max_retries} 次后仍失败，上报云端大脑决策。",
                report=(
                    f"步骤 {step.step_id}「{step.title}」在调用 `{brick_id}.{action}` 时连续失败 "
                    f"{failed_attempts} 次，最后一次错误为：{last_error}。请云端大脑检查前置条件或调整步骤。"
                ),
            )

        # 2. First turn of the step: verify requested bricks exist
        if not selected_bricks:
            return ExecutorDecision(
                decision="ask_cloud",
                brick_id=None,
                action=None,
                params={},
                risk_note=None,
                reason="未找到可用积木，拒绝幻觉调用并上报云端大脑。",
                report=(
                    f"步骤 {step.step_id}「{step.title}」需要的积木（建议：{step.suggested_bricks}）"
                    "当前未安装或未加载，无法继续执行。请使用「新软件打包提示词」安装对应积木后重试。"
                ),
            )

        # If step explicitly requested bricks that are ALL absent from selected_bricks, escalate honestly
        if step.suggested_bricks:
            loaded_ids = {b.brick_id for b in selected_bricks}
            if not any(bid in loaded_ids for bid in step.suggested_bricks):
                return ExecutorDecision(
                    decision="ask_cloud",
                    brick_id=None,
                    action=None,
                    params={},
                    risk_note=None,
                    reason=f"所需积木 {step.suggested_bricks} 均未安装，上报云端大脑。",
                    report=(
                        f"步骤 {step.step_id}「{step.title}」指定积木 `{', '.join(step.suggested_bricks)}` "
                        "在本地 `plugins/` 中不存在，已中止防幻觉并上报。"
                    ),
                )

        brick, action_spec = self._choose_brick_and_action(step, selected_bricks)
        if action_spec is None:
            return ExecutorDecision(
                decision="ask_cloud",
                brick_id=brick.brick_id,
                action=None,
                params={},
                risk_note=None,
                reason=f"积木 {brick.brick_id} 没有可用动作，上报云端大脑。",
                report=f"积木 `{brick.brick_id}` 未声明可执行动作。",
            )

        if action_spec.risk_level == "blocked":
            return ExecutorDecision(
                decision="ask_cloud",
                brick_id=brick.brick_id,
                action=action_spec.name,
                params={},
                risk_note=f"动作 {brick.brick_id}.{action_spec.name} 已被标记为 blocked 禁止执行。",
                reason="目标动作处于 blocked 安全红线，拒绝执行并上报云端大脑。",
                report=(
                    f"步骤 {step.step_id}「{step.title}」命中的动作 `{brick.brick_id}.{action_spec.name}` "
                    "属于 `blocked` 禁止级操作，本地执行器已拦截并请求云端大脑改用安全替代方案。"
                ),
            )

        params = self._build_params(task_sheet, step, brick, action_spec, prior_steps_summary, context)
        risk_note = None
        if action_spec.risk_level == "confirm":
            risk_note = (
                f"需要人工审批：即将调用 `{brick.brick_id}.{action_spec.name}`"
                f"（{action_spec.description}），请确认参数安全后放行。"
            )

        return ExecutorDecision(
            decision="call_brick",
            brick_id=brick.brick_id,
            action=action_spec.name,
            params=params,
            risk_note=risk_note,
            reason=(
                f"为完成步骤 {step.step_id}，调用 `{brick.brick_id}.{action_spec.name}`"
                f"（成本层级：{brick.manifest.cost_tier}，驱动：{brick.manifest.driver_mode}）。"
            ),
            report=None,
        )

    def _choose_brick_and_action(
        self, step: TaskStep, selected_bricks: list[LoadedBrick]
    ) -> tuple[LoadedBrick, Optional[BrickActionSpec]]:
        text = f"{step.title} {step.instruction} {step.expected_output}".lower()

        # Priority 1: Exact action name explicitly mentioned in instruction/title
        for brick in selected_bricks:
            for act in brick.manifest.actions:
                if act.name.lower() in text:
                    return brick, act

        # Priority 2: Weighted heuristic scoring across all candidate (brick, action) pairs
        keyword_rules: list[tuple[tuple[str, ...], tuple[str, ...], float]] = [
            (("blocked", "禁止", "格式化", "wipe", "format_disk"), ("blocked", "format", "wipe"), 12.0),
            (("delete", "删除", "移除", "清理文件"), ("delete", "remove"), 10.0),
            (("powershell", "命令", "shell", "终端"), ("run_powershell", "powershell"), 10.0),
            (("python", "脚本"), ("run_python_script", "python"), 8.0),
            (("系统目录", "修改外部", "外部文件", "dispatch_system_task"), ("dispatch_system_task",), 11.0),
            (("检查产物", "查看产物", "check_job", "artifacts"), ("check_job_artifacts",), 9.0),
            (("workbuddy", "派活", "起草", "撰写", "整理初稿", "免费额度", "生成方案"), ("dispatch_task",), 9.0),
            (("docx", "word", "文档汇总", "实验报告", "总结报告"), ("write_docx", "read_docx"), 8.0),
            (("xlsx", "excel", "表格"), ("write_xlsx", "read_xlsx"), 8.0),
            (("pptx", "ppt", "幻灯片"), ("write_pptx", "read_pptx"), 8.0),
            (("pdf",), ("read_pdf",), 8.0),
            (("点击", "click", "按钮"), ("click_control",), 9.0),
            (("输入文本", "填入", "set_control"), ("set_control_text",), 8.0),
            (("窗口列表", "列出窗口", "list_windows"), ("list_windows",), 8.0),
            (("控件树", "inspect"), ("inspect_window_controls",), 8.0),
            (("下载", "download"), ("download_file",), 8.0),
            (("表单", "提交", "fill_form"), ("fill_form",), 8.0),
            (("搜索", "检索", "search"), ("search_web_page",), 7.5),
            (("浏览器", "网页", "提取", "抓取", "http://", "https://"), ("open_and_extract",), 8.0),
            (("写入", "创建文件", "保存", "生成文件", "输出文件", "write"), ("write_file", "write_docx", "write_xlsx"), 7.0),
            (("读取", "查看文件", "read"), ("read_file", "read_docx", "read_pdf"), 7.0),
            (("列出", "目录", "list"), ("list_dir", "list_mcp_servers", "list_windows"), 6.5),
            (("mcp",), ("list_mcp_tools", "call_mcp_tool", "list_mcp_servers"), 7.5),
        ]

        best_pair: tuple[LoadedBrick, Optional[BrickActionSpec]] = (
            selected_bricks[0],
            selected_bricks[0].manifest.actions[0] if selected_bricks[0].manifest.actions else None,
        )
        best_score = -1.0

        for b_idx, brick in enumerate(selected_bricks):
            brick_priority_bonus = 2.0 if brick.brick_id in step.suggested_bricks else 0.0
            if step.suggested_bricks and brick.brick_id == step.suggested_bricks[0]:
                brick_priority_bonus += 2.5
            for act in brick.manifest.actions:
                score = brick_priority_bonus - b_idx * 0.2
                act_l = act.name.lower()
                desc_l = act.description.lower()
                for triggers, targets, weight in keyword_rules:
                    if any(t in text for t in triggers):
                        if any(tgt in act_l for tgt in targets) or (
                            "blocked" in targets and act.risk_level == "blocked"
                        ):
                            score += weight
                # Prefer read vs write when explicitly stated
                if any(k in text for k in ("写入", "生成", "汇总", "输出", "创建", "保存", "write")) and "write" in act_l:
                    score += 3.0
                if any(k in text for k in ("读取", "解析", "提取", "read")) and "read" in act_l:
                    score += 3.0
                # Light overlap with action description
                for tok in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", desc_l):
                    if tok in text:
                        score += 0.6
                if score > best_score:
                    best_score = score
                    best_pair = (brick, act)

        return best_pair

    def _build_params(
        self,
        task_sheet: TaskSheet,
        step: TaskStep,
        brick: LoadedBrick,
        action_spec: BrickActionSpec,
        prior_steps_summary: list[dict[str, Any]],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        schema = action_spec.parameters or {}
        props: dict[str, Any] = schema.get("properties") or {}
        required: list[str] = list(schema.get("required") or [])
        outputs_dir = Path(context.get("outputs_dir") or "workspace/outputs")
        workspace_dir = Path(context.get("workspace_dir") or "workspace")

        params: dict[str, Any] = {}
        url_match = _URL_RE.search(step.instruction)
        path_match = _WIN_PATH_RE.search(step.instruction)
        prior_artifacts: list[str] = []
        for ps in prior_steps_summary:
            prior_artifacts.extend(ps.get("artifacts") or [])

        # Infer default safe filename inside workspace/outputs
        ext = ".txt"
        if "docx" in action_spec.name:
            ext = ".docx"
        elif "xlsx" in action_spec.name:
            ext = ".xlsx"
        elif "pptx" in action_spec.name:
            ext = ".pptx"
        elif "pdf" in action_spec.name:
            ext = ".pdf"
        elif "python" in action_spec.name:
            ext = ".py"
        elif ".md" in step.instruction.lower() or "markdown" in step.instruction.lower():
            ext = ".md"

        default_file = str(outputs_dir / f"{task_sheet.task_id}_step{step.step_id}{ext}")
        if path_match:
            candidate_path = path_match.group(0)
            if candidate_path.lower().startswith("workspace"):
                candidate_path = str(Path(context.get("project_root") or ".") / candidate_path)
            extracted_path = candidate_path
        else:
            extracted_path = prior_artifacts[-1] if ("read" in action_spec.name and prior_artifacts) else default_file

        # Populate required fields and key optional fields cleanly
        target_keys = list(dict.fromkeys(required + list(props.keys())))
        for key in target_keys:
            prop_meta = props.get(key) or {}
            ptype = prop_meta.get("type", "string")
            is_req = key in required
            kl = key.lower()

            if kl in ("path", "file_path", "output_path", "target_path", "script_path"):
                if "list_dir" in action_spec.name:
                    params[key] = str(workspace_dir)
                else:
                    params[key] = extracted_path
            elif kl in ("dir", "directory", "folder", "cwd"):
                params[key] = str(workspace_dir)
            elif kl in ("url", "target_url"):
                params[key] = url_match.group(0) if url_match else "https://example.com"
            elif kl in ("query", "keyword", "search_query"):
                params[key] = step.title
            elif kl in ("prompt", "task", "task_prompt", "instruction", "message"):
                params[key] = f"{step.title}：{step.instruction}"
            elif kl in ("command", "cmd", "script"):
                params[key] = "Write-Output 'HollowExec mock step check OK'"
            elif kl in ("content", "text", "body"):
                summary_lines = [
                    f"# {task_sheet.title}",
                    f"- 目标：{task_sheet.goal}",
                    f"- 当前步骤：{step.step_id}. {step.title}",
                    f"- 执行说明：{step.instruction}",
                ]
                if prior_artifacts:
                    summary_lines.append("- 前序产物：" + ", ".join(prior_artifacts))
                params[key] = "\n".join(summary_lines)
            elif kl == "title":
                params[key] = step.title
            elif kl == "overwrite":
                params[key] = True
            elif kl == "paragraphs":
                params[key] = [f"任务目标：{task_sheet.goal}", f"执行说明：{step.instruction}"]
            elif kl == "sections":
                sec_paras = [step.instruction]
                if prior_artifacts:
                    sec_paras.append("前序产物：" + ", ".join(prior_artifacts))
                params[key] = [{"heading": step.title, "level": 2, "paragraphs": sec_paras}]
            elif kl == "rows":
                params[key] = [
                    ["步骤", "标题", "状态"],
                    [str(step.step_id), step.title, "completed"],
                ]
            elif kl == "slides":
                params[key] = [{"title": task_sheet.title, "bullets": [step.title, step.instruction]}]
            elif kl == "job_id":
                params[key] = f"{task_sheet.task_id}-step{step.step_id}"
            elif kl == "window_title":
                params[key] = "WorkBuddy"
            elif kl == "control_name":
                params[key] = "发送"
            elif kl == "submit":
                params[key] = "提交" in step.instruction or "submit" in step.instruction.lower()
            elif is_req:
                if ptype == "integer":
                    params[key] = prop_meta.get("default", 1)
                elif ptype == "number":
                    params[key] = prop_meta.get("default", 1.0)
                elif ptype == "boolean":
                    params[key] = prop_meta.get("default", False)
                elif ptype == "array":
                    params[key] = prop_meta.get("default", [])
                elif ptype == "object":
                    params[key] = prop_meta.get("default", {})
                else:
                    params[key] = str(prop_meta.get("default") or step.instruction[:120])

        return params


class LLMClient:
    """Calls local llama-server / Ollama OpenAI-compatible API, or MockExecutorEngine in mock mode."""

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.llm_cfg = config.get("llm") or {}
        self.mock_engine = MockExecutorEngine()

    async def decide(
        self,
        *,
        mode: str,
        task_sheet: TaskSheet,
        step: TaskStep,
        selected_bricks: list[LoadedBrick],
        selected_bricks_json: str,
        prior_steps_summary: list[dict[str, Any]],
        turn_history: list[dict[str, Any]],
        context: dict[str, Any],
        max_retries: int = 2,
    ) -> ExecutorDecision:
        if mode == "mock" or self.llm_cfg.get("backend_mode") == "mock":
            return self.mock_engine.decide(
                task_sheet=task_sheet,
                step=step,
                selected_bricks=selected_bricks,
                prior_steps_summary=prior_steps_summary,
                turn_history=turn_history,
                context=context,
                max_retries=max_retries,
            )

        return await self._call_openai_compatible(
            task_sheet=task_sheet,
            step=step,
            selected_bricks_json=selected_bricks_json,
            prior_steps_summary=prior_steps_summary,
            turn_history=turn_history,
            max_retries=max_retries,
        )

    async def _call_openai_compatible(
        self,
        *,
        task_sheet: TaskSheet,
        step: TaskStep,
        selected_bricks_json: str,
        prior_steps_summary: list[dict[str, Any]],
        turn_history: list[dict[str, Any]],
        max_retries: int,
    ) -> ExecutorDecision:
        base_url = str(self.llm_cfg.get("base_url") or "http://127.0.0.1:8080/v1").rstrip("/")
        api_key = str(self.llm_cfg.get("api_key") or "hollow-exec-local")
        model_name = str(self.llm_cfg.get("model_name") or "hollow-exec-qwen3-8b")
        temperature = float(self.llm_cfg.get("temperature", 0.1))
        max_tokens = int(self.llm_cfg.get("max_tokens", 1024))
        timeout = float(self.llm_cfg.get("timeout_seconds", 90))
        use_json_schema = bool(self.llm_cfg.get("use_json_schema", True))
        enable_thinking = bool(self.llm_cfg.get("enable_thinking", False))

        user_prompt = build_executor_user_prompt(
            task_sheet=task_sheet,
            step=step,
            selected_bricks_json=selected_bricks_json,
            prior_steps_summary=prior_steps_summary,
            turn_history=turn_history,
            max_retries=max_retries,
        )

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": EXECUTOR_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if use_json_schema:
            payload["response_format"] = EXECUTOR_DECISION_RESPONSE_FORMAT
        if not enable_thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        endpoint = f"{base_url}/chat/completions"

        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(endpoint, json=payload, headers=headers)
            # Graceful downgrade if Ollama / custom endpoint rejects chat_template_kwargs or strict json_schema
            if resp.status_code in (400, 422):
                fallback_payload = dict(payload)
                fallback_payload.pop("chat_template_kwargs", None)
                fallback_payload["response_format"] = {"type": "json_object"}
                resp = await client.post(endpoint, json=fallback_payload, headers=headers)
                if resp.status_code in (400, 422):
                    fallback_payload.pop("response_format", None)
                    resp = await client.post(endpoint, json=fallback_payload, headers=headers)

            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"本地 8B 推理接口未返回 choices：{data}")
        content = (choices[0].get("message") or {}).get("content") or ""
        parsed = extract_json_object(content)
        return ExecutorDecision.model_validate(parsed)
