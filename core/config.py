"""Configuration loader and E: drive environment isolation for HollowExec."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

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
    return raw


def build_brick_context(config: dict[str, Any]) -> dict[str, Any]:
    """Build the standardized context dict passed to brick execute() and health_check()."""
    rp = config["resolved_paths"]
    return {
        "project_root": config["project"]["root_dir"],
        "workspace_dir": rp["workspace_dir"],
        "runtime_dir": rp["runtime_dir"],
        "dropoff_dir": rp["dropoff_dir"],
        "outputs_dir": rp["outputs_dir"],
        "logs_dir": rp["logs_dir"],
        "plugins_dir": rp["plugins_dir"],
        "config": config,
    }
