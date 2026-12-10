"""FastAPI local backend, dual-model runtime, reverse relay client, and workbench server for HollowExec v0.2."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import socket
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from core.app_policy import ALLOWED_AI_APPS, FORBIDDEN_APPS
from core.config import build_brick_context, load_config
from core.llm_client import LLMClient
from core.orchestrator import RunOrchestrator
from core.registry import BrickRegistry
from core.relay_client import RelayClient, load_relay_local_config
from core.runtime_manager import RuntimeManager, VisionRuntimeManager, get_system_ram_info
from core.schemas import ApproveRequest, CreateRunRequest, RunEvent, RunState, utc_now_iso

LOCAL_VIEWER_COOKIE = "hollow_viewer_token"


class _MobileLoginRequest(BaseModel):
    token: str


def _render_cloud_brain_prompt(prompts_dir: Path, registry: BrickRegistry, context: dict[str, Any]) -> str:
    template_path = prompts_dir / "cloud_brain_prompt.md"
    catalog = registry.format_bricks_catalog_for_cloud_brain(context)
    workspace_dir = context.get("workspace_dir", "E:\\local ai\\hollow-exec\\workspace")
    dropoff_dir = context.get("dropoff_dir", "E:\\local ai\\hollow-exec\\workspace\\dropoff")
    outputs_dir = context.get("outputs_dir", "E:\\local ai\\hollow-exec\\workspace\\outputs")

    if template_path.exists():
        template = template_path.read_text(encoding="utf-8")
        return (
            template.replace("{{INSTALLED_BRICKS_CATALOG}}", catalog)
            .replace("{{WORKSPACE_DIR}}", str(workspace_dir))
            .replace("{{DROPOFF_DIR}}", str(dropoff_dir))
            .replace("{{OUTPUTS_DIR}}", str(outputs_dir))
        )

    return f"# HollowExec 云端大脑系统提示词\n\n## 当前已安装积木清单\n\n{catalog}\n"


def _render_plugin_builder_prompt(prompts_dir: Path, context: dict[str, Any]) -> str:
    template_path = prompts_dir / "plugin_builder_prompt.md"
    plugins_dir = context.get("plugins_dir", "E:\\local ai\\hollow-exec\\plugins")
    runtime_dir = context.get("runtime_dir", "E:\\local ai\\hollow-exec\\runtime")
    workspace_dir = context.get("workspace_dir", "E:\\local ai\\hollow-exec\\workspace")

    if template_path.exists():
        template = template_path.read_text(encoding="utf-8")
        return (
            template.replace("{{PLUGINS_DIR}}", str(plugins_dir))
            .replace("{{RUNTIME_DIR}}", str(runtime_dir))
            .replace("{{WORKSPACE_DIR}}", str(workspace_dir))
        )

    return "# HollowExec 新软件积木打包提示词\n\n请按 manifest.json + adapter.py 协议生成积木。\n"


def _resolve_local_viewer_token(config: dict[str, Any]) -> str:
    env_tok = os.environ.get("HOLLOW_LOCAL_VIEWER_TOKEN", "").strip()
    if env_tok:
        return env_tok
    local_cfg = load_relay_local_config(config)
    if local_cfg and str(local_cfg.get("viewer_token") or "").strip():
        return str(local_cfg["viewer_token"]).strip()
    return "hollow-local"


def _extract_request_viewer_token(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    hdr = request.headers.get("x-viewer-token")
    if hdr:
        return hdr.strip()
    cookie_val = request.cookies.get(LOCAL_VIEWER_COOKIE)
    if cookie_val:
        return cookie_val.strip()
    return ""


def _extract_ws_viewer_token(ws: WebSocket) -> str:
    auth = ws.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    hdr = ws.headers.get("x-viewer-token")
    if hdr:
        return hdr.strip()
    q_tok = ws.query_params.get("token")
    if q_tok:
        return q_tok.strip()
    c_tok = ws.cookies.get(LOCAL_VIEWER_COOKIE)
    if c_tok:
        return c_tok.strip()
    return ""


def create_app(
    config_path: Optional[Path | str] = None,
    *,
    config_override: Optional[dict[str, Any]] = None,
    llm_client: Optional[LLMClient] = None,
) -> FastAPI:
    """Create a configured HollowExec FastAPI application with dual-model runtime and relay client."""
    config = config_override if config_override is not None else load_config(config_path)
    rp = config["resolved_paths"]

    registry = BrickRegistry(rp["plugins_dir"])
    runtime_manager = RuntimeManager(config)
    vision_runtime_manager = VisionRuntimeManager(config)
    orchestrator = RunOrchestrator(
        config=config,
        registry=registry,
        llm_client=llm_client,
        vision_runtime_manager=vision_runtime_manager,
    )

    local_viewer_token = _resolve_local_viewer_token(config)
    local_events_ring: deque[dict[str, Any]] = deque(maxlen=200)
    local_viewers: set[WebSocket] = set()
    event_loop_ref: dict[str, Optional[asyncio.AbstractEventLoop]] = {"loop": None}
    hostname = socket.gethostname()

    def _build_telemetry() -> dict[str, Any]:
        return {
            "status": "ok",
            "llama_server_running": runtime_manager.is_running(),
            "model_path": runtime_manager.configured_model_path_str,
            "backend_mode": str((config.get("llm") or {}).get("backend_mode", "llama_cpp")),
            "gpu_info": runtime_manager.get_gpu_info(),
            "vision_status": vision_runtime_manager.get_status(),
            "ram_info": get_system_ram_info(
                min_free_ram_gb=float((config.get("vision_llm") or {}).get("min_free_ram_gb", 2.0))
            ),
            "bricks_count": len(registry.all_bricks()),
        }

    def _active_run_dict() -> Optional[dict[str, Any]]:
        r = orchestrator.get_active_run()
        return r.model_dump() if r else None

    def _capture_snapshot_sync(label: str = "手机手动看一眼屏幕") -> dict[str, Any]:
        from plugins.vision_eye.adapter import capture_diagnostic_snapshot

        ctx = build_brick_context(
            config,
            run_id=(orchestrator.get_active_run().run_id if orchestrator.get_active_run() else "manual"),
            vision_runtime_manager=vision_runtime_manager,
            on_vision_frame=orchestrator.record_vision_frame,
        )
        return capture_diagnostic_snapshot(ctx, label=label)

    async def _handle_control_command(command: str, params: dict[str, Any]) -> dict[str, Any]:
        if command in ("approve", "reject"):
            run_id = str(params.get("run_id") or "")
            if not run_id:
                active = orchestrator.get_active_run()
                run_id = active.run_id if active else ""
            if not run_id:
                return {"ok": False, "error": "当前没有等待审批的运行记录。"}
            approved = bool(params.get("approved", command == "approve"))
            if command == "reject":
                approved = False
            comment = params.get("comment")
            try:
                run = orchestrator.approve(run_id, approved=approved, comment=comment)
                return {"ok": True, "run_id": run.run_id, "approved": approved, "status": run.status}
            except (KeyError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}

        if command == "cancel":
            run_id = str(params.get("run_id") or "")
            if not run_id:
                active = orchestrator.get_active_run()
                run_id = active.run_id if active else ""
            if not run_id:
                return {"ok": False, "error": "当前没有运行中的任务可急停。"}
            try:
                run = orchestrator.cancel(run_id)
                return {"ok": True, "run_id": run.run_id, "status": run.status}
            except KeyError as exc:
                return {"ok": False, "error": str(exc)}

        if command == "start_run":
            raw_input = str(params.get("raw_input") or "")
            mode = params.get("mode")
            try:
                run = await orchestrator.start_run(raw_input, mode=mode)
                return {"ok": True, "run_id": run.run_id, "status": run.status}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

        if command == "snapshot_now":
            label = str(params.get("label") or "手动看一眼屏幕")
            frame = await asyncio.to_thread(_capture_snapshot_sync, label)
            return {
                "ok": True,
                "image_id": frame["image_id"],
                "width": frame["width"],
                "height": frame["height"],
                "latency_ms": frame.get("latency_ms", 0),
            }

        return {"ok": False, "error": f"不支持的控制指令：{command}"}

    relay_client = RelayClient(
        config=config,
        telemetry_provider=_build_telemetry,
        active_run_provider=_active_run_dict,
        recent_runs_provider=orchestrator.list_runs,
        command_handler=_handle_control_command,
    )

    def _schedule_local_ws_broadcast(payload: dict[str, Any]) -> None:
        loop = event_loop_ref["loop"]
        if loop is None or loop.is_closed() or not local_viewers:
            return
        msg = json.dumps(payload, ensure_ascii=False)

        async def _send_all() -> None:
            dead: list[WebSocket] = []
            for ws in list(local_viewers):
                try:
                    await ws.send_text(msg)
                except Exception:  # noqa: BLE001
                    dead.append(ws)
            for ws in dead:
                local_viewers.discard(ws)

        try:
            loop.call_soon_threadsafe(lambda: asyncio.create_task(_send_all()))
        except RuntimeError:
            pass

    def _on_run_event(run: RunState, evt: RunEvent) -> None:
        enriched = {**evt.model_dump(), "run_id": run.run_id, "task_title": run.task_sheet.title}
        local_events_ring.append(enriched)
        relay_client.push_run_event(run, evt)
        _schedule_local_ws_broadcast({"type": "event", "event": enriched, "active_run": run.model_dump()})

    def _on_vision_frame(frame_info: dict[str, Any]) -> None:
        relay_client.push_vision_frame(frame_info)
        meta_only = {k: v for k, v in frame_info.items() if k != "jpeg_base64"}
        _schedule_local_ws_broadcast(
            {
                "type": "vision_frame",
                "frame": meta_only,
                "jpeg_base64": frame_info.get("jpeg_base64"),
                "recent_frames": orchestrator.get_recent_vision_frames(include_base64=False),
            }
        )

    orchestrator.add_event_listener(_on_run_event)
    orchestrator.add_vision_frame_listener(_on_vision_frame)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        event_loop_ref["loop"] = asyncio.get_running_loop()
        relay_client.start()
        yield
        await relay_client.stop()
        vision_runtime_manager.stop()
        runtime_manager.stop()

    app = FastAPI(
        title="HollowExec Local Engine",
        version=str(config.get("project", {}).get("version", "0.2.0")),
        lifespan=lifespan,
    )

    cors_origins = (config.get("server") or {}).get("cors_origins") or ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Expose internals on app.state for tests & debugging
    app.state.config = config
    app.state.registry = registry
    app.state.runtime_manager = runtime_manager
    app.state.vision_runtime_manager = vision_runtime_manager
    app.state.orchestrator = orchestrator
    app.state.relay_client = relay_client
    app.state.local_viewer_token = local_viewer_token

    def _verify_local_viewer(tok: str) -> bool:
        if not tok:
            return False
        return hmac.compare_digest(tok, app.state.local_viewer_token)

    def _require_local_viewer(request: Request) -> None:
        tok = _extract_request_viewer_token(request)
        if not _verify_local_viewer(tok):
            raise HTTPException(status_code=401, detail="未鉴权访问：请先输入监控口令。")

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        tel = _build_telemetry()
        tel["relay_status"] = relay_client.get_status()
        tel["app_policy"] = {
            "enforce": bool((config.get("app_policy") or {}).get("enforce", True)),
            "blocked_apps": list(FORBIDDEN_APPS.keys()),
            "allowed_ai_apps": list(ALLOWED_AI_APPS.keys()),
        }
        return tel

    @app.get("/api/bricks")
    def api_bricks() -> dict[str, Any]:
        context = build_brick_context(config, vision_runtime_manager=vision_runtime_manager)
        return {"bricks": registry.list_bricks_with_health(context)}

    @app.post("/api/bricks/reload")
    def api_bricks_reload() -> dict[str, Any]:
        registry.reload()
        context = build_brick_context(config, vision_runtime_manager=vision_runtime_manager)
        bricks = registry.list_bricks_with_health(context)
        return {"ok": True, "bricks_count": len(bricks), "bricks": bricks}

    @app.get("/api/prompts/cloud-brain")
    def api_prompt_cloud_brain() -> dict[str, str]:
        context = build_brick_context(config, vision_runtime_manager=vision_runtime_manager)
        prompt = _render_cloud_brain_prompt(Path(rp["prompts_dir"]), registry, context)
        return {"prompt": prompt}

    @app.get("/api/prompts/plugin-builder")
    def api_prompt_plugin_builder() -> dict[str, str]:
        context = build_brick_context(config, vision_runtime_manager=vision_runtime_manager)
        prompt = _render_plugin_builder_prompt(Path(rp["prompts_dir"]), context)
        return {"prompt": prompt}

    @app.post("/api/runs")
    async def api_create_run(req: CreateRunRequest) -> dict[str, Any]:
        try:
            run = await orchestrator.start_run(req.raw_input, mode=req.mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "run_id": run.run_id,
            "task_sheet": run.task_sheet.model_dump(),
        }

    @app.get("/api/runs")
    def api_list_runs() -> dict[str, Any]:
        return {"runs": orchestrator.list_runs()}

    @app.get("/api/runs/{run_id}")
    def api_get_run(run_id: str) -> dict[str, Any]:
        run = orchestrator.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail=f"未找到运行记录：{run_id}")
        return run.model_dump()

    @app.post("/api/runs/{run_id}/approve")
    def api_approve_run(run_id: str, req: ApproveRequest) -> dict[str, Any]:
        try:
            run = orchestrator.approve(run_id, approved=req.approved, comment=req.comment)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "ok": True,
            "run_id": run.run_id,
            "approved": req.approved,
            "status": run.status,
        }

    @app.post("/api/runs/{run_id}/cancel")
    def api_cancel_run(run_id: str) -> dict[str, Any]:
        try:
            run = orchestrator.cancel(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "ok": True,
            "run_id": run.run_id,
            "status": run.status,
        }

    @app.get("/api/benchmarks")
    def api_benchmarks() -> dict[str, Any]:
        bench_path = Path(rp["benchmark_results"])
        if not bench_path.exists():
            return {"available": False}
        try:
            data = json.loads(bench_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("available", True)
                return data
            return {"available": True, "data": data}
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "error": f"读取评测结果失败：{exc}"}

    @app.post("/api/runtime/start")
    def api_runtime_start() -> dict[str, Any]:
        return runtime_manager.start()

    @app.post("/api/runtime/stop")
    def api_runtime_stop() -> dict[str, Any]:
        return runtime_manager.stop()

    # CPU 3B Vision Runtime control endpoints
    @app.get("/api/runtime/vision/status")
    def api_vision_status() -> dict[str, Any]:
        return vision_runtime_manager.get_status()

    @app.post("/api/runtime/vision/start")
    def api_vision_start() -> dict[str, Any]:
        return vision_runtime_manager.start(wait_ready=False)

    @app.post("/api/runtime/vision/stop")
    def api_vision_stop() -> dict[str, Any]:
        return vision_runtime_manager.stop()

    @app.post("/api/vision/snapshot")
    async def api_vision_snapshot() -> dict[str, Any]:
        return await _handle_control_command("snapshot_now", {"label": "本地手动截屏"})

    # ================= Relay-Compatible Authenticated Mobile Endpoints (served on /mobile too) =================
    @app.get("/api/auth/session")
    def api_auth_session(request: Request) -> dict[str, Any]:
        tok = _extract_request_viewer_token(request)
        return {"authenticated": _verify_local_viewer(tok), "relay_online": True, "local_mode": True}

    @app.post("/api/auth/login")
    def api_auth_login(req: _MobileLoginRequest, response: Response) -> dict[str, Any]:
        if not _verify_local_viewer(req.token.strip()):
            raise HTTPException(status_code=401, detail="监控口令错误。")
        response.set_cookie(
            key=LOCAL_VIEWER_COOKIE,
            value=req.token.strip(),
            httponly=True,
            samesite="lax",
            max_age=7 * 24 * 3600,
        )
        return {"ok": True, "authenticated": True}

    @app.post("/api/auth/logout")
    def api_auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(LOCAL_VIEWER_COOKIE)
        return {"ok": True}

    @app.get("/api/status")
    def api_mobile_status(request: Request) -> dict[str, Any]:
        _require_local_viewer(request)
        return {
            "relay_online": True,
            "local_mode": True,
            "agent_connected": True,
            "agent_hostname": hostname,
            "agent_last_seen": utc_now_iso(),
            "telemetry": _build_telemetry(),
            "active_run": _active_run_dict(),
            "recent_runs": orchestrator.list_runs()[:15],
            "recent_events_count": len(local_events_ring),
            "recent_frames": orchestrator.get_recent_vision_frames(include_base64=False),
            "server_time": utc_now_iso(),
        }

    @app.get("/api/events")
    def api_mobile_events(request: Request, limit: int = 200) -> dict[str, Any]:
        _require_local_viewer(request)
        cap = max(1, min(int(limit), 200))
        items = list(local_events_ring)[-cap:]
        return {"events": items, "count": len(items)}

    @app.get("/api/frames")
    def api_mobile_frames(request: Request) -> dict[str, Any]:
        _require_local_viewer(request)
        return {"frames": orchestrator.get_recent_vision_frames(include_base64=False)}

    @app.get("/api/frames/{image_id}.jpg")
    def api_mobile_frame_jpg(image_id: str, request: Request) -> Response:
        _require_local_viewer(request)
        frame = orchestrator.get_vision_frame(image_id)
        if frame and frame.get("jpeg_base64"):
            return Response(
                content=base64.b64decode(str(frame["jpeg_base64"])),
                media_type="image/jpeg",
                headers={"Cache-Control": "no-store"},
            )
        vision_dir = Path(rp.get("vision_logs_dir") or (Path(rp["logs_dir"]) / "vision")).resolve()
        candidate = (vision_dir / f"{Path(image_id).name}.jpg").resolve()
        try:
            candidate.relative_to(vision_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Forbidden path") from exc
        if candidate.is_file():
            return FileResponse(candidate, media_type="image/jpeg")
        raise HTTPException(status_code=404, detail=f"未找到标注截图：{image_id}")

    @app.post("/api/control/{command}")
    async def api_mobile_control(command: str, request: Request) -> dict[str, Any]:
        _require_local_viewer(request)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                body = {}
        except Exception:  # noqa: BLE001
            body = {}
        return await _handle_control_command(command, body)

    @app.websocket("/ws/viewer")
    async def ws_local_viewer(websocket: WebSocket) -> None:
        tok = _extract_ws_viewer_token(websocket)
        if not _verify_local_viewer(tok):
            await websocket.close(code=4401, reason="Unauthorized viewer token")
            return
        await websocket.accept()
        local_viewers.add(websocket)
        try:
            frames = orchestrator.get_recent_vision_frames(include_base64=True)
            latest = frames[0] if frames else None
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "init",
                        "status": {
                            "relay_online": True,
                            "local_mode": True,
                            "agent_connected": True,
                            "agent_hostname": hostname,
                            "agent_last_seen": utc_now_iso(),
                            "telemetry": _build_telemetry(),
                            "active_run": _active_run_dict(),
                            "recent_runs": orchestrator.list_runs()[:15],
                            "recent_events_count": len(local_events_ring),
                            "recent_frames": orchestrator.get_recent_vision_frames(include_base64=False),
                        },
                        "events": list(local_events_ring),
                        "latest_frame": latest,
                    },
                    ensure_ascii=False,
                )
            )
            while True:
                raw_txt = await websocket.receive_text()
                try:
                    msg = json.loads(raw_txt)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") == "ping":
                    await websocket.send_text(json.dumps({"type": "pong", "ts": utc_now_iso()}))
                elif msg.get("type") == "control":
                    cmd = str(msg.get("command") or "")
                    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                    res = await _handle_control_command(cmd, params)
                    await websocket.send_text(
                        json.dumps({"type": "control_result", "command": cmd, "result": res}, ensure_ascii=False)
                    )
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            local_viewers.discard(websocket)

    # Serve static files from web/ dynamically at / and /mobile without intercepting /api/*
    web_dir = Path(rp["web_dir"]).resolve()
    project_root = Path(config["project"]["root_dir"]).resolve()

    @app.get("/mobile", include_in_schema=False)
    def serve_mobile() -> Any:
        for candidate in (web_dir / "mobile.html", project_root / "relay" / "mobile_ui" / "index.html"):
            if candidate.exists() and candidate.is_file():
                return FileResponse(candidate, media_type="text/html; charset=utf-8")
        raise HTTPException(status_code=404, detail="Mobile UI (web/mobile.html) not found")

    @app.get("/", include_in_schema=False)
    def serve_index() -> Any:
        index_file = web_dir / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return JSONResponse(
            {
                "service": "HollowExec",
                "status": "running",
                "message": "Web UI (web/index.html) 尚未就绪，后端 API 已可访问：/api/health",
            }
        )

    @app.get("/{asset_path:path}", include_in_schema=False)
    def serve_web_asset(asset_path: str) -> Any:
        if asset_path.startswith("api/") or asset_path == "api" or asset_path.startswith("ws/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = (web_dir / asset_path).resolve()
        try:
            candidate.relative_to(web_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Forbidden path") from exc
        if candidate.is_file():
            return FileResponse(candidate)
        index_file = web_dir / "index.html"
        if index_file.exists() and "." not in Path(asset_path).name:
            return FileResponse(index_file)
        raise HTTPException(status_code=404, detail="Static asset not found")

    return app


app = create_app()


def main() -> None:
    cfg = load_config()
    srv = cfg.get("server") or {}
    uvicorn.run(
        "core.server:app",
        host=str(srv.get("host", "127.0.0.1")),
        port=int(srv.get("port", 8765)),
        reload=False,
    )


if __name__ == "__main__":
    main()
