"""Portable llama-server.exe lifecycle manager strictly confined to E:\\local ai\\hollow-exec\\."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Optional

import httpx


class RuntimeManager:
    """Manages portable llama-server.exe subprocess and GPU telemetry without touching C: drive."""

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.root_dir = Path(config["project"]["root_dir"])
        self.llama_cfg = config.get("llama_cpp") or {}
        self.logs_dir = Path(config["resolved_paths"]["logs_dir"])
        self.models_dir = Path(config["resolved_paths"]["models_dir"])
        self._process: Optional[subprocess.Popen[Any]] = None
        self._log_fh: Optional[Any] = None
        self._cached_gpu: Optional[dict[str, Any]] = None
        self._cached_gpu_ts: float = 0.0

    def _resolve_path(self, rel_or_abs: str) -> Path:
        p = Path(rel_or_abs)
        if p.is_absolute():
            return p
        return (self.root_dir / p).resolve()

    def find_llama_server(self) -> Optional[Path]:
        binary_dir = self._resolve_path(str(self.llama_cfg.get("binary_dir", "runtime/llama-cpp")))
        exe_name = str(self.llama_cfg.get("executable", "llama-server.exe"))
        direct = binary_dir / exe_name
        if direct.exists():
            return direct
        if binary_dir.exists():
            for hit in binary_dir.rglob(exe_name):
                if hit.is_file():
                    return hit
        return None

    def find_model_path(self) -> Optional[Path]:
        # 1. Prefer a merged fine-tuned full model dropped inside models/ (excluding *lora*.gguf adapters)
        if self.models_dir.exists():
            merged_preferred = self.models_dir / "hollow-exec-qwen3-8b-q4_k_m.gguf"
            if merged_preferred.exists():
                return merged_preferred
            full_ggufs = [
                p for p in sorted(self.models_dir.glob("*.gguf"))
                if "lora" not in p.name.lower()
            ]
            if full_ggufs:
                return full_ggufs[0]
        # 2. Fall back to configured model_path (e.g. existing E:\AI\models\Qwen3-8B-Q4_K_M.gguf)
        configured = self._resolve_path(
            str(self.llama_cfg.get("model_path", "models/hollow-exec-qwen3-8b-q4_k_m.gguf"))
        )
        if configured.exists():
            return configured
        return None

    def find_lora_path(self, model_path: Optional[Path] = None) -> Optional[Path]:
        """Locate an optional lightweight LoRA GGUF adapter (~80-160MB) to attach via --lora."""
        # Do not attach a LoRA adapter on top of an already-merged hollow-exec full model
        if model_path and "hollow-exec" in model_path.name.lower() and "lora" not in model_path.name.lower():
            return None
        lora_cfg_val = str(self.llama_cfg.get("lora_path", "") or "").strip()
        if lora_cfg_val:
            configured = self._resolve_path(lora_cfg_val)
            if configured.exists() and configured.is_file():
                return configured
        if self.models_dir.exists():
            loras = sorted(self.models_dir.glob("*lora*.gguf"))
            if loras:
                return loras[0]
        return None

    @property
    def configured_model_path_str(self) -> str:
        found = self.find_model_path()
        return str(found) if found else ""

    def health_url(self) -> str:
        host = str(self.llama_cfg.get("host", "127.0.0.1"))
        port = int(self.llama_cfg.get("port", 8080))
        return f"http://{host}:{port}/health"

    def is_running(self) -> bool:
        """Check whether managed subprocess is alive or llama-server responds on its health port."""
        if self._process is not None:
            if self._process.poll() is None:
                return True
            # Process exited
            self._cleanup_log_handle()
            self._process = None

        # Also detect externally launched llama-server on configured host:port
        try:
            with httpx.Client(timeout=0.6) as client:
                r = client.get(self.health_url())
                return r.status_code in (200, 503)
        except Exception:  # noqa: BLE001
            return False

    def get_gpu_info(self) -> dict[str, Any]:
        """Query local NVIDIA GPU telemetry via nvidia-smi (cached 10s)."""
        now = time.monotonic()
        if self._cached_gpu is not None and (now - self._cached_gpu_ts) < 10.0:
            return self._cached_gpu

        info: dict[str, Any] = {
            "available": False,
            "name": "未检测到 NVIDIA GPU",
            "vram_mb": 0,
            "vram_gb": 0.0,
            "vram_total_mb": 0,
            "vram_used_mb": 0,
            "vram_free_mb": 0,
            "driver_version": "",
        }
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used,memory.free,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                first_line = proc.stdout.strip().splitlines()[0]
                parts = [p.strip() for p in first_line.split(",")]
                if len(parts) >= 5:
                    total_mb = int(float(parts[1]))
                    info = {
                        "available": True,
                        "name": parts[0],
                        "vram_mb": total_mb,
                        "vram_gb": round(total_mb / 1024.0, 1),
                        "vram_total_mb": total_mb,
                        "vram_used_mb": int(float(parts[2])),
                        "vram_free_mb": int(float(parts[3])),
                        "driver_version": parts[4],
                    }
        except Exception:  # noqa: BLE001
            pass

        self._cached_gpu = info
        self._cached_gpu_ts = now
        return info

    def start(self) -> dict[str, Any]:
        """Launch portable llama-server.exe with RTX 4060 8GB optimized settings."""
        if self.is_running():
            return {
                "ok": True,
                "llama_server_running": True,
                "message": "llama-server 已在运行中。",
                "model_path": self.configured_model_path_str,
            }

        exe = self.find_llama_server()
        if not exe:
            return {
                "ok": False,
                "llama_server_running": False,
                "message": (
                    "未找到 portable llama-server.exe。请先运行 "
                    "scripts\\download_llama_cpp.ps1 将 CUDA 版 llama.cpp 下载到 E:\\local ai\\hollow-exec\\runtime\\llama-cpp。"
                ),
                "model_path": self.configured_model_path_str,
            }

        model = self.find_model_path()
        if not model:
            return {
                "ok": False,
                "llama_server_running": False,
                "message": (
                    f"未找到 GGUF 模型文件。请将微调后的 Qwen3-8B Q4_K_M GGUF 放入 "
                    f"{self.models_dir}（或在工作台切换为「Mock 演练」模式先行体验）。"
                ),
                "model_path": self.configured_model_path_str,
            }

        host = str(self.llama_cfg.get("host", "127.0.0.1"))
        port = int(self.llama_cfg.get("port", 8080))
        ctx_size = int(self.llama_cfg.get("ctx_size", 4096))
        ngl = int(self.llama_cfg.get("n_gpu_layers", 99))
        parallel = int(self.llama_cfg.get("parallel", 1))
        threads = int(self.llama_cfg.get("threads", 6))

        lora = self.find_lora_path(model)
        cmd = [
            str(exe),
            "--model",
            str(model),
            "--host",
            host,
            "--port",
            str(port),
            "--ctx-size",
            str(ctx_size),
            "--n-gpu-layers",
            str(ngl),
            "--parallel",
            str(parallel),
            "--threads",
            str(threads),
        ]
        if lora:
            cmd.extend(["--lora", str(lora)])
        if self.llama_cfg.get("flash_attn", True):
            cmd.extend(["--flash-attn", "on"])
        for extra in self.llama_cfg.get("extra_args") or []:
            cmd.append(str(extra))

        self.logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = self.logs_dir / "llama-server.log"
        self._cleanup_log_handle()
        self._log_fh = log_file.open("a", encoding="utf-8")

        creation_flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            creation_flags = subprocess.CREATE_NO_WINDOW

        try:
            self._process = subprocess.Popen(
                cmd,
                cwd=str(exe.parent),
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
                creationflags=creation_flags,
            )
        except Exception as exc:  # noqa: BLE001
            self._cleanup_log_handle()
            return {
                "ok": False,
                "llama_server_running": False,
                "message": f"启动 llama-server.exe 失败：{exc}",
                "model_path": str(model),
            }

        # Wait briefly to catch immediate exit errors (e.g. bad flag or VRAM OOM)
        time.sleep(0.8)
        if self._process.poll() is not None:
            rc = self._process.returncode
            self._process = None
            self._cleanup_log_handle()
            return {
                "ok": False,
                "llama_server_running": False,
                "message": f"llama-server 启动后立即退出（退出码 {rc}），请查看 {log_file}。",
                "model_path": str(model),
            }

        lora_note = f" + LoRA({lora.name})" if lora else ""
        return {
            "ok": True,
            "llama_server_running": True,
            "message": f"llama-server 已启动（PID={self._process.pid}，模型: {model.name}{lora_note}，监听 http://{host}:{port}）。",
            "model_path": str(model),
            "lora_path": str(lora) if lora else "",
            "pid": self._process.pid,
            "log_file": str(log_file),
        }

    def stop(self) -> dict[str, Any]:
        """Cleanly stop the managed llama-server.exe subprocess."""
        if self._process is None:
            return {
                "ok": True,
                "llama_server_running": self.is_running(),
                "message": "没有由当前后端托管的 llama-server 进程。",
            }

        pid = self._process.pid
        try:
            self._process.terminate()
            self._process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait(timeout=3)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._process = None
            self._cleanup_log_handle()

        return {
            "ok": True,
            "llama_server_running": self.is_running(),
            "message": f"llama-server（PID={pid}）已安全停止。",
        }

    def _cleanup_log_handle(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:  # noqa: BLE001
                pass
            self._log_fh = None
