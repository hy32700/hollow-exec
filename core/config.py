"""Configuration loader and E: drive environment isolation for HollowExec."""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import yaml

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_config(config_path: Path | str | None = None) -> dict[str, Any]:
    """Load config.yaml and normalize resolved paths under the project root."""
    if config_path is None:
        cfg_file = DEFAULT_PROJECT_ROOT / "config.yaml"
    else:
        cfg_file = Path(config_path).resolve()

    if cfg_file.exists():
        with cfg_file.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    else:
        raw = {}

    project_cfg = raw.setdefault("project", {})
    root_dir = Path(project_cfg.get("root_dir") or cfg_file.parent).resolve()
    project_cfg["root_dir"] = str(root_dir)

    paths_cfg = raw.setdefault("paths", {})
    default_rel_paths = {
        "plugins_dir": "plugins",
        "prompts_dir": "prompts",
        "web_dir": "web",
        "models_dir": "models",
        "runtime_dir": "runtime",
        "workspace_dir": "workspace",
        "dropoff_dir": "workspace/dropoff",
        "logs_dir": "workspace/logs",
        "outputs_dir": "workspace/outputs",
        "benchmark_results": "training/benchmark/results.json",
    }
    resolved_paths: dict[str, str] = {}
    for key, default_rel in default_rel_paths.items():
        val = paths_cfg.get(key, default_rel)
        p = Path(val)
        if not p.is_absolute():
            p = (root_dir / p).resolve()
        resolved_paths[key] = str(p)
    raw["resolved_paths"] = resolved_paths

    # Ensure runtime and workspace directories exist on E: drive
    for ensure_key in ("runtime_dir", "workspace_dir", "dropoff_dir", "logs_dir", "outputs_dir", "models_dir"):
        Path(resolved_paths[ensure_key]).mkdir(parents=True, exist_ok=True)

    # Apply E: drive cache environment overrides so C: drive stays clean
    env_overrides = raw.get("env_overrides") or {}
    default_env = {
        "PIP_CACHE_DIR": str(Path(resolved_paths["runtime_dir"]) / "cache" / "pip"),
        "HF_HOME": str(Path(resolved_paths["runtime_dir"]) / "cache" / "hf"),
        "PLAYWRIGHT_BROWSERS_PATH": str(Path(resolved_paths["runtime_dir"]) / "playwright"),
    }
    merged_env = {**default_env, **env_overrides}
    for env_key, env_val in merged_env.items():
        if env_val:
            env_path = Path(env_val)
            if not env_path.is_absolute():
                env_path = (root_dir / env_path).resolve()
            env_path.mkdir(parents=True, exist_ok=True)
            os.environ[env_key] = str(env_path)
    raw["env_overrides"] = {k: os.environ.get(k, str(v)) for k, v in merged_env.items()}

    # Normalize defaults for server / llm / llama_cpp / executor
    raw.setdefault("server", {"host": "127.0.0.1", "port": 8765})
    raw.setdefault(
        "llm",
        {
            "backend_mode": "llama_cpp",
            "base_url": "http://127.0.0.1:8080/v1",
            "api_key": "hollow-exec-local",
            "model_name": "hollow-exec-qwen3-8b",
            "temperature": 0.1,
            "max_tokens": 1024,
            "timeout_seconds": 90,
            "enable_thinking": False,
            "use_json_schema": True,
        },
    )
    raw.setdefault(
        "llama_cpp",
        {
            "binary_dir": "runtime/llama-cpp",
            "executable": "llama-server.exe",
            "model_path": "models/hollow-exec-qwen3-8b-q4_k_m.gguf",
            "host": "127.0.0.1",
            "port": 8080,
            "ctx_size": 4096,
            "n_gpu_layers": 99,
            "parallel": 1,
            "threads": 6,
            "flash_attn": True,
            "extra_args": [],
        },
    )
    raw.setdefault(
        "executor",
        {
            "max_retries_per_step": 2,
            "max_turns_per_step": 5,
            "max_bricks_per_step": 2,
            "default_action_timeout_seconds": 120,
            "enforce_risk_gates": True,
            "approval_timeout_seconds": 0,
        },
    )
    raw.setdefault(
        "dated_outputs",
        {
            "enable_dated_outputs": False,
            "dated_output_root": str(root_dir.parent),
        },
    )
    raw.setdefault(
        "vision_llm",
        {
            "enabled": True,
            "binary_dir": "runtime/llama-cpp",
            "executable": "llama-server.exe",
            "model_path": "models/hollow-exec-vision-3b-q4_k_m.gguf",
            "mmproj_path": "models/hollow-exec-vision-3b-mmproj.gguf",
            "lora_path": "models/hollow-exec-vision-3b-lora.gguf",
            "host": "127.0.0.1",
            "port": 8081,
            "base_url": "http://127.0.0.1:8081/v1",
            "api_key": "hollow-exec-vision-local",
            "model_name": "hollow-exec-vision-3b",
            "n_gpu_layers": 0,
            "no_mmproj_offload": True,
            "device": "none",
            "threads": 10,
            "ctx_size": 2048,
            "parallel": 1,
            "max_image_dim": 960,
            "jpeg_quality": 82,
            "temperature": 0.1,
            "max_tokens": 768,
            "timeout_seconds": 60,
            "startup_timeout_seconds": 45,
            "idle_unload_seconds": 180,
            "min_free_ram_gb": 2.0,
            "extra_args": [],
        },
    )
    raw.setdefault(
        "relay",
        {
            "enabled": False,
            "local_config_file": "relay.local.json",
            "heartbeat_interval_seconds": 3.0,
            "reconnect_initial_seconds": 3.0,
            "reconnect_max_seconds": 30.0,
            "max_cached_screenshots": 10,
        },
    )
    raw.setdefault(
        "app_policy",
        {
            "enforce": True,
            "blocked_apps": ["Claude", "Codex", "Cursor", "Grokbot", "Gemini", "Antigravity", "Clash"],
            "allowed_ai_apps": ["WorkBuddy", "豆包", "MiniMax Code", "Qoder CN"],
        },
    )

    # Ensure vision log subdir exists on E: drive
    vision_logs_dir = (Path(resolved_paths["logs_dir"]) / "vision").resolve()
    vision_logs_dir.mkdir(parents=True, exist_ok=True)
    resolved_paths["vision_logs_dir"] = str(vision_logs_dir)

    return raw


