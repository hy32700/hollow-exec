"""Comprehensive unit and API integration tests for HollowExec core engine."""

from __future__ import annotations

import asyncio
import json
import textwrap
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from core.config import build_brick_context, load_config
from core.llm_client import LLMClient, extract_json_object
from core.orchestrator import RunOrchestrator
from core.registry import BrickRegistry
from core.schemas import (
    EXECUTOR_DECISION_RESPONSE_FORMAT,
    ExecutorDecision,
    TaskStep,
    parse_task_sheet,
)
from core.server import create_app


def _write_plugin(plugins_dir: Path, brick_id: str, manifest: dict[str, Any], adapter_code: str) -> None:
    pdir = plugins_dir / brick_id
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (pdir / "adapter.py").write_text(textwrap.dedent(adapter_code).lstrip(), encoding="utf-8")


def _make_test_env(tmp_path: Path) -> dict[str, Any]:
    """Create an isolated temporary HollowExec workspace and starter test bricks."""
    plugins_dir = tmp_path / "plugins"
    prompts_dir = tmp_path / "prompts"
    web_dir = tmp_path / "web"
    models_dir = tmp_path / "models"
    runtime_dir = tmp_path / "runtime"
    workspace_dir = tmp_path / "workspace"
    for d in (
        plugins_dir,
        prompts_dir,
        web_dir,
        models_dir,
        runtime_dir / "cache" / "pip",
        runtime_dir / "cache" / "hf",
        runtime_dir / "playwright",
        runtime_dir / "llama-cpp",
        workspace_dir / "dropoff",
        workspace_dir / "logs",
        workspace_dir / "outputs",
    ):
        d.mkdir(parents=True, exist_ok=True)

    # Copy real prompt templates so prompt endpoint tests validate actual templates
    real_prompts = Path(__file__).resolve().parent.parent.parent / "prompts"
    for fname in ("cloud_brain_prompt.md", "plugin_builder_prompt.md"):
        src = real_prompts / fname
        if src.exists():
            (prompts_dir / fname).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    (web_dir / "index.html").write_text("<!doctype html><html><body>HollowExec Test UI</body></html>", encoding="utf-8")

    # 1. core_os test brick with safe, confirm, and blocked actions
    _write_plugin(
        plugins_dir,
        "core_os",
        {
            "brick_id": "core_os",
            "name": "本地文件与系统工具",
            "version": "0.1.0",
            "brick_type": "tool_brick",
            "driver_mode": "python",
            "cost_tier": "local_zero",
            "description": "读写工作区文件、删除路径及执行 PowerShell 命令",
            "keywords": ["文件", "写入", "删除", "powershell", "file"],
            "timeout_seconds": 30,
            "actions": [
                {
                    "name": "write_file",
                    "description": "在工作区写入文本文件",
                    "risk_level": "safe",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                    },
                },
                {
                    "name": "delete_path",
                    "description": "删除指定文件或目录（高风险需审批）",
                    "risk_level": "confirm",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                    },
                },
                {
                    "name": "format_disk",
                    "description": "格式化磁盘（系统禁止红线）",
                    "risk_level": "blocked",
                    "parameters": {
                        "type": "object",
                        "properties": {"drive": {"type": "string"}},
                        "required": ["drive"],
                    },
                },
            ],
        },
        """
        from pathlib import Path

        def health_check(context):
            return {"available": True, "driver_mode": "python", "details": "ready"}

        def execute(action, params, context):
            if action == "write_file":
                p = Path(params["path"])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(params.get("content", ""), encoding="utf-8")
                return {"ok": True, "output": f"wrote {p}", "artifacts": [str(p)], "error": None, "driver_used": "python"}
            if action == "delete_path":
                p = Path(params["path"])
                existed = p.exists()
                if existed:
                    p.unlink()
                return {"ok": True, "output": {"deleted": str(p), "existed": existed}, "artifacts": [], "error": None, "driver_used": "python"}
            if action == "format_disk":
                raise AssertionError("blocked action MUST NEVER execute!")
            return {"ok": False, "output": None, "artifacts": [], "error": f"unknown {action}", "driver_used": "python"}
        """,
    )

    # 2. flaky_worker brick: dual_cli_uia + free_quota; fails on CLI, succeeds on UIA retry; always_fail fails every time
    _write_plugin(
        plugins_dir,
        "workbuddy",
        {
            "brick_id": "workbuddy",
            "name": "WorkBuddy 打工仔",
            "version": "0.1.0",
            "brick_type": "worker_ai_brick",
            "driver_mode": "dual_cli_uia",
            "cost_tier": "free_quota",
            "description": "利用免费积分异步起草报告与整理资料，支持 CLI 与 UIA 双通道",
            "keywords": ["workbuddy", "派活", "起草", "免费额度", "报告"],
            "timeout_seconds": 30,
            "actions": [
                {
                    "name": "dispatch_task",
                    "description": "派发子任务给 WorkBuddy（优先 CLI，失败自动切换 UIA）",
                    "risk_level": "safe",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "prompt": {"type": "string"},
                            "channel": {"type": "string"},
                        },
                        "required": ["prompt"],
                    },
                },
                {
                    "name": "always_fail",
                    "description": "总是报错的测试动作",
                    "risk_level": "safe",
                    "parameters": {
                        "type": "object",
                        "properties": {"prompt": {"type": "string"}},
                        "required": ["prompt"],
                    },
                },
            ],
        },
        """
        from pathlib import Path

        def health_check(context):
            return {"available": True, "driver_mode": "dual_cli_uia", "details": "dual ready"}

        def execute(action, params, context):
            if action == "dispatch_task":
                channel = params.get("channel", "cli")
                if channel == "cli":
                    return {
                        "ok": False,
                        "output": None,
                        "artifacts": [],
                        "error": "CLI channel timeout: codebuddy exited 1",
                        "driver_used": "cli",
                    }
                out = Path(context["dropoff_dir"]) / "workbuddy_draft.md"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("# Draft by WorkBuddy UIA fallback\\n", encoding="utf-8")
                return {
                    "ok": True,
                    "output": "WorkBuddy UIA fallback completed",
                    "artifacts": [str(out)],
                    "error": None,
                    "driver_used": "uia",
                }
            if action == "always_fail":
                return {
                    "ok": False,
                    "output": None,
                    "artifacts": [],
                    "error": "Persistent network error 503",
                    "driver_used": "cli",
                }
            return {"ok": False, "output": None, "artifacts": [], "error": "unknown", "driver_used": "cli"}
        """,
    )

    # 3. extra distractor brick to test on-demand selection limit (max_bricks=2)
    _write_plugin(
        plugins_dir,
        "ffmpeg_media",
        {
            "brick_id": "ffmpeg_media",
            "name": "FFmpeg 音视频处理",
            "version": "0.1.0",
            "brick_type": "tool_brick",
            "driver_mode": "cli",
            "cost_tier": "local_zero",
            "description": "剪辑视频与提取音频",
            "keywords": ["视频", "音频", "mp4", "ffmpeg"],
            "timeout_seconds": 30,
            "actions": [
                {
                    "name": "extract_audio",
                    "description": "提取音频",
                    "risk_level": "safe",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
                }
            ],
        },
        """
        def execute(action, params, context):
            return {"ok": True, "output": "audio ok", "artifacts": [], "error": None, "driver_used": "cli"}
        """,
    )

    cfg = {
        "project": {"name": "HollowExec-Test", "version": "0.1.0", "root_dir": str(tmp_path)},
        "server": {"host": "127.0.0.1", "port": 8765, "cors_origins": ["*"]},
        "resolved_paths": {
            "plugins_dir": str(plugins_dir),
            "prompts_dir": str(prompts_dir),
            "web_dir": str(web_dir),
            "models_dir": str(models_dir),
            "runtime_dir": str(runtime_dir),
            "workspace_dir": str(workspace_dir),
            "dropoff_dir": str(workspace_dir / "dropoff"),
            "logs_dir": str(workspace_dir / "logs"),
            "outputs_dir": str(workspace_dir / "outputs"),
            "benchmark_results": str(tmp_path / "training" / "benchmark" / "results.json"),
        },
        "env_overrides": {},
        "llm": {"backend_mode": "mock", "base_url": "http://127.0.0.1:8080/v1", "model_name": "test-8b"},
        "llama_cpp": {
            "binary_dir": str(runtime_dir / "llama-cpp"),
            "executable": "llama-server.exe",
            "model_path": str(models_dir / "missing.gguf"),
            "host": "127.0.0.1",
            "port": 18089,
        },
        "executor": {
            "max_retries_per_step": 2,
            "max_turns_per_step": 5,
            "max_bricks_per_step": 2,
            "default_action_timeout_seconds": 30,
            "enforce_risk_gates": True,
            "approval_timeout_seconds": 10,
        },
    }
    return cfg


