"""Stateful HollowExec run orchestrator with tiered risk gates, retries, JSONL trace logs, and reports."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from core.app_policy import check_action_policy, check_text_for_forbidden_app
from core.config import build_brick_context, mirror_file_to_dated_dir
from core.llm_client import LLMClient
from core.registry import BrickRegistry, LoadedBrick
from core.schemas import (
    BrickResult,
    ExecutionMode,
    ExecutorDecision,
    PendingApproval,
    RunEvent,
    RunState,
    StepExecutionState,
    TaskSheet,
    parse_task_sheet,
    utc_now_iso,
)


@dataclass
class _RunRuntimeControl:
    task: Optional[asyncio.Task[Any]] = None
    cancel_requested: bool = False
    approval_event: asyncio.Event = field(default_factory=asyncio.Event)
    approval_granted: Optional[bool] = None
    approval_comment: Optional[str] = None


class RunOrchestrator:
    """Executes TaskSheets step-by-step using 8B decisions + pluggable bricks."""

    def __init__(
        self,
        *,
        config: dict[str, Any],
        registry: BrickRegistry,
        llm_client: Optional[LLMClient] = None,
        vision_runtime_manager: Optional[Any] = None,
        simulate_unavailable_bricks_in_mock: bool = True,
        simulate_external_bricks_in_mock: bool = True,
    ):
        self.config = config
        self.registry = registry
        self.llm_client = llm_client or LLMClient(config)
        self.vision_runtime_manager = vision_runtime_manager
        self.simulate_unavailable_bricks_in_mock = simulate_unavailable_bricks_in_mock
        self.simulate_external_bricks_in_mock = simulate_external_bricks_in_mock
        self.logs_dir = Path(config["resolved_paths"]["logs_dir"])
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._runs: dict[str, RunState] = {}
        self._controls: dict[str, _RunRuntimeControl] = {}
        self._event_listeners: list[Callable[[RunState, RunEvent], Any]] = []
        self._vision_frame_listeners: list[Callable[[dict[str, Any]], Any]] = []
        max_frames = int((config.get("relay") or {}).get("max_cached_screenshots", 10))
        self._vision_frames: deque[dict[str, Any]] = deque(maxlen=max(1, max_frames))
        self._vision_frames_by_id: dict[str, dict[str, Any]] = {}
        self._load_persisted_runs()

    def add_event_listener(self, cb: Callable[[RunState, RunEvent], Any]) -> None:
        if cb not in self._event_listeners:
            self._event_listeners.append(cb)

    def add_vision_frame_listener(self, cb: Callable[[dict[str, Any]], Any]) -> None:
        if cb not in self._vision_frame_listeners:
            self._vision_frame_listeners.append(cb)

    def record_vision_frame(self, frame_info: dict[str, Any]) -> None:
        """Store an annotated vision JPEG in the in-memory ring buffer and notify listeners."""
        img_id = str(frame_info.get("image_id") or "")
        if not img_id:
            return
        if len(self._vision_frames) >= self._vision_frames.maxlen:
            dropped = self._vision_frames[0]
            self._vision_frames_by_id.pop(str(dropped.get("image_id") or ""), None)
        self._vision_frames.append(frame_info)
        self._vision_frames_by_id[img_id] = frame_info
        for cb in list(self._vision_frame_listeners):
            try:
                cb(frame_info)
            except Exception:  # noqa: BLE001
                pass

    def get_recent_vision_frames(self, *, include_base64: bool = False) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for f in reversed(self._vision_frames):
            if include_base64:
                items.append(dict(f))
            else:
                items.append({k: v for k, v in f.items() if k != "jpeg_base64"})
        return items

    def get_vision_frame(self, image_id: str) -> Optional[dict[str, Any]]:
        return self._vision_frames_by_id.get(image_id)

    def get_active_run(self) -> Optional[RunState]:
        ordered = sorted(self._runs.values(), key=lambda r: r.updated_at, reverse=True)
        for r in ordered:
            if r.status in ("running", "waiting_approval"):
                return r
        return ordered[0] if ordered else None

    def _load_persisted_runs(self) -> None:
        """Restore historical run state snapshots from workspace/logs/ on startup."""
        for snapshot in sorted(self.logs_dir.glob("run_*.state.json")):
            try:
                data = json.loads(snapshot.read_text(encoding="utf-8"))
                state = RunState.model_validate(data)
                if state.status in ("running", "waiting_approval"):
                    state.status = "cancelled"
                    state.pending_approval = None
                    state.updated_at = utc_now_iso()
                self._runs[state.run_id] = state
            except Exception:  # noqa: BLE001
                continue

    def _log_path(self, run_id: str) -> Path:
        return self.logs_dir / f"run_{run_id}.jsonl"

    def _snapshot_path(self, run_id: str) -> Path:
        return self.logs_dir / f"run_{run_id}.state.json"

    def _append_event(
        self,
        run: RunState,
        *,
        event_type: str,
        message: str,
        level: str = "info",
        step_id: Optional[int] = None,
        data: Optional[dict[str, Any]] = None,
    ) -> RunEvent:
        evt = RunEvent(
            level=level,  # type: ignore[arg-type]
            event_type=event_type,
            step_id=step_id,
            message=message,
            data=data or {},
        )
        run.events.append(evt)
        run.updated_at = utc_now_iso()
        try:
            with self._log_path(run.run_id).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(evt.model_dump(), ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass
        for cb in list(self._event_listeners):
            try:
                cb(run, evt)
            except Exception:  # noqa: BLE001
                pass
        return evt

    def _persist_snapshot(self, run: RunState) -> None:
        try:
            self._snapshot_path(run.run_id).write_text(
                json.dumps(run.model_dump(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001
            pass

    def list_runs(self) -> list[dict[str, Any]]:
        """Return runs sorted newest-first with concise summary fields."""
        ordered = sorted(self._runs.values(), key=lambda r: r.created_at, reverse=True)
        summaries = []
        for r in ordered:
            completed = sum(1 for s in r.steps if s.status == "completed")
            summaries.append(
                {
                    "run_id": r.run_id,
                    "status": r.status,
                    "mode": r.mode,
                    "task_id": r.task_sheet.task_id,
                    "title": r.task_sheet.title,
                    "goal": r.task_sheet.goal,
                    "created_at": r.created_at,
                    "updated_at": r.updated_at,
                    "steps_total": len(r.steps),
                    "steps_completed": completed,
                    "artifacts_count": len(r.artifacts),
                    "escalated": r.escalated,
                }
            )
        return summaries

    def get_run(self, run_id: str) -> Optional[RunState]:
        return self._runs.get(run_id)

    async def start_run(self, raw_input: str, mode: Optional[ExecutionMode] = None) -> RunState:
        """Parse TaskSheet, initialize RunState, and spawn background execution task."""
        task_sheet = parse_task_sheet(raw_input)
        resolved_mode: ExecutionMode = mode or (
            "mock" if self.config.get("llm", {}).get("backend_mode") == "mock" else "live"
        )
        run_id = uuid.uuid4().hex[:12]

        steps_state = [
            StepExecutionState(
                step_id=s.step_id,
                title=s.title,
                instruction=s.instruction,
                expected_output=s.expected_output,
                status="pending",
            )
            for s in task_sheet.steps
        ]
        run = RunState(
            run_id=run_id,
            status="running",
            mode=resolved_mode,
            task_sheet=task_sheet,
            steps=steps_state,
            log_file=str(self._log_path(run_id)),
        )
        ctrl = _RunRuntimeControl()
        self._runs[run_id] = run
        self._controls[run_id] = ctrl

        self._append_event(
            run,
            event_type="run_started",
            message=f"任务单「{task_sheet.title}」已启动（模式：{resolved_mode}，共 {len(task_sheet.steps)} 步）。",
            data={"task_id": task_sheet.task_id, "mode": resolved_mode},
        )
        self._persist_snapshot(run)

        ctrl.task = asyncio.create_task(self._execute_run(run_id), name=f"hollow-run-{run_id}")
        return run

    async def wait_for_run(self, run_id: str, timeout: Optional[float] = None) -> RunState:
        """Helper mainly for tests to await completion of a background run."""
        ctrl = self._controls.get(run_id)
        if ctrl and ctrl.task:
            await asyncio.wait_for(ctrl.task, timeout=timeout)
        run = self._runs[run_id]
        return run

    def approve(self, run_id: str, approved: bool, comment: Optional[str] = None) -> RunState:
        """Resolve a pending confirmation gate on a paused run."""
        run = self._runs.get(run_id)
        if not run:
            raise KeyError(f"运行记录 '{run_id}' 不存在。")
        if run.status != "waiting_approval" or run.pending_approval is None:
            raise ValueError(f"运行 '{run_id}' 当前不在等待审批状态（status={run.status}）。")
        ctrl = self._controls.get(run_id)
        if not ctrl:
            raise ValueError(f"运行 '{run_id}' 缺少活跃控制句柄。")

        ctrl.approval_granted = approved
        ctrl.approval_comment = comment
        ctrl.approval_event.set()
        return run

    def cancel(self, run_id: str) -> RunState:
        """Request cancellation of an active or waiting run."""
        run = self._runs.get(run_id)
        if not run:
            raise KeyError(f"运行记录 '{run_id}' 不存在。")
        ctrl = self._controls.get(run_id)
        if ctrl:
            ctrl.cancel_requested = True
            if not ctrl.approval_event.is_set():
                ctrl.approval_granted = False
                ctrl.approval_comment = "用户主动取消任务"
                ctrl.approval_event.set()
        if run.status in ("running", "waiting_approval"):
            run.status = "cancelled"
            run.pending_approval = None
            for st in run.steps:
                if st.status in ("pending", "running", "waiting_approval"):
                    st.status = "cancelled"
            self._append_event(run, event_type="run_cancelled", level="warn", message="用户已中止当前运行。")
            run.final_report_markdown = self.generate_execution_report(run)
            self._persist_snapshot(run)
        return run

    async def _execute_run(self, run_id: str) -> None:
        run = self._runs[run_id]
        ctrl = self._controls[run_id]
        exec_cfg = self.config.get("executor") or {}
        max_retries = int(exec_cfg.get("max_retries_per_step", 2))
        max_turns = int(exec_cfg.get("max_turns_per_step", 5))
        max_bricks = int(exec_cfg.get("max_bricks_per_step", 2))
        enforce_risk_gates = bool(exec_cfg.get("enforce_risk_gates", True))
        enforce_app_policy = bool((self.config.get("app_policy") or {}).get("enforce", True))
        context = build_brick_context(
            self.config,
            run_id=run_id,
            vision_runtime_manager=self.vision_runtime_manager,
            on_vision_frame=self.record_vision_frame,
        )

        prior_steps_summary: list[dict[str, Any]] = []
        escalation_notes: list[str] = []
        last_vision_image_id: Optional[str] = None
        last_popup_error_text: Optional[str] = None

        try:
            for step, step_state in zip(run.task_sheet.steps, run.steps):
                if ctrl.cancel_requested:
                    step_state.status = "cancelled"
                    break

                step_start = time.perf_counter()
                step_state.status = "running"

                # Hard App Policy pre-check on step instruction (with negation guard)
                if enforce_app_policy:
                    step_pol = check_text_for_forbidden_app(
                        f"{step.title} {step.instruction}",
                        config=self.config,
                        ignore_negated=True,
                    )
                    if not step_pol.allowed:
                        step_state.status = "escalated"
                        step_state.error = step_pol.reason
                        step_state.duration_ms = int((time.perf_counter() - step_start) * 1000)
                        run.escalated = True
                        escalation_notes.append(step_pol.reason)
                        self._append_event(
                            run,
                            event_type="risk_blocked",
                            level="error",
                            step_id=step.step_id,
                            message=step_pol.reason,
                            data={
                                "policy_blocked": True,
                                "policy_status": "blocked",
                                "matched_app": step_pol.matched_app,
                                "category": step_pol.category,
                                "stage": "step_precheck",
                            },
                        )
                        self._persist_snapshot(run)
                        break

                selected_bricks = self.registry.select_bricks_for_step(step, max_bricks=max_bricks)
                step_state.loaded_bricks = [b.brick_id for b in selected_bricks]
                selected_json = self.registry.format_bricks_for_executor_prompt(selected_bricks)

                self._append_event(
                    run,
                    event_type="step_started",
                    step_id=step.step_id,
                    message=f"开始步骤 {step.step_id}：{step.title}（按需加载积木：{step_state.loaded_bricks}）",
                    data={"loaded_bricks": step_state.loaded_bricks},
                )
                self._persist_snapshot(run)

                turn_history: list[dict[str, Any]] = []
                step_finished = False
                should_stop_run = False

                for turn_idx in range(1, max_turns + 1):
                    if ctrl.cancel_requested:
                        step_state.status = "cancelled"
                        should_stop_run = True
                        break

                    llm_t0 = time.perf_counter()
                    try:
                        decision = await self.llm_client.decide(
                            mode=run.mode,
                            task_sheet=run.task_sheet,
                            step=step,
                            selected_bricks=selected_bricks,
                            selected_bricks_json=selected_json,
                            prior_steps_summary=prior_steps_summary,
                            turn_history=turn_history,
                            context=context,
                            max_retries=max_retries,
                        )
                    except Exception as exc:  # noqa: BLE001
                        step_state.status = "failed"
                        step_state.error = f"8B 决策调用失败：{exc}"
                        self._append_event(
                            run,
                            event_type="llm_error",
                            level="error",
                            step_id=step.step_id,
                            message=step_state.error,
                        )
                        run.status = "failed"
                        run.escalated = True
                        escalation_notes.append(step_state.error)
                        should_stop_run = True
                        break
                    llm_latency_ms = int((time.perf_counter() - llm_t0) * 1000)

                    # Guard against un-tuned Base 8B prematurely emitting step_done/task_done
                    # with brick_id & action populated before actually executing the brick.
                    if (
                        decision.decision in ("step_done", "task_done")
                        and not turn_history
                        and decision.brick_id
                        and decision.action
                    ):
                        decision = decision.model_copy(update={"decision": "call_brick"})
                        self._append_event(
                            run,
                            event_type="decision_coerced",
                            level="warn",
                            step_id=step.step_id,
                            message=(
                                f"检测到未执行积木即返回完成，已自动修正为 call_brick 执行 "
                                f"`{decision.brick_id}.{decision.action}`。"
                            ),
                        )

                    step_state.decision = decision.model_dump()
                    self._append_event(
                        run,
                        event_type="executor_decision",
                        step_id=step.step_id,
                        message=f"8B 决策 [turn {turn_idx}]：{decision.decision} — {decision.reason}",
                        data={
                            **decision.model_dump(),
                            "turn": turn_idx,
                            "latency_ms": llm_latency_ms,
                        },
                    )

                    if decision.decision in ("step_done", "task_done"):
                        step_state.status = "completed"
                        step_finished = True
                        if decision.decision == "task_done":
                            for rem in run.steps:
                                if rem.status == "pending":
                                    rem.status = "skipped"
                            should_stop_run = True
                        break

                    if decision.decision == "ask_cloud":
                        step_state.status = "escalated"
                        step_state.error = decision.report or decision.reason
                        run.escalated = True
                        escalation_notes.append(step_state.error)
                        self._append_event(
                            run,
                            event_type="escalated_to_cloud",
                            level="warn",
                            step_id=step.step_id,
                            message=f"步骤 {step.step_id} 请求云端大脑介入：{step_state.error}",
                            data={"report": decision.report},
                        )
                        should_stop_run = True
                        break

                    if decision.decision in ("call_brick", "retry_brick"):
                        brick_id = decision.brick_id or ""
                        action_name = decision.action or ""
                        brick = self.registry.get_brick(brick_id)
                        action_spec = self.registry.get_action_spec(brick_id, action_name)

                        if not brick or not action_spec:
                            err_msg = f"8B 请求了不存在的积木或动作：{brick_id}.{action_name}"
                            fake_res = BrickResult(ok=False, error=err_msg, driver_used="none")
                            step_state.attempts += 1
                            step_state.error = err_msg
                            step_state.result = fake_res.model_dump()
                            turn_history.append({"decision": decision.model_dump(), "result": fake_res.model_dump()})
                            step_state.history.append(turn_history[-1])
                            self._append_event(
                                run,
                                event_type="brick_invalid",
                                level="error",
                                step_id=step.step_id,
                                message=err_msg,
                            )
                            if step_state.attempts > max_retries:
                                step_state.status = "escalated"
                                run.escalated = True
                                escalation_notes.append(err_msg)
                                should_stop_run = True
                                break
                            continue

                        step_state.brick_id = brick_id
                        step_state.action = action_name
                        step_state.cost_tier = brick.manifest.cost_tier

                        # Hard App Policy & Dangerous Hotkey Guardrail BEFORE approval or execution
                        if enforce_app_policy:
                            act_pol = check_action_policy(
                                brick_id,
                                action_name,
                                decision.params,
                                step_text=f"{step.title} {step.instruction}",
                                config=self.config,
                            )
                            if not act_pol.allowed:
                                step_state.status = "escalated"
                                step_state.error = act_pol.reason
                                run.escalated = True
                                escalation_notes.append(act_pol.reason)
                                self._append_event(
                                    run,
                                    event_type="risk_blocked",
                                    level="error",
                                    step_id=step.step_id,
                                    message=act_pol.reason,
                                    data={
                                        "brick_id": brick_id,
                                        "action": action_name,
                                        "policy_blocked": True,
                                        "policy_status": "blocked",
                                        "matched_app": act_pol.matched_app,
                                        "category": act_pol.category,
                                    },
                                )
                                should_stop_run = True
                                break

                        # Enforce engine-level tiered risk gates (safe / confirm / blocked)
                        risk_level = action_spec.risk_level
                        if enforce_risk_gates and risk_level == "blocked":
                            block_msg = (
                                f"安全红线拦截：`{brick_id}.{action_name}` 的风险等级为 blocked，系统拒绝执行。"
                            )
                            step_state.status = "escalated"
                            step_state.error = block_msg
                            run.escalated = True
                            escalation_notes.append(block_msg)
                            self._append_event(
                                run,
                                event_type="risk_blocked",
                                level="error",
                                step_id=step.step_id,
                                message=block_msg,
                                data={"brick_id": brick_id, "action": action_name},
                            )
                            should_stop_run = True
                            break

                        if enforce_risk_gates and risk_level == "confirm":
                            note = decision.risk_note or (
                                f"即将执行确认级动作 `{brick_id}.{action_name}`（{action_spec.description}），请人工核对参数。"
                            )
                            approved, comment = await self._request_approval(
                                run=run,
                                ctrl=ctrl,
                                step_state=step_state,
                                pending=PendingApproval(
                                    step_id=step.step_id,
                                    brick_id=brick_id,
                                    action=action_name,
                                    params=decision.params,
                                    risk_note=note,
                                    risk_level="confirm",
                                    reason=decision.reason,
                                ),
                                extra_event_data={
                                    "annotated_image_id": last_vision_image_id,
                                    "error_text": last_popup_error_text,
                                },
                            )
                            if ctrl.cancel_requested or not approved:
                                reject_msg = (
                                    f"用户拒绝了高风险操作 `{brick_id}.{action_name}`"
                                    + (f"（备注：{comment}）" if comment else "")
                                )
                                step_state.status = "escalated" if not ctrl.cancel_requested else "cancelled"
                                step_state.error = reject_msg
                                run.escalated = True
                                escalation_notes.append(reject_msg)
                                run.status = "cancelled"
                                self._append_event(
                                    run,
                                    event_type="approval_rejected",
                                    level="warn",
                                    step_id=step.step_id,
                                    message=reject_msg,
                                )
                                should_stop_run = True
                                break

                        if step_state.attempts >= max_retries + 1:
                            exhaust_msg = (
                                f"步骤 {step.step_id} 已达最大重试上限（{max_retries} 次），"
                                f"引擎强制中止重复调用 `{brick_id}.{action_name}` 并上报云端大脑。"
                            )
                            step_state.status = "escalated"
                            step_state.error = exhaust_msg
                            run.escalated = True
                            escalation_notes.append(exhaust_msg)
                            self._append_event(
                                run,
                                event_type="retries_exhausted",
                                level="warn",
                                step_id=step.step_id,
                                message=exhaust_msg,
                            )
                            should_stop_run = True
                            break

                        # Execute brick (real execution, or mock simulation for unavailable external apps in mock mode)
                        step_state.attempts += 1
                        brick_t0 = time.perf_counter()
                        result = await self._invoke_brick(
                            run=run,
                            brick=brick,
                            action_name=action_name,
                            params=decision.params,
                            context=context,
                        )
                        brick_latency_ms = int((time.perf_counter() - brick_t0) * 1000)
                        step_state.driver_used = result.driver_used or brick.manifest.driver_mode
                        step_state.result = result.model_dump()
                        step_state.error = result.error

                        if isinstance(result.output, dict):
                            if result.output.get("annotated_image_id"):
                                last_vision_image_id = str(result.output["annotated_image_id"])
                            if result.output.get("error_text"):
                                last_popup_error_text = str(result.output["error_text"])
                            if result.output.get("ram_warning"):
                                self._append_event(
                                    run,
                                    event_type="vision_ram_warning",
                                    level="warn",
                                    step_id=step.step_id,
                                    message=str(result.output["ram_warning"]),
                                )

                        for art in result.artifacts:
                            if art and art not in run.artifacts:
                                run.artifacts.append(art)
                                # Mirror generated deliverables to E:\local ai\<YYYY-MM-DD>\outputs\ (skip vision jpgs already mirrored to vision_snapshots)
                                if brick_id != "vision_eye":
                                    mirror_file_to_dated_dir(art, self.config, kind="outputs")

                        turn_record = {
                            "turn": turn_idx,
                            "attempt": step_state.attempts,
                            "latency_ms": brick_latency_ms,
                            "decision": decision.model_dump(),
                            "result": result.model_dump(),
                        }
                        turn_history.append(turn_record)
                        step_state.history.append(turn_record)

                        evt_data: dict[str, Any] = {
                            "turn": turn_idx,
                            "brick_id": brick_id,
                            "action": action_name,
                            "driver_used": step_state.driver_used,
                            "latency_ms": brick_latency_ms,
                            "ok": result.ok,
                            "artifacts": result.artifacts,
                            "error": result.error,
                            "output": result.output,
                            "is_vision": brick_id == "vision_eye",
                        }
                        if isinstance(result.output, dict):
                            for k in ("annotated_image_id", "confidence", "popup_type", "error_text", "recommended_action"):
                                if k in result.output:
                                    evt_data[k] = result.output[k]

                        self._append_event(
                            run,
                            event_type="brick_executed",
                            level="success" if result.ok else "warn",
                            step_id=step.step_id,
                            message=(
                                f"调用 {brick_id}.{action_name} 成功（驱动：{step_state.driver_used}，{brick_latency_ms}ms）"
                                if result.ok
                                else f"调用 {brick_id}.{action_name} 失败（第 {step_state.attempts} 次）：{result.error}"
                            ),
                            data=evt_data,
                        )
                        self._persist_snapshot(run)

                        # Hard policy block returned by an adapter escalates immediately without retrying
                        if not result.ok and isinstance(result.output, dict) and result.output.get("policy_blocked"):
                            step_state.status = "escalated"
                            run.escalated = True
                            escalation_notes.append(result.error or "安全策略硬拦截")
                            self._append_event(
                                run,
                                event_type="risk_blocked",
                                level="error",
                                step_id=step.step_id,
                                message=result.error or "安全策略硬拦截",
                                data={"brick_id": brick_id, "action": action_name, "policy_blocked": True},
                            )
                            should_stop_run = True
                            break

                        # Enforce retry ceiling cleanly if failed more than max_retries retries (1 initial + max_retries)
                        if not result.ok and step_state.attempts > max_retries:
                            # Give LLM one last turn to produce a structured ask_cloud report, or escalate on next turn
                            continue

                step_state.duration_ms = int((time.perf_counter() - step_start) * 1000)

                if not step_finished and step_state.status == "running":
                    # Max turns reached without explicit step_done
                    last_ok = bool((step_state.result or {}).get("ok"))
                    if last_ok:
                        step_state.status = "completed"
                    else:
                        step_state.status = "escalated"
                        step_state.error = step_state.error or f"步骤超过最大轮次（{max_turns}）未完成"
                        run.escalated = True
                        escalation_notes.append(step_state.error)
                        should_stop_run = True

                prior_steps_summary.append(
                    {
                        "step_id": step.step_id,
                        "title": step.title,
                        "status": step_state.status,
                        "brick_id": step_state.brick_id,
                        "action": step_state.action,
                        "artifacts": (step_state.result or {}).get("artifacts") or [],
                        "error": step_state.error,
                    }
                )
                self._persist_snapshot(run)

                if should_stop_run:
                    break

            # Finalize overall run status
            if ctrl.cancel_requested or run.status == "cancelled":
                run.status = "cancelled"
            elif run.status == "failed":
                pass
            elif any(s.status == "failed" for s in run.steps):
                run.status = "failed"
            elif run.escalated:
                # Completed execution up to escalation point; report back to Cloud Brain
                run.status = "failed" if any(s.status == "failed" for s in run.steps) else "completed"
            else:
                run.status = "completed"

            run.pending_approval = None
            run.final_report_markdown = self.generate_execution_report(run, escalation_notes=escalation_notes)
            self._append_event(
                run,
                event_type="run_finished",
                level="success" if run.status == "completed" and not run.escalated else "warn",
                message=f"运行结束（状态：{run.status}，已上报云端：{'是' if run.escalated else '否'}）。",
            )
            self._persist_snapshot(run)

        except Exception as exc:  # noqa: BLE001
            run.status = "failed"
            run.escalated = True
            run.pending_approval = None
            self._append_event(
                run,
                event_type="run_crashed",
                level="error",
                message=f"执行引擎未捕获异常：{exc}",
            )
            run.final_report_markdown = self.generate_execution_report(
                run, escalation_notes=escalation_notes + [str(exc)]
            )
            self._persist_snapshot(run)

    async def _request_approval(
        self,
        *,
        run: RunState,
        ctrl: _RunRuntimeControl,
        step_state: StepExecutionState,
        pending: PendingApproval,
        extra_event_data: Optional[dict[str, Any]] = None,
    ) -> tuple[bool, Optional[str]]:
        ctrl.approval_event.clear()
        ctrl.approval_granted = None
        ctrl.approval_comment = None

        run.status = "waiting_approval"
        run.pending_approval = pending
        step_state.status = "waiting_approval"
        evt_payload = pending.model_dump()
        if extra_event_data:
            for k, v in extra_event_data.items():
                if v is not None:
                    evt_payload[k] = v
        self._append_event(
            run,
            event_type="approval_requested",
            level="warn",
            step_id=pending.step_id,
            message=f"等待人工确认高风险动作：{pending.brick_id}.{pending.action} — {pending.risk_note}",
            data=evt_payload,
        )
        self._persist_snapshot(run)

        timeout = float((self.config.get("executor") or {}).get("approval_timeout_seconds", 0))
        if timeout > 0:
            try:
                await asyncio.wait_for(ctrl.approval_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                run.pending_approval = None
                return False, f"审批等待超时（>{int(timeout)}s）"
        else:
            await ctrl.approval_event.wait()

        granted = bool(ctrl.approval_granted)
        comment = ctrl.approval_comment
        run.pending_approval = None
        if granted and not ctrl.cancel_requested:
            run.status = "running"
            step_state.status = "running"
            self._append_event(
                run,
                event_type="approval_granted",
                level="success",
                step_id=pending.step_id,
                message=f"人工已批准执行 `{pending.brick_id}.{pending.action}`"
                + (f"（备注：{comment}）" if comment else ""),
            )
            self._persist_snapshot(run)
        return granted, comment

    async def _invoke_brick(
        self,
        *,
        run: RunState,
        brick: LoadedBrick,
        action_name: str,
        params: dict[str, Any],
        context: dict[str, Any],
    ) -> BrickResult:
        if run.mode == "mock" and self.simulate_unavailable_bricks_in_mock:
            is_external_brick = (
                brick.manifest.brick_type == "worker_ai_brick"
                or brick.manifest.driver_mode in ("dual_cli_uia", "cdp", "uia", "mcp")
            )
            if self.simulate_external_bricks_in_mock and is_external_brick:
                return self._simulate_mock_brick(
                    run,
                    brick,
                    action_name,
                    params,
                    context,
                    reason="Mock 离线演练跳过外部交互/网络积木，本地 python 积木与审批门禁照常真实执行",
                )
            health = self.registry.health_check(brick.brick_id, context)
            if not health.available:
                return self._simulate_mock_brick(run, brick, action_name, params, context, health.details)

        timeout_s = brick.manifest.timeout_seconds or int(
            (self.config.get("executor") or {}).get("default_action_timeout_seconds", 120)
        )
        return await self.registry.execute_action(
            brick.brick_id,
            action_name,
            params,
            context,
            timeout_seconds=timeout_s,
        )

    def _simulate_mock_brick(
        self,
        run: RunState,
        brick: LoadedBrick,
        action_name: str,
        params: dict[str, Any],
        context: dict[str, Any],
        reason: str,
    ) -> BrickResult:
        """Offline mock simulation for unavailable or external interactive/network bricks in mock mode."""
        target_dir = (
            Path(context["dropoff_dir"]) / brick.brick_id
            if brick.manifest.brick_type == "worker_ai_brick"
            else Path(context["outputs_dir"])
        )
        target_dir.mkdir(parents=True, exist_ok=True)
        artifacts: list[str] = []

        if brick.manifest.brick_type == "worker_ai_brick" or any(
            k in action_name for k in ("write", "download", "extract", "dispatch")
        ):
            sim_file = target_dir / f"{run.run_id}_{brick.brick_id}_{action_name}_mock.md"
            sim_file.write_text(
                f"# Mock 演练产物（{brick.manifest.name}）\n\n"
                f"- 积木：`{brick.brick_id}`（`{brick.manifest.cost_tier}` / `{brick.manifest.driver_mode}`）\n"
                f"- 动作：`{action_name}`\n"
                f"- 说明：{reason}\n"
                f"- 参数：\n```json\n{json.dumps(params, ensure_ascii=False, indent=2)}\n```\n",
                encoding="utf-8",
            )
            artifacts.append(str(sim_file))

        return BrickResult(
            ok=True,
            output={
                "simulated": True,
                "note": f"Mock 演练模式已模拟 `{brick.brick_id}.{action_name}`（{reason}）",
                "params": params,
            },
            artifacts=artifacts,
            error=None,
            driver_used=f"{brick.manifest.driver_mode} (mock_sim)",
        )

    def generate_execution_report(
        self, run: RunState, escalation_notes: Optional[list[str]] = None
    ) -> str:
        """Generate structured Chinese Markdown report ready to copy-paste back to the Cloud Brain."""
        notes = escalation_notes or []
        if run.status == "completed" and not run.escalated:
            headline = "任务全部执行完成"
        elif run.status == "cancelled":
            headline = "任务已中止（含人工拒绝或主动取消）"
        elif run.escalated:
            headline = "任务部分完成 — 需要云端大脑介入决策 (ask_cloud)"
        else:
            headline = f"任务结束（状态：{run.status}）"

        lines = [
            f"# HollowExec 执行汇报 — {run.task_sheet.title}",
            "",
            f"- **任务 ID**：`{run.task_sheet.task_id}` | **运行 ID**：`{run.run_id}`",
            f"- **执行模式**：`{run.mode}` | **总体状态**：**{headline}**",
            f"- **任务目标**：{run.task_sheet.goal}",
            "",
            "## 步骤执行总览",
            "",
            "| 步骤 | 标题 | 使用积木 / 动作 | 驱动通道 | 成本层级 | 尝试次数 | 状态 | 耗时 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for st in run.steps:
            brick_action = f"`{st.brick_id}.{st.action}`" if st.brick_id and st.action else "-"
            driver = st.driver_used or "-"
            cost = st.cost_tier or "-"
            lines.append(
                f"| {st.step_id} | {st.title} | {brick_action} | {driver} | {cost} | {st.attempts} | `{st.status}` | {st.duration_ms}ms |"
            )

        lines.append("")
        if run.artifacts:
            lines.append("## 产出文件清单 (Artifacts)")
            lines.append("")
            for art in run.artifacts:
                lines.append(f"- `{art}`")
            lines.append("")

        if notes or any(st.error for st in run.steps):
            lines.append("## 异常与待云端大脑决策事项")
            lines.append("")
            seen: set[str] = set()
            for n in notes:
                if n and n not in seen:
                    lines.append(f"- {n}")
                    seen.add(n)
            for st in run.steps:
                if st.error and st.error not in seen:
                    lines.append(f"- 步骤 {st.step_id}（{st.title}）：{st.error}")
                    seen.add(st.error)
            lines.append("")
            lines.append(
                "> 请云端大脑根据以上本地执行反馈，排查阻断原因或输出修正后的下一轮任务单 JSON。"
            )
        else:
            lines.append("## 关键结果摘要")
            lines.append("")
            for st in run.steps:
                out_preview = ""
                if st.result and st.result.get("output") is not None:
                    raw_out = st.result["output"]
                    text_out = (
                        json.dumps(raw_out, ensure_ascii=False)
                        if isinstance(raw_out, (dict, list))
                        else str(raw_out)
                    )
                    out_preview = text_out[:240] + ("..." if len(text_out) > 240 else "")
                lines.append(f"- **步骤 {st.step_id}（{st.title}）**：{out_preview or '已完成'}")
            lines.append("")
            lines.append("> 以上为本地空心执行器真实执行结果，请云端大脑验收或规划下一步任务。")

        return "\n".join(lines).strip() + "\n"