def get_dated_output_dirs(
    config: dict[str, Any],
    *,
    date_str: Optional[str] = None,
    create: bool = True,
) -> Optional[dict[str, str]]:
    """Return dated output directories under `<dated_output_root>/<YYYY-MM-DD>/` when enabled."""
    dated_cfg = config.get("dated_outputs") or {}
    if not dated_cfg.get("enable_dated_outputs", False):
        return None
    root_raw = str(dated_cfg.get("dated_output_root") or "").strip()
    if not root_raw:
        return None
    day = date_str or datetime.now().strftime("%Y-%m-%d")
    base = (Path(root_raw) / day).resolve()
    outputs = base / "outputs"
    vision_snapshots = base / "vision_snapshots"
    if create:
        outputs.mkdir(parents=True, exist_ok=True)
        vision_snapshots.mkdir(parents=True, exist_ok=True)
    return {
        "date": day,
        "dated_base_dir": str(base),
        "dated_outputs_dir": str(outputs),
        "dated_vision_dir": str(vision_snapshots),
    }


def mirror_file_to_dated_dir(
    src_path: Path | str,
    config: dict[str, Any],
    *,
    kind: str = "outputs",
    date_str: Optional[str] = None,
) -> Optional[str]:
    """Copy a generated deliverable or vision snapshot into `<dated_output_root>/<YYYY-MM-DD>/<kind>/`."""
    src = Path(src_path)
    if not src.exists() or not src.is_file():
        return None
    dirs = get_dated_output_dirs(config, date_str=date_str, create=True)
    if not dirs:
        return None
    dest_dir = Path(dirs["dated_vision_dir"] if kind == "vision" else dirs["dated_outputs_dir"])
    dest = dest_dir / src.name
    try:
        if dest.resolve() == src.resolve():
            return str(dest)
        shutil.copy2(src, dest)
        return str(dest)
    except Exception:  # noqa: BLE001
        return None


def build_brick_context(config: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """Build the standardized context dict passed to brick execute() and health_check()."""
    rp = config["resolved_paths"]
    vision_logs_dir = rp.get("vision_logs_dir") or str((Path(rp["logs_dir"]) / "vision").resolve())
    dated = get_dated_output_dirs(config, create=False)
    ctx: dict[str, Any] = {
        "project_root": config["project"]["root_dir"],
        "workspace_dir": rp["workspace_dir"],
        "runtime_dir": rp["runtime_dir"],
        "dropoff_dir": rp["dropoff_dir"],
        "outputs_dir": rp["outputs_dir"],
        "logs_dir": rp["logs_dir"],
        "vision_logs_dir": vision_logs_dir,
        "plugins_dir": rp["plugins_dir"],
        "config": config,
    }
    if dated:
        ctx["dated_base_dir"] = dated["dated_base_dir"]
        ctx["dated_outputs_dir"] = dated["dated_outputs_dir"]
        ctx["dated_vision_dir"] = dated["dated_vision_dir"]
    ctx.update(extra)
    return ctx