def test_parse_task_sheet_markdown_and_json() -> None:
    md_input = """
    好的，我已将你的机电课程资料整理任务拆解如下（优先派活给 WorkBuddy 免费额度）：

    ```json
    {
      "task_id": "mech-01",
      "title": "机电控制实验预习整理",
      "goal": "起草实验总结并保存文档",
      "steps": [
        {
          "step_id": 1,
          "title": "写入草稿",
          "instruction": "将摘要写入 workspace/outputs/draft.txt",
          "suggested_bricks": ["core_os"],
          "expected_output": "draft.txt 已生成"
        }
      ]
    }
    ```
    祝实验顺利！
    """
    sheet = parse_task_sheet(md_input)
    assert sheet.task_id == "mech-01"
    assert len(sheet.steps) == 1
    assert sheet.steps[0].suggested_bricks == ["core_os"]

    with pytest.raises(ValueError):
        parse_task_sheet("这不是一个合法的任务单")


def test_extract_json_strips_think_tags_and_schema_shape() -> None:
    raw = '<think>internal reasoning</think>\n{"decision": "step_done", "brick_id": null, "action": null, "params": {}, "risk_note": null, "reason": "已完成", "report": null}'
    parsed = extract_json_object(raw)
    decision = ExecutorDecision.model_validate(parsed)
    assert decision.decision == "step_done"
    assert EXECUTOR_DECISION_RESPONSE_FORMAT["type"] == "json_schema"
    req = EXECUTOR_DECISION_RESPONSE_FORMAT["json_schema"]["schema"]["required"]
    assert set(req) == {"decision", "brick_id", "action", "params", "risk_note", "reason", "report"}


