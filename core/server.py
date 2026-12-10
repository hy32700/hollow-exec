"""FastAPI local backend and static workbench server for HollowExec."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from core.config import build_brick_context, load_config
from core.llm_client import LLMClient
from core.orchestrator import RunOrchestrator
from core.registry import BrickRegistry
from core.runtime_manager import RuntimeManager
from core.schemas import ApproveRequest, CreateRunRequest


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


def create_app(
    config_path: Optional[Path | str] = None,
    *,
    config_override: Optional[dict[str, Any]] = None,
    llm_client: Optional[LLMClient] = None,
) -> FastAPI:
    """Create a configured HollowExec FastAPI application."""
    config = config_override if config_override is not None else load_config(config_path)
    rp = config["resolved_paths"]

    registry = BrickRegistry(rp["plugins_dir"])
    runtime_manager = RuntimeManager(config)
    orchestrator = RunOrchestrator(config=config, registry=registry, llm_client=llm_client)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        runtime_manager.stop()

    app = FastAPI(
        title="HollowExec Local Engine",
        version=str(config.get("project", {}).get("version", "0.1.0")),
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
    app.state.orchestrator = orchestrator

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return {
            "status": "ok",
            "llama_server_running": runtime_manager.is_running(),
            "model_path": runtime_manager.configured_model_path_str,
            "backend_mode": str((config.get("llm") or {}).get("backend_mode", "llama_cpp")),
            "gpu_info": runtime_manager.get_gpu_info(),
            "bricks_count": len(registry.all_bricks()),
        }

    @app.get("/api/bricks")
    def api_bricks() -> dict[str, Any]:
        context = build_brick_context(config)
        return {"bricks": registry.list_bricks_with_health(context)}

    @app.post("/api/bricks/reload")
    def api_bricks_reload() -> dict[str, Any]:
        registry.reload()
        context = build_brick_context(config)
        bricks = registry.list_bricks_with_health(context)
        return {"ok": True, "bricks_count": len(bricks), "bricks": bricks}

    @app.get("/api/prompts/cloud-brain")
    def api_prompt_cloud_brain() -> dict[str, str]:
        context = build_brick_context(config)
        prompt = _render_cloud_brain_prompt(Path(rp["prompts_dir"]), registry, context)
        return {"prompt": prompt}

    @app.get("/api/prompts/plugin-builder")
    def api_prompt_plugin_builder() -> dict[str, str]:
        context = build_brick_context(config)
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

    # Serve static files from web/ dynamically at / without intercepting /api/*
    web_dir = Path(rp["web_dir"]).resolve()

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
        if asset_path.startswith("api/") or asset_path == "api":
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = (web_dir / asset_path).resolve()
        try:
            candidate.relative_to(web_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Forbidden path") from exc
        if candidate.is_file():
            return FileResponse(candidate)
        # SPA fallback to index.html if present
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
