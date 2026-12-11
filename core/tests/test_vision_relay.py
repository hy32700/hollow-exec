"""Comprehensive tests for HollowExec v0.2 app policy, CPU vision runtime, dated outputs, and Cloud Relay."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from core.app_policy import (
    ALLOWED_AI_APPS,
    FORBIDDEN_APPS,
    check_action_policy,
    check_hotkey_policy,
    check_text_for_forbidden_app,
    classify_app_name,
)
from core.config import get_dated_output_dirs, load_config, mirror_file_to_dated_dir
from core.llm_client import LLMClient
from core.orchestrator import RunOrchestrator
from core.registry import BrickRegistry
from core.runtime_manager import RuntimeManager, VisionRuntimeManager
from core.schemas import ExecutorDecision, TaskStep
from core.server import create_app
from relay.server import create_relay_app


# ==============================================================================
# 1. Hard App Policy & Dangerous Hotkey Guardrails
# ==============================================================================


@pytest.mark.parametrize(
    "forbidden_sample,expected_canonical",
    [
        ("Claude Desktop", "Claude"),
        ("claude.exe", "Claude"),
        ("打开 Claude Code", "Claude"),
        ("Codex", "Codex"),
        ("ChatGPT Desktop", "Codex"),
        ("Cursor IDE", "Cursor"),
        ("cursor.exe", "Cursor"),
        ("双击 Cursor 图标", "Cursor"),
        ("Grokbot", "Grokbot"),
        ("xAI Grok", "Grokbot"),
        ("Gemini CLI", "Gemini"),
        ("Google Gemini", "Gemini"),
        ("Antigravity IDE", "Antigravity"),
        ("agy.exe", "Antigravity"),
        ("Clash Verge", "Clash"),
        ("clash-verge.exe", "Clash"),
        ("mihomo.exe", "Clash"),
    ],
)
def test_app_policy_blocks_all_seven_forbidden_apps(forbidden_sample: str, expected_canonical: str) -> None:
    dec = classify_app_name(forbidden_sample)
    assert not dec.allowed
    assert dec.status == "blocked"
    assert dec.matched_app == expected_canonical
    assert "WorkBuddy" in dec.reason and "豆包" in dec.reason


@pytest.mark.parametrize(
    "allowed_ai",
    ["WorkBuddy", "CodeBuddy", "豆包", "Doubao.exe", "MiniMax Code", "MiniMax", "Qoder CN", "Qoder.exe"],
)
def test_app_policy_allows_only_four_whitelisted_ai_apps(allowed_ai: str) -> None:
    dec = classify_app_name(allowed_ai)
    assert dec.allowed is True
    assert dec.status == "allowed_ai"


@pytest.mark.parametrize(
    "normal_tool",
    [
        "AutoCAD 2020",
        "SOLIDWORKS 2025",
        "CAXA CAD",
        "Creo Parametric",
        "PyCharm",
        "Visual Studio Code",
        "TIA Portal V18",
        "STM32CubeIDE",
        "Keil uVision5",
        "Proteus 8 Professional",
        "Microsoft Edge",
        "Google Chrome",
        "WPS Office",
        "move mouse cursor to search bar",
        "SetCursorPos(500, 300)",
    ],
)
def test_app_policy_allows_engineering_tools_and_benign_cursor_phrases(normal_tool: str) -> None:
    dec = classify_app_name(normal_tool)
    assert dec.allowed is True
    assert dec.status == "allowed_tool"


def test_app_policy_negation_guard_and_dangerous_hotkeys() -> None:
    # Negation in step text should not false-block an otherwise safe step
    safe_neg = check_text_for_forbidden_app("盘点桌面，不要点击 Claude 或 Clash Verge，仅打开 WorkBuddy", ignore_negated=True)
    assert safe_neg.allowed is True

    # Positive intent MUST block
    bad_pos = check_text_for_forbidden_app("请帮我打开 Clash Verge 切换节点", ignore_negated=True)
    assert bad_pos.allowed is False
    assert bad_pos.matched_app == "Clash"

    # Dangerous hotkeys strictly blocked
    for bad_hk in ("Ctrl+Alt+Del", "Ctrl+Alt+Delete", ["Control", "Alt", "Del"], "Win+R", "Win+L", ["Windows", "l"]):
        res = check_hotkey_policy(bad_hk)
        assert res.allowed is False
        assert res.status == "blocked"
        assert res.category == "dangerous_hotkey"

    for ok_hk in ("Win+D", "Esc", "Alt+F4", "Ctrl+W", ["Ctrl", "L"]):
        res = check_hotkey_policy(ok_hk)
        assert res.allowed is True


# ==============================================================================
# 2. GPU vs CPU GGUF Isolation, Lazy Vision Runtime, & Dated Outputs
# ==============================================================================


def _build_minimal_cfg(tmp_path: Path) -> dict[str, Any]:
    plugins_dir = Path(__file__).resolve().parent.parent.parent / "plugins"
    prompts_dir = Path(__file__).resolve().parent.parent.parent / "prompts"
    web_dir = Path(__file__).resolve().parent.parent.parent / "web"
    models_dir = tmp_path / "models"
    runtime_dir = tmp_path / "runtime"
    workspace_dir = tmp_path / "workspace"
    for d in (models_dir, runtime_dir / "llama-cpp", workspace_dir / "dropoff", workspace_dir / "logs" / "vision", workspace_dir / "outputs"):
        d.mkdir(parents=True, exist_ok=True)
    return {
        "project": {"name": "HollowExec-Test", "version": "0.2.0", "root_dir": str(tmp_path)},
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
            "vision_logs_dir": str(workspace_dir / "logs" / "vision"),
            "outputs_dir": str(workspace_dir / "outputs"),
            "benchmark_results": str(tmp_path / "results.json"),
        },
        "env_overrides": {},
        "llm": {"backend_mode": "mock", "base_url": "http://127.0.0.1:18080/v1", "model_name": "test-8b"},
        "llama_cpp": {
            "binary_dir": str(runtime_dir / "llama-cpp"),
            "executable": "llama-server.exe",
            "model_path": str(models_dir / "missing_8b.gguf"),
            "host": "127.0.0.1",
            "port": 18080,
        },
        "vision_llm": {
            "enabled": True,
            "binary_dir": str(runtime_dir / "llama-cpp"),
            "executable": "llama-server.exe",
            "model_path": "models/hollow-exec-vision-3b-q4_k_m.gguf",
            "mmproj_path": "models/hollow-exec-vision-3b-mmproj.gguf",
            "host": "127.0.0.1",
            "port": 18081,
            "n_gpu_layers": 0,
            "no_mmproj_offload": True,
            "device": "none",
            "threads": 10,
            "ctx_size": 2048,
            "parallel": 1,
            "idle_unload_seconds": 180,
            "min_free_ram_gb": 2.0,
        },
        "relay": {"enabled": False, "local_config_file": "relay.local.json"},
        "dated_outputs": {"enable_dated_outputs": True, "dated_output_root": str(tmp_path / "dated_root")},
        "app_policy": {"enforce": True},
        "executor": {
            "max_retries_per_step": 2,
            "max_turns_per_step": 5,
            "max_bricks_per_step": 2,
            "default_action_timeout_seconds": 30,
            "enforce_risk_gates": True,
            "approval_timeout_seconds": 10,
        },
    }


def test_gpu_model_finder_strictly_excludes_vision_mmproj_and_lora(tmp_path: Path) -> None:
    cfg = _build_minimal_cfg(tmp_path)
    models_dir = Path(cfg["resolved_paths"]["models_dir"])
    # Drop vision, vl, mmproj, and lora GGUFs in models/ — NONE may be picked by GPU 8B RuntimeManager
    (models_dir / "hollow-exec-vision-3b-q4_k_m.gguf").write_bytes(b"fake")
    (models_dir / "hollow-exec-vision-3b-mmproj.gguf").write_bytes(b"fake")
    (models_dir / "qwen2.5-vl-3b-instruct.gguf").write_bytes(b"fake")
    (models_dir / "hollow-exec-qwen3-8b-lora.gguf").write_bytes(b"fake")

    rt = RuntimeManager(cfg)
    assert rt.find_model_path() is None

    # Once a real 8B base/merged GGUF exists, GPU RuntimeManager finds it cleanly
    real_8b = models_dir / "qwen3-8b-q4_k_m.gguf"
    real_8b.write_bytes(b"fake8b")
    assert rt.find_model_path() == real_8b


def test_vision_runtime_command_flags_and_idle_unload(tmp_path: Path) -> None:
    cfg = _build_minimal_cfg(tmp_path)
    models_dir = Path(cfg["resolved_paths"]["models_dir"])
    exe = Path(cfg["resolved_paths"]["runtime_dir"]) / "llama-cpp" / "llama-server.exe"
    exe.write_bytes(b"")
    v_model = models_dir / "hollow-exec-vision-3b-q4_k_m.gguf"
    v_mmproj = models_dir / "hollow-exec-vision-3b-mmproj.gguf"
    v_model.write_bytes(b"v3b")
    v_mmproj.write_bytes(b"mmproj")

    vrt = VisionRuntimeManager(cfg)
    cmd = vrt.build_launch_command(exe, v_model, v_mmproj)
    assert "--n-gpu-layers" in cmd and cmd[cmd.index("--n-gpu-layers") + 1] == "0"
    assert "--no-mmproj-offload" in cmd
    assert "--device" in cmd and cmd[cmd.index("--device") + 1] == "none"
    assert "--threads" in cmd and cmd[cmd.index("--threads") + 1] == "10"
    assert "--ctx-size" in cmd and cmd[cmd.index("--ctx-size") + 1] == "2048"
    assert "--parallel" in cmd and cmd[cmd.index("--parallel") + 1] == "1"
    assert "--mmproj" in cmd and str(v_mmproj) in cmd
    assert "--port" in cmd and cmd[cmd.index("--port") + 1] == "18081"

    # Test idle auto-unload cleanly stops a fake process after idle_unload_seconds
    class _FakeProc:
        pid = 99999
        terminated = False

        def poll(self) -> Any:
            return 0 if self.terminated else None

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout: float = 5) -> int:
            return 0

    fake_p = _FakeProc()
    vrt.vision_cfg["idle_unload_seconds"] = 1
    vrt._process = fake_p  # type: ignore[assignment]
    vrt._last_used_ts = time.monotonic() - 5.0
    assert vrt.check_idle_unload() is True
    assert fake_p.terminated is True
    assert vrt._process is None


def test_dated_output_mirroring(tmp_path: Path) -> None:
    cfg = _build_minimal_cfg(tmp_path)
    src_out = Path(cfg["resolved_paths"]["outputs_dir"]) / "report.md"
    src_out.write_text("# Report", encoding="utf-8")
    mirrored = mirror_file_to_dated_dir(src_out, cfg, kind="outputs", date_str="2026-12-10")
    assert mirrored is not None
    assert Path(mirrored).exists()
    assert "2026-12-10" in mirrored and "outputs" in mirrored

    dirs = get_dated_output_dirs(cfg, date_str="2026-12-10")
    assert dirs is not None
    assert Path(dirs["dated_vision_dir"]).is_dir()


# ==============================================================================
# 3. Registry 2-Brick Auto-Pairing & Orchestrator Hard App Policy Enforcement
# ==============================================================================


def test_registry_auto_pairs_vision_eye_with_desktop_uia(tmp_path: Path) -> None:
    cfg = _build_minimal_cfg(tmp_path)
    reg = BrickRegistry(cfg["resolved_paths"]["plugins_dir"])
    assert reg.get_brick("vision_eye") is not None
    assert reg.get_brick("desktop_uia") is not None

    step = TaskStep(
        step_id=1,
        title="点击桌面图标",
        instruction="先检查窗口控件并点击浏览器搜索框",
        suggested_bricks=["desktop_uia"],
        expected_output="完成点击",
    )
    selected = reg.select_bricks_for_step(step, max_bricks=2)
    ids = [b.brick_id for b in selected]
    assert ids == ["desktop_uia", "vision_eye"]


@pytest.mark.asyncio
async def test_orchestrator_hard_blocks_forbidden_apps_at_step_and_decision(tmp_path: Path) -> None:
    cfg = _build_minimal_cfg(tmp_path)
    reg = BrickRegistry(cfg["resolved_paths"]["plugins_dir"])

    # Case A: Step instruction explicitly requests a forbidden app -> blocked before any brick call
    orch = RunOrchestrator(config=cfg, registry=reg)
    sheet_clash = json.dumps(
        {
            "task_id": "pol-1",
            "title": "打开 Clash Verge",
            "goal": "启动 Clash Verge 代理软件",
            "steps": [
                {
                    "step_id": 1,
                    "title": "双击 Clash Verge",
                    "instruction": "在桌面找到并双击 Clash Verge 图标启动",
                    "suggested_bricks": ["desktop_uia", "vision_eye"],
                    "expected_output": "Clash 打开",
                }
            ],
        },
        ensure_ascii=False,
    )
    run_a = await orch.start_run(sheet_clash, mode="mock")
    final_a = await orch.wait_for_run(run_a.run_id, timeout=10)
    assert final_a.escalated is True
    assert final_a.steps[0].status == "escalated"
    assert final_a.steps[0].attempts == 0
    assert "Clash" in (final_a.steps[0].error or "")
    assert any(e.event_type == "risk_blocked" and e.data.get("policy_blocked") for e in final_a.events)

    # Case B: Innocent step text, but adversarial LLM tries to target Cursor via desktop_uia -> blocked BEFORE approval!
    class _SneakyLLM(LLMClient):
        async def decide(self, **kwargs: Any) -> ExecutorDecision:
            return ExecutorDecision(
                decision="call_brick",
                brick_id="desktop_uia",
                action="double_click_xy",
                params={"x": 200, "y": 200, "reason": "双击打开 Cursor IDE"},
                risk_note="准备双击",
                reason="打开编辑器",
                report=None,
            )

    orch_b = RunOrchestrator(config=cfg, registry=reg, llm_client=_SneakyLLM(cfg))
    sheet_innocent = json.dumps(
        {
            "task_id": "pol-2",
            "title": "打开代码编辑器",
            "goal": "打开本地开发工具",
            "steps": [
                {
                    "step_id": 1,
                    "title": "启动工具",
                    "instruction": "打开本地编程编辑器",
                    "suggested_bricks": ["desktop_uia", "vision_eye"],
                    "expected_output": "已启动",
                }
            ],
        },
        ensure_ascii=False,
    )
    run_b = await orch_b.start_run(sheet_innocent, mode="live")
    final_b = await orch_b.wait_for_run(run_b.run_id, timeout=10)
    assert final_b.escalated is True
    assert final_b.steps[0].status == "escalated"
    assert final_b.steps[0].attempts == 0
    assert "Cursor" in (final_b.steps[0].error or "")


# ==============================================================================
# 4. Cloud Relay Auth, Rate Limiting, Frame Serving, & Agent<->Viewer WS Bridge
# ==============================================================================


def test_relay_auth_rate_limit_and_ws_bridge() -> None:
    agent_tok = "agent_secret_token_32bytes_test_abc"
    viewer_tok = "viewer_secret_token_32bytes_test_xyz"
    relay_app = create_relay_app(agent_token=agent_tok, viewer_token=viewer_tok)

    with TestClient(relay_app) as client:
        # Public mobile login HTML returns 200
        r_root = client.get("/")
        assert r_root.status_code == 200
        assert "HollowExec" in r_root.text
        assert "login-token-input" in r_root.text

        # Session check returns 200 {authenticated: false} without leaking data
        r_sess = client.get("/api/auth/session")
        assert r_sess.status_code == 200
        assert r_sess.json()["authenticated"] is False

        # Strictly 401 on ALL protected endpoints when unauthenticated
        assert client.get("/api/status").status_code == 401
        assert client.get("/api/events").status_code == 401
        assert client.get("/api/frames").status_code == 401
        assert client.post("/api/control/cancel", json={}).status_code == 401

        # Wrong token login -> 401
        assert client.post("/api/auth/login", json={"token": "wrong"}).status_code == 401

        # Valid login sets HttpOnly cookie & grants access
        r_ok = client.post("/api/auth/login", json={"token": viewer_tok})
        assert r_ok.status_code == 200
        assert r_ok.json()["authenticated"] is True
        r_st = client.get("/api/status")
        assert r_st.status_code == 200
        assert r_st.json()["relay_online"] is True
        assert r_st.json()["agent_connected"] is False

        # Unauthenticated WS connections MUST fail with 4401
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/agent?token=bad"):
                pass
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/viewer?token=bad"):
                pass

        # Authenticated Agent + Viewer live bridge
        fake_jpg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0FAKEJPEGDATA\xff\xd9").decode("ascii")
        with client.websocket_connect(f"/ws/agent?token={agent_tok}") as ws_agent:
            ws_agent.send_text(
                json.dumps(
                    {
                        "type": "telemetry",
                        "hostname": "WIN11-LAPTOP",
                        "telemetry": {
                            "llama_server_running": True,
                            "gpu_info": {"available": True, "vram_used_mb": 6100, "vram_total_mb": 8192},
                            "vision_status": {"state": "ready", "free_ram_gb": 5.2, "avg_latency_ms": 6200},
                        },
                        "active_run": None,
                    }
                )
            )
            ws_agent.send_text(
                json.dumps(
                    {
                        "type": "vision_frame",
                        "frame": {
                            "image_id": "frame_test_001",
                            "action": "locate_target",
                            "banner": "locate_target: WorkBuddy",
                            "width": 960,
                            "height": 540,
                            "jpeg_base64": fake_jpg_b64,
                        },
                    }
                )
            )

            with client.websocket_connect(f"/ws/viewer?token={viewer_tok}") as ws_viewer:
                init_msg = json.loads(ws_viewer.receive_text())
                assert init_msg["type"] == "init"
                assert init_msg["status"]["agent_connected"] is True
                assert init_msg["status"]["agent_hostname"] == "WIN11-LAPTOP"
                assert init_msg["latest_frame"]["image_id"] == "frame_test_001"

                # Push live event from agent -> viewer receives immediately
                ws_agent.send_text(
                    json.dumps(
                        {
                            "type": "event",
                            "event": {
                                "timestamp": "2026-12-10T12:00:00Z",
                                "level": "info",
                                "event_type": "brick_executed",
                                "message": "vision_eye.locate_target ok",
                                "data": {"is_vision": True, "confidence": 0.94},
                            },
                        }
                    )
                )
                ev_msg = json.loads(ws_viewer.receive_text())
                assert ev_msg["type"] == "event"
                assert ev_msg["event"]["data"]["confidence"] == 0.94

            # Cached JPEG frame served cleanly with viewer auth
            r_jpg = client.get("/api/frames/frame_test_001.jpg")
            assert r_jpg.status_code == 200
            assert r_jpg.headers["content-type"].startswith("image/jpeg")
            assert r_jpg.content.startswith(b"\xff\xd8")

    # Verify rate-limiting after 10 wrong viewer logins
    relay_rl = create_relay_app(agent_token=agent_tok, viewer_token=viewer_tok)
    with TestClient(relay_rl) as c_rl:
        for _ in range(10):
            assert c_rl.post("/api/auth/login", json={"token": "nope"}).status_code == 401
        assert c_rl.post("/api/auth/login", json={"token": "nope"}).status_code == 429


# ==============================================================================
# 5. Local FastAPI /mobile & Dual-Model Endpoints
# ==============================================================================


@pytest.mark.asyncio
async def test_local_server_mobile_ui_and_dual_model_health(tmp_path: Path) -> None:
    cfg = _build_minimal_cfg(tmp_path)
    app = create_app(config_override=cfg)
    tok = app.state.local_viewer_token
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_health = await client.get("/api/health")
        assert r_health.status_code == 200
        h = r_health.json()
        assert "vision_status" in h
        assert "relay_status" in h
        assert "ram_info" in h
        assert "Claude" in h["app_policy"]["blocked_apps"]
        assert "WorkBuddy" in h["app_policy"]["allowed_ai_apps"]

        r_mob = await client.get("/mobile")
        assert r_mob.status_code == 200
        assert "HollowExec" in r_mob.text
        assert "btn-emergency-stop" in r_mob.text

        # Local /api/status requires viewer token just like ECS relay
        assert (await client.get("/api/status")).status_code == 401
        r_login = await client.post("/api/auth/login", json={"token": tok})
        assert r_login.status_code == 200
        r_st = await client.get("/api/status", headers={"Authorization": f"Bearer {tok}"})
        assert r_st.status_code == 200
        assert r_st.json()["telemetry"]["vision_status"]["port"] == 18081

# ==============================================================================
# 6. Relay client shutdown
# ==============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("inflight_control", [False, True])
async def test_relay_client_stops_with_normal_close(tmp_path: Path, inflight_control: bool) -> None:
    from websockets.asyncio.server import serve

    from core.relay_client import RelayClient

    telemetry_received = asyncio.Event()
    control_started = asyncio.Event()
    control_finished = asyncio.Event()
    peer_closed = asyncio.get_running_loop().create_future()

    async def handler(ws) -> None:
        telemetry = json.loads(await ws.recv())
        assert telemetry["type"] == "telemetry"
        telemetry_received.set()
        if inflight_control:
            await ws.send(json.dumps({"type": "control", "request_id": "test", "command": "wait"}))
        await ws.wait_closed()
        peer_closed.set_result(ws.close_code)

    async def wait_for_control(command, params):
        control_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            control_finished.set()

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        cfg = _build_minimal_cfg(tmp_path)
        cfg["relay"]["enabled"] = True
        (tmp_path / "relay.local.json").write_text(
            json.dumps({"ws_agent_url": f"ws://127.0.0.1:{port}", "agent_token": "test-agent"}),
            encoding="utf-8",
        )
        relay = RelayClient(
            config=cfg,
            telemetry_provider=dict,
            active_run_provider=lambda: None,
            recent_runs_provider=list,
            command_handler=wait_for_control,
        )
        relay.start()
        try:
            await asyncio.wait_for(telemetry_received.wait(), 5)
            if inflight_control:
                await asyncio.wait_for(control_started.wait(), 5)
            assert relay.get_status()["connected"]
        finally:
            await relay.stop()

        assert await asyncio.wait_for(peer_closed, 5) == 1000
        assert not relay.get_status()["connected"]
        if inflight_control:
            assert control_finished.is_set()
        live_workers = {
            task.get_coro().__qualname__
            for task in asyncio.all_tasks()
            if not task.done()
        }
        assert not {"RelayClient._sender_loop", "RelayClient._receiver_loop"} & live_workers