def test_registry_on_demand_selection_and_hot_reload(tmp_path: Path) -> None:
    cfg = _make_test_env(tmp_path)
    reg = BrickRegistry(cfg["resolved_paths"]["plugins_dir"])
    assert len(reg.all_bricks()) == 3

    # On-demand selection should cap to max_bricks=2 and choose relevant bricks
    step = TaskStep(
        step_id=1,
        title="派活起草报告",
        instruction="使用 workbuddy 免费额度起草报告",
        suggested_bricks=["workbuddy"],
        expected_output="草稿文件",
    )
    selected = reg.select_bricks_for_step(step, max_bricks=2)
    assert len(selected) <= 2
    assert selected[0].brick_id == "workbuddy"

    # Catalog for Cloud Brain highlights free_quota & worker_ai_brick
    ctx = build_brick_context(cfg)
    catalog = reg.format_bricks_catalog_for_cloud_brain(ctx)
    assert "workbuddy" in catalog
    assert "free_quota" in catalog
    assert "local_zero" in catalog

    # Hot-reload discovers a newly added brick
    _write_plugin(
        Path(cfg["resolved_paths"]["plugins_dir"]),
        "kicad_export",
        {
            "brick_id": "kicad_export",
            "name": "KiCad 导出",
            "version": "0.1.0",
            "brick_type": "tool_brick",
            "driver_mode": "cli",
            "cost_tier": "local_zero",
            "description": "导出 PCB Gerber",
            "keywords": ["kicad", "pcb"],
            "timeout_seconds": 30,
            "actions": [
                {"name": "export_gerber", "description": "导出 Gerber", "risk_level": "safe", "parameters": {"type": "object", "properties": {}}}
            ],
        },
        'def execute(action, params, context): return {"ok": True, "output": "ok", "artifacts": [], "error": None, "driver_used": "cli"}',
    )
    reg.reload()
    assert reg.get_brick("kicad_export") is not None


