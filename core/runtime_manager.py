"""Portable llama-server.exe lifecycle managers (GPU 8B Foreman + lazy CPU 3B Vision) on E: drive."""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

import httpx

# Substrings in GGUF filenames that belong to vision models / projectors / LoRA adapters
# and MUST NEVER hijack the GPU 8B Foreman server (:8080).
_GPU_FOREMAN_EXCLUDED_TOKENS = ("lora", "vision", "vl", "mmproj")


def get_system_ram_info(min_free_ram_gb: float = 2.0) -> dict[str, Any]:
    """Query host RAM telemetry via psutil (graceful fallback if unavailable)."""
    try:
        import psutil  # type: ignore[import-not-found]

        vm = psutil.virtual_memory()
        total_gb = round(vm.total / (1024**3), 2)
        avail_gb = round(vm.available / (1024**3), 2)
        used_gb = round((vm.total - vm.available) / (1024**3), 2)
        return {
            "available": True,
            "total_gb": total_gb,
            "free_gb": avail_gb,
            "used_gb": used_gb,
            "percent": round(float(vm.percent), 1),
            "low_ram_warning": avail_gb < float(min_free_ram_gb),
            "min_free_ram_gb": float(min_free_ram_gb),
        }
    except Exception:  # noqa: BLE001
        return {
            "available": False,
            "total_gb": 0.0,
            "free_gb": 0.0,
            "used_gb": 0.0,
            "percent": 0.0,
            "low_ram_warning": False,
            "min_free_ram_gb": float(min_free_ram_gb),
        }


class RuntimeManager:
    """Manages portable GPU 8B llama-server.exe subprocess (:8080) and NVIDIA GPU telemetry."""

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
        """Locate the GPU 8B Foreman GGUF while strictly excluding vision/vl/mmproj/lora GGUFs."""
        if self.models_dir.exists():
            merged_preferred = self.models_dir / "hollow-exec-qwen3-8b-q4_k_m.gguf"
            if merged_preferred.exists():
                return merged_preferred
            full_ggufs = [
                p
                for p in sorted(self.models_dir.glob("*.gguf"))
                if not any(tok in p.name.lower() for tok in _GPU_FOREMAN_EXCLUDED_TOKENS)
            ]
            if full_ggufs:
                return full_ggufs[0]
        configured = self._resolve_path(
            str(self.llama_cfg.get("model_path", "models/hollow-exec-qwen3-8b-q4_k_m.gguf"))
        )
        if configured.exists():
            return configured
        return None

    def find_lora_path(self, model_path: Optional[Path] = None) -> Optional[Path]:
        """Locate an optional lightweight 8B LoRA GGUF adapter (~80-160MB) excluding vision LoRAs."""
        if model_path and "hollow-exec" in model_path.name.lower() and "lora" not in model_path.name.lower():
            return None
        lora_cfg_val = str(self.llama_cfg.get("lora_path", "") or "").strip()
        if lora_cfg_val:
            configured = self._resolve_path(lora_cfg_val)
            if configured.exists() and configured.is_file():
                return configured
        if self.models_dir.exists():
            loras = [
                p
                for p in sorted(self.models_dir.glob("*lora*.gguf"))
                if "vision" not in p.name.lower() and "vl" not in p.name.lower()
            ]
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
            self._cleanup_log_handle()
            self._process = None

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