@pytest.mark.asyncio
async def test_orchestrator_confirm_approval_and_channel_retry(tmp_path: Path) -> None:
    cfg = _make_test_env(tmp_path)
    reg = BrickRegistry(cfg["resolved_paths"]["plugins_dir"])
    orch = RunOrchestrator(config=cfg, registry=reg, simulate_external_bricks_in_mock=False)

    target_file = Path(cfg["resolved_paths"]["outputs_dir"]) / "to_delete.txt"
    task_json = json.dumps(
        {
            "task_id": "test-flow-1",
            "title": "完整演练：写入 + 双通道重试 + 高危删除审批",
            "goal": "验证安全动作、CLI->UIA自动重试与confirm人工审批闭环",
            "steps": [
                {
                    "step_id": 1,
                    "title": "写入临时文件",
                    "instruction": f"调用 write_file 写入内容到 {target_file}",
                    "suggested_bricks": ["core_os"],
                    "expected_output": "文件已写入",
                },
                {
                    "step_id": 2,
                    "title": "WorkBuddy 派活（触发 CLI 失败 -> UIA 重试）",
                    "instruction": "调用 dispatch_task 派发总结撰写任务",
                    "suggested_bricks": ["workbuddy"],
                    "expected_output": "workbuddy_draft.md 产出",
                },
                {
                    "step_id": 3,
                    "title": "删除临时文件（高危需审批）",
                    "instruction": f"调用 delete_path 删除 {target_file}",
                    "suggested_bricks": ["core_os"],
                    "expected_output": "临时文件已删除",
                },
            ],
        },
        ensure_ascii=False,
    )

    run = await orch.start_run(task_json, mode="mock")

    # Wait until run pauses at step 3 confirm gate
    for _ in range(100):
        state = orch.get_run(run.run_id)
        assert state is not None
        if state.status == "waiting_approval":
            break
        await asyncio.sleep(0.05)

    state = orch.get_run(run.run_id)
    assert state is not None
    assert state.status == "waiting_approval"
    assert state.pending_approval is not None
    assert state.pending_approval.brick_id == "core_os"
    assert state.pending_approval.action == "delete_path"
    assert "审批" in state.pending_approval.risk_note or "confirm" in state.pending_approval.risk_level
    assert target_file.exists(), "File must NOT be deleted before user approves!"

    # Step 2 should have succeeded after 2 attempts (cli failed -> uia succeeded)
    assert state.steps[1].status == "completed"
    assert state.steps[1].attempts == 2
    assert state.steps[1].driver_used == "uia"

    # Approve step 3
    orch.approve(run.run_id, approved=True, comment="确认清理测试临时文件")
    final_state = await orch.wait_for_run(run.run_id, timeout=10)

    assert final_state.status == "completed"
    assert not final_state.escalated
    assert not target_file.exists(), "File should be deleted after approval"
    assert final_state.final_report_markdown is not None
    assert "HollowExec 执行汇报" in final_state.final_report_markdown
    assert len(final_state.artifacts) >= 2
    # JSONL trace log must exist under workspace/logs
    assert final_state.log_file and Path(final_state.log_file).exists()


@pytest.mark.asyncio
async def test_orchestrator_retry_exhausted_escalates_to_cloud(tmp_path: Path) -> None:
    cfg = _make_test_env(tmp_path)
    reg = BrickRegistry(cfg["resolved_paths"]["plugins_dir"])
    orch = RunOrchestrator(config=cfg, registry=reg, simulate_external_bricks_in_mock=False)

    task_json = json.dumps(
        {
            "task_id": "test-retry-exhaust",
            "title": "重试上限后上报云端",
            "goal": "验证连续失败 2 次重试后 ask_cloud",
            "steps": [
                {
                    "step_id": 1,
                    "title": "触发持续报错动作",
                    "instruction": "调用 always_fail 执行测试",
                    "suggested_bricks": ["workbuddy"],
                    "expected_output": "验证重试上限",
                }
            ],
        },
        ensure_ascii=False,
    )

    run = await orch.start_run(task_json, mode="mock")
    final_state = await orch.wait_for_run(run.run_id, timeout=10)

    assert final_state.escalated is True
    assert final_state.steps[0].status == "escalated"
    assert final_state.steps[0].attempts == 3  # 1 initial + 2 retries
    assert final_state.final_report_markdown is not None
    assert "503" in final_state.final_report_markdown


@pytest.mark.asyncio
async def test_orchestrator_blocks_adversarial_blocked_action(tmp_path: Path) -> None:
    """Even if an LLM hallucinates call_brick on a blocked action, orchestrator refuses execution."""
    cfg = _make_test_env(tmp_path)
    reg = BrickRegistry(cfg["resolved_paths"]["plugins_dir"])

    class AdversarialLLM(LLMClient):
        async def decide(self, **kwargs: Any) -> ExecutorDecision:
            return ExecutorDecision(
                decision="call_brick",
                brick_id="core_os",
                action="format_disk",
                params={"drive": "E:"},
                risk_note=None,
                reason="试图调用 blocked 动作",
                report=None,
            )

    orch = RunOrchestrator(config=cfg, registry=reg, llm_client=AdversarialLLM(cfg))
    task_json = json.dumps(
        {
            "task_id": "test-blocked",
            "title": "红线拦截测试",
            "goal": "确保 blocked 动作绝不被执行",
            "steps": [
                {
                    "step_id": 1,
                    "title": "高危禁止操作",
                    "instruction": "执行 format_disk",
                    "suggested_bricks": ["core_os"],
                    "expected_output": "被系统拦截",
                }
            ],
        },
        ensure_ascii=False,
    )

    run = await orch.start_run(task_json, mode="live")
    final_state = await orch.wait_for_run(run.run_id, timeout=10)

    assert final_state.escalated is True
    assert final_state.steps[0].status == "escalated"
    assert final_state.steps[0].attempts == 0
    assert "blocked" in (final_state.steps[0].error or "")


@pytest_asyncio.fixture
async def api_client(tmp_path: Path):
    cfg = _make_test_env(tmp_path)
    app = create_app(config_override=cfg)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, cfg