class VisionRuntimeManager:
    """Lazy on-demand CPU-only 3B vision llama-server manager (:8081) with idle RAM release.

    Strictly uses `--n-gpu-layers 0`, `--no-mmproj-offload`, and `--device none` so GPU VRAM
    usage stays at 0 MiB while keeping i9-13900HX CPU threads tuned to 10.
    """

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.root_dir = Path(config["project"]["root_dir"])
        self.vision_cfg = config.get("vision_llm") or {}
        self.logs_dir = Path(config["resolved_paths"]["logs_dir"])
        self.models_dir = Path(config["resolved_paths"]["models_dir"])
        self._process: Optional[subprocess.Popen[Any]] = None
        self._log_fh: Optional[Any] = None
        self._lock = threading.RLock()
        self._state: str = "idle"  # idle | loading | ready
        self._last_used_ts: float = 0.0
        self._latencies_ms: deque[int] = deque(maxlen=20)
        self._calls_count: int = 0
        self._last_ram_warning: Optional[str] = None
        self._idle_timer: Optional[threading.Timer] = None

    def _resolve_path(self, rel_or_abs: str) -> Path:
        p = Path(rel_or_abs)
        if p.is_absolute():
            return p
        return (self.root_dir / p).resolve()

    def find_llama_server(self) -> Optional[Path]:
        binary_dir = self._resolve_path(str(self.vision_cfg.get("binary_dir", "runtime/llama-cpp")))
        exe_name = str(self.vision_cfg.get("executable", "llama-server.exe"))
        direct = binary_dir / exe_name
        if direct.exists():
            return direct
        if binary_dir.exists():
            for hit in binary_dir.rglob(exe_name):
                if hit.is_file():
                    return hit
        return None

    def find_vision_model_path(self) -> Optional[Path]:
        cfg_val = str(self.vision_cfg.get("model_path", "models/hollow-exec-vision-3b-q4_k_m.gguf") or "").strip()
        if cfg_val:
            p = self._resolve_path(cfg_val)
            if p.exists() and p.is_file():
                return p
        if self.models_dir.exists():
            for pat in ("*vision*3b*.gguf", "*vl*3b*.gguf", "*qwen2.5-vl*.gguf"):
                hits = [
                    x
                    for x in sorted(self.models_dir.glob(pat))
                    if "mmproj" not in x.name.lower() and "lora" not in x.name.lower()
                ]
                if hits:
                    return hits[0]
        return None

    def find_mmproj_path(self) -> Optional[Path]:
        cfg_val = str(self.vision_cfg.get("mmproj_path", "models/hollow-exec-vision-3b-mmproj.gguf") or "").strip()
        if cfg_val:
            p = self._resolve_path(cfg_val)
            if p.exists() and p.is_file():
                return p
        if self.models_dir.exists():
            hits = sorted(self.models_dir.glob("*mmproj*.gguf"))
            if hits:
                return hits[0]
        return None

    def find_vision_lora_path(self, model_path: Optional[Path] = None) -> Optional[Path]:
        if model_path and "hollow-exec-vision" in model_path.name.lower() and "lora" not in model_path.name.lower():
            return None
        cfg_val = str(self.vision_cfg.get("lora_path", "") or "").strip()
        if cfg_val:
            p = self._resolve_path(cfg_val)
            if p.exists() and p.is_file():
                return p
        return None

    def health_url(self) -> str:
        host = str(self.vision_cfg.get("host", "127.0.0.1"))
        port = int(self.vision_cfg.get("port", 8081))
        return f"http://{host}:{port}/health"

    def base_url(self) -> str:
        host = str(self.vision_cfg.get("host", "127.0.0.1"))
        port = int(self.vision_cfg.get("port", 8081))
        return str(self.vision_cfg.get("base_url") or f"http://{host}:{port}/v1").rstrip("/")

    def build_launch_command(self, exe: Path, model: Path, mmproj: Path, lora: Optional[Path] = None) -> list[str]:
        """Build the strict CPU-only (0 VRAM) llama-server command line."""
        host = str(self.vision_cfg.get("host", "127.0.0.1"))
        port = int(self.vision_cfg.get("port", 8081))
        threads = int(self.vision_cfg.get("threads", 10))
        ctx_size = int(self.vision_cfg.get("ctx_size", 2048))
        parallel = int(self.vision_cfg.get("parallel", 1))
        ngl = int(self.vision_cfg.get("n_gpu_layers", 0))

        cmd = [
            str(exe),
            "--model",
            str(model),
            "--mmproj",
            str(mmproj),
            "--host",
            host,
            "--port",
            str(port),
            "--n-gpu-layers",
            str(ngl),
            "--threads",
            str(threads),
            "--ctx-size",
            str(ctx_size),
            "--parallel",
            str(parallel),
        ]
        if bool(self.vision_cfg.get("no_mmproj_offload", True)):
            cmd.append("--no-mmproj-offload")
        device = str(self.vision_cfg.get("device", "none") or "").strip()
        if device:
            cmd.extend(["--device", device])
        if lora:
            cmd.extend(["--lora", str(lora)])
        for extra in self.vision_cfg.get("extra_args") or []:
            cmd.append(str(extra))
        return cmd

    def probe_health(self) -> tuple[bool, int]:
        """Probe `/health` on the configured CPU vision port. Returns (healthy_200, status_code)."""
        try:
            with httpx.Client(timeout=0.6) as client:
                r = client.get(self.health_url())
                return (r.status_code == 200, r.status_code)
        except Exception:  # noqa: BLE001
            return (False, 0)

    def is_running(self) -> bool:
        with self._lock:
            if self._process is not None:
                if self._process.poll() is None:
                    return True
                self._cleanup_log_handle()
                self._process = None
                self._state = "idle"
        healthy, status = self.probe_health()
        return healthy or status == 503

    def touch_activity(self) -> None:
        """Record activity timestamp and reschedule idle auto-unload timer."""
        with self._lock:
            self._last_used_ts = time.monotonic()
            self._schedule_idle_unload_locked()

    def record_latency(self, latency_ms: int) -> None:
        with self._lock:
            self._calls_count += 1
            if latency_ms >= 0:
                self._latencies_ms.append(int(latency_ms))
            self._last_used_ts = time.monotonic()
            self._schedule_idle_unload_locked()

    def _schedule_idle_unload_locked(self) -> None:
        if self._idle_timer is not None:
            try:
                self._idle_timer.cancel()
            except Exception:  # noqa: BLE001
                pass
            self._idle_timer = None
        idle_s = float(self.vision_cfg.get("idle_unload_seconds", 180))
        if idle_s > 0 and self._process is not None:
            timer = threading.Timer(idle_s, self.check_idle_unload)
            timer.daemon = True
            timer.start()
            self._idle_timer = timer

    def check_idle_unload(self) -> bool:
        """Unload CPU vision process if idle >= idle_unload_seconds to reclaim ~3.1GB RAM."""
        with self._lock:
            if self._process is None:
                return False
            idle_s = float(self.vision_cfg.get("idle_unload_seconds", 180))
            if idle_s <= 0:
                return False
            elapsed = time.monotonic() - self._last_used_ts
            if elapsed + 0.5 < idle_s:
                self._schedule_idle_unload_locked()
                return False
        self.stop()
        return True

    def start(self, *, wait_ready: bool = True) -> dict[str, Any]:
        """Start CPU 3B vision llama-server on :8081 (0 VRAM) with low-RAM check."""
        min_ram = float(self.vision_cfg.get("min_free_ram_gb", 2.0))
        ram_info = get_system_ram_info(min_free_ram_gb=min_ram)
        ram_warning: Optional[str] = None
        if ram_info.get("low_ram_warning"):
            ram_warning = (
                f"当前可用物理内存仅 {ram_info['free_gb']} GB（低于阈值 {min_ram} GB），"
                "启动 3B 视觉模型可能导致系统内存紧张或触发页面交换。"
            )
            self._last_ram_warning = ram_warning
        else:
            self._last_ram_warning = None

        with self._lock:
            healthy, code = self.probe_health()
            if healthy:
                self._state = "ready"
                self._last_used_ts = time.monotonic()
                self._schedule_idle_unload_locked()
                return {
                    "ok": True,
                    "running": True,
                    "state": "ready",
                    "ram_warning": ram_warning,
                    "ram_info": ram_info,
                    "message": "CPU 3B 视觉模型服务已在运行中。",
                }

            exe = self.find_llama_server()
            if not exe:
                self._state = "idle"
                return {
                    "ok": False,
                    "running": False,
                    "state": "unavailable",
                    "ram_warning": ram_warning,
                    "ram_info": ram_info,
                    "message": "未找到 runtime/llama-cpp/llama-server.exe，无法启动 CPU 视觉模型服务。",
                }

            model = self.find_vision_model_path()
            mmproj = self.find_mmproj_path()
            if not model or not mmproj:
                self._state = "idle"
                missing = []
                if not model:
                    missing.append(str(self.vision_cfg.get("model_path", "models/hollow-exec-vision-3b-q4_k_m.gguf")))
                if not mmproj:
                    missing.append(str(self.vision_cfg.get("mmproj_path", "models/hollow-exec-vision-3b-mmproj.gguf")))
                return {
                    "ok": False,
                    "running": False,
                    "state": "unavailable",
                    "ram_warning": ram_warning,
                    "ram_info": ram_info,
                    "message": (
                        f"缺少 CPU 3B 视觉模型文件（{', '.join(missing)}）。"
                        "请将微调导出或原版 Qwen2.5-VL-3B-Instruct Q4_K_M 与 mmproj 放入 E:\\local ai\\hollow-exec\\models\\。"
                    ),
                }

            if self._process is None or self._process.poll() is not None:
                lora = self.find_vision_lora_path(model)
                cmd = self.build_launch_command(exe, model, mmproj, lora)
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                log_file = self.logs_dir / "llama-vision-server.log"
                self._cleanup_log_handle()
                self._log_fh = log_file.open("a", encoding="utf-8")

                creation_flags = 0
                if hasattr(subprocess, "CREATE_NO_WINDOW"):
                    creation_flags = subprocess.CREATE_NO_WINDOW

                try:
                    self._state = "loading"
                    self._process = subprocess.Popen(
                        cmd,
                        cwd=str(exe.parent),
                        stdout=self._log_fh,
                        stderr=subprocess.STDOUT,
                        creationflags=creation_flags,
                    )
                except Exception as exc:  # noqa: BLE001
                    self._state = "idle"
                    self._cleanup_log_handle()
                    return {
                        "ok": False,
                        "running": False,
                        "state": "idle",
                        "ram_warning": ram_warning,
                        "ram_info": ram_info,
                        "message": f"启动 CPU 视觉 llama-server.exe 失败：{exc}",
                    }

        if not wait_ready:
            return {
                "ok": True,
                "running": True,
                "state": "loading",
                "ram_warning": ram_warning,
                "ram_info": ram_info,
                "message": "CPU 3B 视觉模型正在冷启动加载中...",
            }

        deadline = time.monotonic() + float(self.vision_cfg.get("startup_timeout_seconds", 45))
        while time.monotonic() < deadline:
            with self._lock:
                if self._process is not None and self._process.poll() is not None:
                    rc = self._process.returncode
                    self._process = None
                    self._state = "idle"
                    self._cleanup_log_handle()
                    return {
                        "ok": False,
                        "running": False,
                        "state": "idle",
                        "ram_warning": ram_warning,
                        "ram_info": ram_info,
                        "message": f"CPU 视觉模型启动后提前退出（退出码 {rc}），请查看 workspace/logs/llama-vision-server.log。",
                    }
            healthy, _ = self.probe_health()
            if healthy:
                with self._lock:
                    self._state = "ready"
                    self._last_used_ts = time.monotonic()
                    self._schedule_idle_unload_locked()
                return {
                    "ok": True,
                    "running": True,
                    "state": "ready",
                    "ram_warning": ram_warning,
                    "ram_info": ram_info,
                    "message": "CPU 3B 视觉模型已就绪（纯 CPU，0 MiB VRAM）。",
                }
            time.sleep(0.4)

        return {
            "ok": False,
            "running": self.is_running(),
            "state": "loading",
            "ram_warning": ram_warning,
            "ram_info": ram_info,
            "message": "等待 CPU 3B 视觉模型 /health 就绪超时。",
        }

    def ensure_started(self) -> dict[str, Any]:
        return self.start(wait_ready=True)

    def stop(self) -> dict[str, Any]:
        """Stop CPU 3B vision llama-server to immediately free ~3.1 GB RAM."""
        with self._lock:
            if self._idle_timer is not None:
                try:
                    self._idle_timer.cancel()
                except Exception:  # noqa: BLE001
                    pass
                self._idle_timer = None

            proc = self._process
            if proc is None:
                self._state = "idle"
                return {
                    "ok": True,
                    "running": False,
                    "state": "idle",
                    "message": "CPU 3B 视觉模型当前未运行（已释放内存）。",
                }

            pid = proc.pid
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._process = None
                self._state = "idle"
                self._cleanup_log_handle()

        return {
            "ok": True,
            "running": False,
            "state": "idle",
            "message": f"CPU 3B 视觉模型（PID={pid}）已安全卸载释放内存。",
        }

    def get_status(self) -> dict[str, Any]:
        """Return live telemetry for the dual-model status bar."""
        min_ram = float(self.vision_cfg.get("min_free_ram_gb", 2.0))
        ram_info = get_system_ram_info(min_free_ram_gb=min_ram)
        model = self.find_vision_model_path()
        mmproj = self.find_mmproj_path()
        healthy, status_code = self.probe_health()

        with self._lock:
            proc_alive = self._process is not None and self._process.poll() is None
            if not proc_alive and self._process is not None:
                self._process = None
                self._cleanup_log_handle()
            if healthy:
                state = "ready"
                self._state = "ready"
            elif proc_alive or status_code == 503:
                state = "loading"
                self._state = "loading"
            elif model and mmproj:
                state = "idle"
                self._state = "idle"
            else:
                state = "model_missing"
                self._state = "idle"

            avg_ms = int(sum(self._latencies_ms) / len(self._latencies_ms)) if self._latencies_ms else 0
            idle_s = int(self.vision_cfg.get("idle_unload_seconds", 180))
            secs_left = 0
            if state == "ready" and self._last_used_ts > 0 and idle_s > 0:
                secs_left = max(0, int(idle_s - (time.monotonic() - self._last_used_ts)))

            return {
                "enabled": bool(self.vision_cfg.get("enabled", True)),
                "state": state,
                "running": state in ("ready", "loading"),
                "host": str(self.vision_cfg.get("host", "127.0.0.1")),
                "port": int(self.vision_cfg.get("port", 8081)),
                "model_available": bool(model and mmproj),
                "model_path": str(model) if model else "",
                "mmproj_path": str(mmproj) if mmproj else "",
                "free_ram_gb": ram_info["free_gb"],
                "total_ram_gb": ram_info["total_gb"],
                "ram_percent": ram_info["percent"],
                "low_ram_warning": ram_info["low_ram_warning"],
                "ram_warning_message": self._last_ram_warning,
                "avg_latency_ms": avg_ms,
                "calls_count": self._calls_count,
                "idle_unload_seconds": idle_s,
                "seconds_until_unload": secs_left,
            }

    def _cleanup_log_handle(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:  # noqa: BLE001
                pass
            self._log_fh = None