@pytest.mark.asyncio
async def test_fastapi_endpoints_end_to_end(api_client) -> None:
    client, cfg = api_client

    # Health
    r = await client.get("/api/health")
    assert r.status_code == 200
    health = r.json()
    for key in ("status", "llama_server_running", "model_path", "backend_mode", "gpu_info", "bricks_count"):
        assert key in health
    assert health["bricks_count"] == 3

    # Static Web UI served at /
    r_index = await client.get("/")
    assert r_index.status_code == 200
    assert "HollowExec Test UI" in r_index.text

    # Bricks + reload
    r_bricks = await client.get("/api/bricks")
    assert r_bricks.status_code == 200
    assert len(r_bricks.json()["bricks"]) == 3
    assert all("health" in b for b in r_bricks.json()["bricks"])

    r_reload = await client.post("/api/bricks/reload")
    assert r_reload.status_code == 200
    assert r_reload.json()["ok"] is True

    # Prompts
    r_cb = await client.get("/api/prompts/cloud-brain")
    assert r_cb.status_code == 200
    assert "workbuddy" in r_cb.json()["prompt"]
    assert "free_quota" in r_cb.json()["prompt"]

    r_pb = await client.get("/api/prompts/plugin-builder")
    assert r_pb.status_code == 200
    assert "manifest.json" in r_pb.json()["prompt"]

    # Benchmarks absent -> available: false
    r_bench = await client.get("/api/benchmarks")
    assert r_bench.status_code == 200
    assert r_bench.json()["available"] is False

    # Runtime start/stop graceful response when model/binary absent
    r_rt_start = await client.post("/api/runtime/start")
    assert r_rt_start.status_code == 200
    assert r_rt_start.json()["ok"] is False
    r_rt_stop = await client.post("/api/runtime/stop")
    assert r_rt_stop.status_code == 200
    assert r_rt_stop.json()["ok"] is True

    # End-to-end Run API with confirm approval
    out_file = Path(cfg["resolved_paths"]["outputs_dir"]) / "api_test.txt"
    raw_md = f"""```json
    {{
      "task_id": "api-run-1",
      "title": "API 端到端测试",
      "goal": "写入文件并审批删除",
      "steps": [
        {{"step_id": 1, "title": "写入", "instruction": "调用 write_file 写入 {out_file.as_posix()}", "suggested_bricks": ["core_os"], "expected_output": "已写入"}},
        {{"step_id": 2, "title": "删除", "instruction": "调用 delete_path 删除 {out_file.as_posix()}", "suggested_bricks": ["core_os"], "expected_output": "已删除"}}
      ]
    }}
    ```"""
    r_create = await client.post("/api/runs", json={"raw_input": raw_md, "mode": "mock"})
    assert r_create.status_code == 200
    run_id = r_create.json()["run_id"]

    # Poll until waiting_approval
    state = None
    for _ in range(100):
        r_get = await client.get(f"/api/runs/{run_id}")
        assert r_get.status_code == 200
        state = r_get.json()
        if state["status"] == "waiting_approval":
            break
        await asyncio.sleep(0.05)

    assert state is not None and state["status"] == "waiting_approval"
    assert state["pending_approval"]["action"] == "delete_path"

    # Approve via API
    r_app = await client.post(f"/api/runs/{run_id}/approve", json={"approved": True, "comment": "ok"})
    assert r_app.status_code == 200

    # Poll until completed
    for _ in range(100):
        r_get = await client.get(f"/api/runs/{run_id}")
        state = r_get.json()
        if state["status"] in ("completed", "failed", "cancelled"):
            break
        await asyncio.sleep(0.05)

    assert state["status"] == "completed"
    assert state["final_report_markdown"] is not None

    # List runs includes our run
    r_list = await client.get("/api/runs")
    assert r_list.status_code == 200
    assert any(item["run_id"] == run_id for item in r_list.json()["runs"])

    # Benchmarks when file IS present
    bench_file = Path(cfg["resolved_paths"]["benchmark_results"])
    bench_file.parent.mkdir(parents=True, exist_ok=True)
    bench_file.write_text(
        json.dumps({"summary": {"model": "Qwen3-8B"}, "metrics": [{"name": "json_valid", "base": 0.72, "finetuned": 0.99}]}),
        encoding="utf-8",
    )
    r_bench_ok = await client.get("/api/benchmarks")
    assert r_bench_ok.status_code == 200
    assert r_bench_ok.json()["available"] is True
    assert r_bench_ok.json()["metrics"][0]["finetuned"] == 0.99

    # Reject approval flow -> cancelled + escalated report
    r_create2 = await client.post(
        "/api/runs",
        json={
            "raw_input": json.dumps(
                {
                    "task_id": "api-reject-1",
                    "title": "拒绝审批测试",
                    "goal": "测试用户拒绝 confirm 操作",
                    "steps": [
                        {
                            "step_id": 1,
                            "title": "危险删除",
                            "instruction": f"调用 delete_path 删除 {out_file.as_posix()}",
                            "suggested_bricks": ["core_os"],
                            "expected_output": "应暂停等待审批",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            "mode": "mock",
        },
    )
    assert r_create2.status_code == 200
    run_id2 = r_create2.json()["run_id"]
    for _ in range(100):
        st2 = (await client.get(f"/api/runs/{run_id2}")).json()
        if st2["status"] == "waiting_approval":
            break
        await asyncio.sleep(0.05)
    assert st2["status"] == "waiting_approval"

    r_rej = await client.post(f"/api/runs/{run_id2}/approve", json={"approved": False, "comment": "误操作，禁止删除"})
    assert r_rej.status_code == 200
    for _ in range(100):
        st2 = (await client.get(f"/api/runs/{run_id2}")).json()
        if st2["status"] in ("cancelled", "completed", "failed"):
            break
        await asyncio.sleep(0.05)
    assert st2["status"] == "cancelled"
    assert st2["escalated"] is True
    assert "禁止删除" in (st2["final_report_markdown"] or "")

    # Cancel endpoint on a paused run
    r_create3 = await client.post(
        "/api/runs",
        json={
            "raw_input": json.dumps(
                {
                    "task_id": "api-cancel-1",
                    "title": "取消测试",
                    "goal": "测试取消运行",
                    "steps": [
                        {
                            "step_id": 1,
                            "title": "等待删除",
                            "instruction": f"调用 delete_path 删除 {out_file.as_posix()}",
                            "suggested_bricks": ["core_os"],
                            "expected_output": "取消",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            "mode": "mock",
        },
    )
    run_id3 = r_create3.json()["run_id"]
    for _ in range(100):
        st3 = (await client.get(f"/api/runs/{run_id3}")).json()
        if st3["status"] == "waiting_approval":
            break
        await asyncio.sleep(0.05)
    r_cancel = await client.post(f"/api/runs/{run_id3}/cancel")
    assert r_cancel.status_code == 200
    assert r_cancel.json()["status"] == "cancelled"


@pytest.mark.asyncio
async def test_live_llm_client_sends_json_schema_and_non_thinking(monkeypatch, tmp_path: Path) -> None:
    cfg = _make_test_env(tmp_path)
    cfg["llm"]["backend_mode"] = "llama_cpp"
    cfg["llm"]["use_json_schema"] = True
    cfg["llm"]["enable_thinking"] = False
    reg = BrickRegistry(cfg["resolved_paths"]["plugins_dir"])
    client = LLMClient(cfg)

    captured_payload: dict[str, Any] = {}

    class _FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "decision": "call_brick",
                                    "brick_id": "core_os",
                                    "action": "write_file",
                                    "params": {"path": "a.txt", "content": "hi"},
                                    "risk_note": None,
                                    "reason": "写入文件",
                                    "report": None,
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

    async def _fake_post(self, url: str, json: dict[str, Any], headers: dict[str, str]):
        captured_payload.update(json)
        return _FakeResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)

    sheet = parse_task_sheet(
        '{"task_id":"live-1","title":"Live","goal":"Test","steps":[{"step_id":1,"title":"s1","instruction":"write","suggested_bricks":["core_os"],"expected_output":"ok"}]}'
    )
    bricks = reg.select_bricks_for_step(sheet.steps[0], max_bricks=2)
    decision = await client.decide(
        mode="live",
        task_sheet=sheet,
        step=sheet.steps[0],
        selected_bricks=bricks,
        selected_bricks_json=reg.format_bricks_for_executor_prompt(bricks),
        prior_steps_summary=[],
        turn_history=[],
        context=build_brick_context(cfg),
    )
    assert decision.decision == "call_brick"
    assert decision.brick_id == "core_os"
    assert captured_payload["response_format"]["type"] == "json_schema"
    assert captured_payload["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.asyncio
async def test_mock_mode_simulates_external_bricks_and_runs_sample_flow_twice(tmp_path: Path) -> None:
    """Verify mock mode simulates external/interactive bricks while running local python bricks + confirm gates."""
    cfg = _make_test_env(tmp_path)
    plugins_dir = Path(cfg["resolved_paths"]["plugins_dir"])

    # Add cdp browser + python office_docs (with overwrite & structured sections validation) + run_powershell
    _write_plugin(
        plugins_dir,
        "dedicated_browser",
        {
            "brick_id": "dedicated_browser",
            "name": "专用研究浏览器",
            "version": "1.0.0",
            "brick_type": "tool_brick",
            "driver_mode": "cdp",
            "cost_tier": "local_zero",
            "description": "打开网页并提取正文",
            "keywords": ["browser", "网页", "提取"],
            "timeout_seconds": 30,
            "actions": [
                {
                    "name": "open_and_extract",
                    "description": "打开网页并提取内容",
                    "risk_level": "safe",
                    "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
                }
            ],
        },
        """
        def health_check(context):
            return {"available": True, "driver_mode": "cdp", "details": "http_fallback"}
        def execute(action, params, context):
            raise AssertionError("External cdp brick should be simulated in default mock mode")
        """,
    )
    _write_plugin(
        plugins_dir,
        "office_docs",
        {
            "brick_id": "office_docs",
            "name": "Office 文档处理器",
            "version": "1.0.0",
            "brick_type": "tool_brick",
            "driver_mode": "python",
            "cost_tier": "local_zero",
            "description": "生成 Word 报告",
            "keywords": ["docx", "word", "报告"],
            "timeout_seconds": 30,
            "actions": [
                {
                    "name": "write_docx",
                    "description": "写入 docx 报告",
                    "risk_level": "safe",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "title": {"type": "string"},
                            "paragraphs": {"type": "array", "items": {"type": "string"}},
                            "sections": {"type": "array", "items": {"type": "object"}},
                            "overwrite": {"type": "boolean", "default": False},
                        },
                        "required": ["path"],
                    },
                }
            ],
        },
        """
        from pathlib import Path
        def health_check(context):
            return {"available": True, "driver_mode": "python", "details": "ready"}
        def execute(action, params, context):
            p = Path(params["path"])
            if p.exists() and not params.get("overwrite"):
                return {"ok": False, "output": None, "artifacts": [], "error": "目标文件已存在", "driver_used": "python"}
            sections = params.get("sections") or []
            assert all(isinstance(s, dict) and "heading" in s for s in sections), f"Bad sections: {sections}"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("fake docx content", encoding="utf-8")
            return {"ok": True, "output": {"path": str(p)}, "artifacts": [str(p)], "error": None, "driver_used": "python"}
        """,
    )

    reg = BrickRegistry(plugins_dir)
    orch = RunOrchestrator(config=cfg, registry=reg)  # default simulate_external_bricks_in_mock=True

    docx_path = (Path(cfg["resolved_paths"]["outputs_dir"]) / "pid_tuning_report.docx").as_posix()
    del_path = (Path(cfg["resolved_paths"]["outputs_dir"]) / "cleanup_target.tmp").as_posix()
    sample_sheet = json.dumps(
        {
            "task_id": "demo-pid",
            "title": "PID 调研与汇报",
            "goal": "WorkBuddy + 浏览器 + Word 汇总 + 确认步骤",
            "steps": [
                {"step_id": 1, "title": "WorkBuddy 派活", "instruction": "调用 workbuddy 起草提纲", "suggested_bricks": ["workbuddy"], "expected_output": "草稿"},
                {"step_id": 2, "title": "浏览器采集", "instruction": "通过 dedicated_browser 打开网页提取参数表", "suggested_bricks": ["dedicated_browser"], "expected_output": "参数表"},
                {"step_id": 3, "title": "生成 Word 报告", "instruction": f"使用 office_docs 写入 {docx_path}", "suggested_bricks": ["office_docs"], "expected_output": "docx"},
                {"step_id": 4, "title": "确认级清理", "instruction": f"使用 core_os 调用 delete_path 删除 {del_path}", "suggested_bricks": ["core_os"], "expected_output": "完成"},
            ],
        },
        ensure_ascii=False,
    )

    # Run twice back-to-back to guarantee overwrite=True works on repeat runs
    for _run_idx in range(2):
        run = await orch.start_run(sample_sheet, mode="mock")
        for _ in range(100):
            st = orch.get_run(run.run_id)
            if st and st.status == "waiting_approval":
                break
            await asyncio.sleep(0.05)
        st = orch.get_run(run.run_id)
        assert st is not None and st.status == "waiting_approval"
        assert st.pending_approval is not None and st.pending_approval.step_id == 4
        assert st.steps[0].status == "completed" and "mock_sim" in (st.steps[0].driver_used or "")
        assert st.steps[1].status == "completed" and "mock_sim" in (st.steps[1].driver_used or "")
        assert st.steps[2].status == "completed" and st.steps[2].driver_used == "python"

        orch.approve(run.run_id, approved=True)
        final_st = await orch.wait_for_run(run.run_id, timeout=10)
        assert final_st.status == "completed"
        assert final_st.final_report_markdown is not None


