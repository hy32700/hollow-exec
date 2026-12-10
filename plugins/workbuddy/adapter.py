"""workbuddy brick adapter: first-class async Worker-AI brick for Tencent WorkBuddy / CodeBuddy CLI.

Dual-channel driver:
- Channel 1 (`cli`, preferred): runs `codebuddy` / configured CLI non-interactively in
  `workspace/dropoff/workbuddy/<job_id>/`, capturing stdout + newly created artifact files.
- Channel 2 (`uia`, automatic fallback): uses `desktop_uia` to locate the running WorkBuddy
  desktop window, dispatch the prompt with explicit dropoff path instructions, and poll
  `workspace/dropoff/workbuddy/<job_id>/` until completion or timeout.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PLUGIN_DIR = Path(__file__).resolve().parent

_INTERNAL_META_FILES = {"job_meta.json", "PROMPT.md"}
_DONE_MARKERS = ("_DONE.json", "_DONE.txt", "DONE.txt")
_PREVIEW_EXTS = {".md", ".txt", ".json", ".py", ".csv", ".yaml", ".yml", ".html", ".xml", ".log", ".js", ".ts", ".ps1"}

_DESKTOP_UIA_CACHE: Any = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "dual_cli_uia",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "output": output,
        "artifacts": artifacts or [],
        "error": error,
        "driver_used": driver_used,
    }


def _resolve_dirs(context: dict[str, Any] | None) -> tuple[Path, Path, Path]:
    ctx = context or {}
    workspace_dir = Path(ctx.get("workspace_dir") or (DEFAULT_PROJECT_ROOT / "workspace")).resolve()
    runtime_dir = Path(ctx.get("runtime_dir") or (DEFAULT_PROJECT_ROOT / "runtime")).resolve()
    dropoff_dir = Path(ctx.get("dropoff_dir") or (workspace_dir / "dropoff")).resolve()
    wb_dropoff = dropoff_dir / "workbuddy"
    for d in (workspace_dir, dropoff_dir, wb_dropoff):
        d.mkdir(parents=True, exist_ok=True)
    return workspace_dir, runtime_dir, wb_dropoff


def _load_local_config() -> dict[str, Any]:
    for fname in ("config.local.json", "config.json"):
        cfg_path = PLUGIN_DIR / fname
        if cfg_path.exists():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return {}


def _build_safe_env(runtime_dir: Path) -> dict[str, str]:
    cache_dir = runtime_dir / "cache"
    for sub in ("pip", "hf", "tmp"):
        (cache_dir / sub).mkdir(parents=True, exist_ok=True)
    (runtime_dir / "playwright").mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PIP_CACHE_DIR"] = str(cache_dir / "pip")
    env["HF_HOME"] = str(cache_dir / "hf")
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(runtime_dir / "playwright")
    env["TMP"] = str(cache_dir / "tmp")
    env["TEMP"] = str(cache_dir / "tmp")
    env["CODEBUDDY_DISABLE_COMPILE_CACHE"] = "1"
    return env


def _discover_cli(context: dict[str, Any], cfg: dict[str, Any]) -> tuple[list[str] | None, str]:
    """Detect standalone codebuddy / workbuddy CLI command."""
    # 1. Explicit context override (supports string or argv list — great for testing/custom wrappers)
    ctx_cmd = context.get("workbuddy_cli_cmd") or context.get("workbuddy_cli_path")
    if ctx_cmd:
        if isinstance(ctx_cmd, list) and ctx_cmd:
            return [str(x) for x in ctx_cmd], f"context({ctx_cmd[0]})"
        p = Path(str(ctx_cmd))
        if p.exists():
            return [str(p)], f"context({p})"
        found = shutil.which(str(ctx_cmd))
        if found:
            return [found], f"context({found})"

    # 2. Environment variables
    for env_key in ("WORKBUDDY_CLI_PATH", "CODEBUDDY_CLI_PATH"):
        val = os.environ.get(env_key, "").strip()
        if val:
            p = Path(val)
            if p.exists():
                return [str(p)], f"env:{env_key}({p})"
            found = shutil.which(val)
            if found:
                return [found], f"env:{env_key}({found})"

    # 3. Optional plugin config.json
    cfg_cmd = cfg.get("cli_command")
    if cfg_cmd:
        if isinstance(cfg_cmd, list) and cfg_cmd:
            first = Path(str(cfg_cmd[0]))
            if first.exists() or shutil.which(str(cfg_cmd[0])):
                return [str(x) for x in cfg_cmd], f"config({cfg_cmd[0]})"
        elif isinstance(cfg_cmd, str):
            p = Path(cfg_cmd)
            if p.exists():
                return [str(p)], f"config({p})"
            found = shutil.which(cfg_cmd)
            if found:
                return [found], f"config({found})"

    # 4. Standard PATH lookup for @tencent-ai/codebuddy-code or workbuddy CLI
    for name in ("codebuddy", "codebuddy-code", "cbc", "workbuddy"):
        found = shutil.which(name)
        if found and "app.asar.unpacked" not in found.lower():
            return [found], f"PATH({found})"

    # 5. Global npm bin shim under APPDATA/npm (Windows)
    appdata = os.environ.get("APPDATA")
    if appdata:
        npm_dir = Path(appdata) / "npm"
        for shim in ("codebuddy.cmd", "codebuddy-code.cmd", "workbuddy.cmd"):
            cand = npm_dir / shim
            if cand.exists():
                return [str(cand)], f"npm({cand})"

    return None, ""


def _discover_desktop_from_registry() -> tuple[str | None, str]:
    """Read Windows Uninstall registry via stdlib winreg to find installed WorkBuddy.exe."""
    if sys.platform != "win32":
        return None, ""
    try:
        import winreg
    except ImportError:
        return None, ""

    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hkey, subkey_path in roots:
        try:
            with winreg.OpenKey(hkey, subkey_path) as parent:
                idx = 0
                while True:
                    try:
                        child_name = winreg.EnumKey(parent, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(parent, child_name) as child:
                            display_name, _ = winreg.QueryValueEx(child, "DisplayName")
                            if "workbuddy" not in str(display_name).lower():
                                continue
                            # Try DisplayIcon, InstallLocation, UninstallString in order
                            candidates: list[Path] = []
                            for field in ("DisplayIcon", "InstallLocation", "UninstallString"):
                                try:
                                    raw_val, _ = winreg.QueryValueEx(child, field)
                                except OSError:
                                    continue
                                cleaned = str(raw_val).strip().strip('"')
                                if "," in cleaned and cleaned.lower().endswith((",0", ",1")):
                                    cleaned = cleaned.rsplit(",", 1)[0].strip().strip('"')
                                if " /" in cleaned:
                                    cleaned = cleaned.split(" /", 1)[0].strip().strip('"')
                                p = Path(cleaned)
                                if p.is_file() and p.name.lower() == "workbuddy.exe":
                                    candidates.append(p)
                                elif p.is_file():
                                    candidates.append(p.parent / "WorkBuddy.exe")
                                elif p.is_dir():
                                    candidates.append(p / "WorkBuddy.exe")
                            for cand in candidates:
                                if cand.exists() and cand.is_file():
                                    return str(cand), str(display_name)
                    except OSError:
                        continue
        except OSError:
            continue
    return None, ""


def _discover_desktop(context: dict[str, Any], cfg: dict[str, Any]) -> tuple[str | None, str]:
    """Detect installed WorkBuddy Desktop executable without hardcoding C: paths."""
    explicit = (
        context.get("workbuddy_exe_path")
        or os.environ.get("WORKBUDDY_EXE_PATH", "").strip()
        or cfg.get("desktop_exe_path")
    )
    if explicit:
        p = Path(str(explicit))
        if p.exists() and p.is_file():
            return str(p), "WorkBuddy (configured)"

    reg_exe, reg_name = _discover_desktop_from_registry()
    if reg_exe:
        return reg_exe, reg_name

    # Fallback common directories using env vars + non-C drives
    candidates: list[Path] = []
    for env_key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env_key)
        if root:
            candidates.append(Path(root) / "Programs" / "WorkBuddy" / "WorkBuddy.exe")
            candidates.append(Path(root) / "WorkBuddy" / "WorkBuddy.exe")
    for drive_root in ("E:\\WB\\WorkBuddy", "E:\\WorkBuddy", "D:\\WB\\WorkBuddy", "D:\\WorkBuddy"):
        candidates.append(Path(drive_root) / "WorkBuddy.exe")

    for cand in candidates:
        if cand.exists() and cand.is_file():
            return str(cand), "WorkBuddy Desktop"
    return None, ""


def _is_workbuddy_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq WorkBuddy*", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=3,
        )
        out = proc.stdout.decode("utf-8", errors="replace").lower()
        return "workbuddy" in out
    except Exception:
        return False


def detect_workbuddy(context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = context or {}
    cfg = _load_local_config()
    cli_cmd, cli_source = _discover_cli(ctx, cfg)
    desktop_exe, desktop_name = _discover_desktop(ctx, cfg)
    desktop_running = _is_workbuddy_running() if desktop_exe else False
    return {
        "cli_available": cli_cmd is not None,
        "cli_cmd": cli_cmd,
        "cli_source": cli_source,
        "desktop_available": desktop_exe is not None,
        "desktop_exe": desktop_exe,
        "desktop_name": desktop_name,
        "desktop_running": desktop_running,
        "config": cfg,
    }


def health_check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    info = detect_workbuddy(context)
    cli_ok = info["cli_available"]
    desk_ok = info["desktop_available"]

    if cli_ok and desk_ok:
        return {
            "available": True,
            "driver_mode": "dual_cli_uia",
            "details": (
                f"双通道就绪 — CLI: {info['cli_source']}；"
                f"桌面端: {info['desktop_name']} ({info['desktop_exe']}, running={info['desktop_running']})"
            ),
        }
    if cli_ok:
        return {
            "available": True,
            "driver_mode": "cli",
            "details": f"CLI 通道就绪: {info['cli_source']}（未检测到 WorkBuddy 桌面端，已启用纯 CLI 模式）",
        }
    if desk_ok:
        return {
            "available": True,
            "driver_mode": "uia",
            "details": (
                f"检测到桌面端 {info['desktop_name']} ({info['desktop_exe']}, running={info['desktop_running']})，"
                "支持 UIA 降级通道；未在 PATH 检测到独立 codebuddy CLI（可安装 @tencent-ai/codebuddy-code 或配置 WORKBUDDY_CLI_PATH 启用 CLI 优先通道）。"
            ),
        }
    return {
        "available": False,
        "driver_mode": "dual_cli_uia",
        "details": (
            "未检测到 codebuddy CLI 或 WorkBuddy 桌面端。"
            "请安装腾讯 WorkBuddy 桌面端或运行 npm i -g @tencent-ai/codebuddy-code，或在 plugins/workbuddy/config.json 中配置路径。"
        ),
    }


def _load_desktop_uia_adapter(context: dict[str, Any]) -> Any:
    override = context.get("desktop_uia_adapter")
    if override is not None:
        return override
    global _DESKTOP_UIA_CACHE
    if _DESKTOP_UIA_CACHE is not None:
        return _DESKTOP_UIA_CACHE
    adapter_path = PLUGIN_DIR.parent / "desktop_uia" / "adapter.py"
    if not adapter_path.exists():
        return None
    spec = importlib.util.spec_from_file_location("hollow_exec_sibling_desktop_uia", adapter_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _DESKTOP_UIA_CACHE = mod
    return mod


def _sanitize_job_id(raw: str | None) -> str:
    if raw:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw).strip())[:64]
        if cleaned:
            return cleaned
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"wb_{stamp}_{uuid.uuid4().hex[:6]}"


def _snapshot_files(directory: Path) -> dict[str, tuple[int, int]]:
    snap: dict[str, tuple[int, int]] = {}
    if not directory.exists():
        return snap
    for p in directory.rglob("*"):
        if p.is_file():
            try:
                st = p.stat()
                snap[str(p.resolve())] = (st.st_size, st.st_mtime_ns)
            except OSError:
                continue
    return snap


def _collect_artifacts(job_dir: Path, before_snap: dict[str, tuple[int, int]] | None = None) -> list[str]:
    artifacts: list[str] = []
    if not job_dir.exists():
        return artifacts
    for p in sorted(job_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.name in _INTERNAL_META_FILES:
            continue
        resolved = str(p.resolve())
        if before_snap is not None:
            try:
                st = p.stat()
                prev = before_snap.get(resolved)
                if prev is not None and prev == (st.st_size, st.st_mtime_ns):
                    continue
            except OSError:
                continue
        artifacts.append(resolved)
    return artifacts


def _build_dropoff_prompt(
    user_prompt: str,
    job_dir: Path,
    expected_files: list[str],
    target_dir: Path | None = None,
) -> str:
    lines = [
        "【HollowExec 任务派单 / Dropoff 协议】",
        user_prompt.strip(),
        "",
        "【交付要求】",
        f"1. 请将所有生成的交付产物（文档、代码、Markdown 报告、数据表等）保存到以下目录：{job_dir}",
    ]
    if target_dir is not None:
        lines.append(f"2. 允许操作的外部目标目录：{target_dir}（同时请将本次修改摘要与产出记录写入 {job_dir}）。")
    if expected_files:
        lines.append(f"3. 建议产物文件名：{', '.join(expected_files)}")
    lines.append(
        f"4. 任务完成后，请在 {job_dir} 中写入完成标记文件 `_DONE.json`（内容示例：{{\"status\": \"completed\", \"summary\": \"简要总结\"}}）。"
    )
    return "\n".join(lines)


def _write_job_meta(job_dir: Path, meta: dict[str, Any]) -> None:
    (job_dir / "job_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _copy_context_files(context_files: list[Any], workspace_dir: Path, job_dir: Path) -> list[str]:
    copied: list[str] = []
    if not context_files:
        return copied
    inputs_dir = job_dir / "inputs"
    for raw in context_files:
        src = Path(str(raw))
        if not src.is_absolute():
            src = (workspace_dir / src).resolve()
        else:
            src = src.resolve()
        try:
            src.relative_to(workspace_dir.resolve())
        except ValueError:
            continue
        if src.exists() and src.is_file():
            inputs_dir.mkdir(parents=True, exist_ok=True)
            dst = inputs_dir / src.name
            shutil.copy2(src, dst)
            copied.append(str(dst))
    return copied


def _run_cli_channel(
    cli_cmd: list[str],
    full_prompt: str,
    prompt_file: Path,
    job_dir: Path,
    work_cwd: Path,
    timeout_sec: int,
    runtime_dir: Path,
    context: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[bool, dict[str, Any], str | None]:
    template = (
        context.get("workbuddy_cli_args")
        or cfg.get("cli_args_template")
        or ["-p", "{prompt}"]
    )
    args = [
        str(tok).format(
            prompt=full_prompt,
            prompt_file=str(prompt_file),
            job_dir=str(job_dir),
            target_dir=str(work_cwd),
        )
        for tok in template
    ]
    cmd = [*cli_cmd, *args]
    env = _build_safe_env(runtime_dir)
    env["HOLLOW_EXEC_JOB_DIR"] = str(job_dir)
    env["HOLLOW_EXEC_PROMPT_FILE"] = str(prompt_file)

    before_snap = _snapshot_files(job_dir)
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(work_cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creation_flags,
        )
    except OSError as exc:
        return False, {"stdout": "", "stderr": str(exc), "returncode": -1, "artifacts": []}, f"启动 WorkBuddy CLI 失败: {exc}"

    deadline = time.monotonic() + timeout_sec
    done_seen_at: float | None = None
    completed_via_marker = False
    timed_out = False

    while proc.poll() is None:
        now = time.monotonic()
        if any((job_dir / m).exists() for m in _DONE_MARKERS):
            if done_seen_at is None:
                done_seen_at = now
            elif (now - done_seen_at) >= 4.0:
                # Some Node CLIs (e.g. CodeBuddy telemetry timer) stay resident after writing _DONE.json.
                completed_via_marker = True
                break
        if now >= deadline:
            timed_out = True
            break
        time.sleep(0.5)

    if proc.poll() is None:
        try:
            proc.terminate()
            stdout_b, stderr_b = proc.communicate(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout_b, stderr_b = proc.communicate(timeout=4)
    else:
        stdout_b, stderr_b = proc.communicate(timeout=5)

    stdout = (stdout_b or b"").decode("utf-8", errors="replace")
    stderr = (stderr_b or b"").decode("utf-8", errors="replace")
    if stdout.strip():
        (job_dir / "cli_output.txt").write_text(stdout, encoding="utf-8")

    artifacts = _collect_artifacts(job_dir, before_snap)
    has_done_marker = any((job_dir / m).exists() for m in _DONE_MARKERS)

    if timed_out and not has_done_marker:
        return (
            False,
            {"stdout": stdout[:8000], "stderr": stderr[:4000], "returncode": -1, "artifacts": artifacts},
            f"WorkBuddy CLI 执行超时（>{timeout_sec}s）。",
        )

    ok = (proc.returncode == 0) or completed_via_marker or has_done_marker
    err = None if ok else (stderr.strip() or f"WorkBuddy CLI 退出码 {proc.returncode}")
    return (
        ok,
        {
            "command": cmd[:2],
            "returncode": 0 if (completed_via_marker or has_done_marker) and proc.returncode != 0 else proc.returncode,
            "completed_via_marker": completed_via_marker,
            "stdout": stdout[:12000],
            "stderr": stderr[:4000],
            "artifacts": artifacts,
        },
        err,
    )


def _find_workbuddy_window(uia: Any, context: dict[str, Any]) -> dict[str, Any] | None:
    for query in ({"title_contains": "WorkBuddy"}, {"process_name": "WorkBuddy"}):
        res = uia.execute("list_windows", query, context)
        if res.get("ok"):
            wins = (res.get("output") or {}).get("windows") or []
            if wins:
                return wins[0]
    return None


def _pick_input_control(controls: list[dict[str, Any]]) -> dict[str, Any] | None:
    preferred_keywords = ("input", "prompt", "chat", "message", "editor", "输入", "提问", "消息", "发送")
    candidates = [
        c for c in controls
        if str(c.get("control_type", "")).lower() in ("edit", "document") and c.get("enabled", True)
    ]
    if not candidates:
        return None
    for c in candidates:
        hay = f"{c.get('name', '')} {c.get('automation_id', '')}".lower()
        if any(k in hay for k in preferred_keywords):
            return c
    return candidates[-1]


def _run_uia_channel(
    desktop_exe: str | None,
    full_prompt: str,
    job_dir: Path,
    expected_files: list[str],
    timeout_sec: int,
    poll_interval: float,
    auto_launch: bool,
    context: dict[str, Any],
) -> tuple[bool, dict[str, Any], str | None]:
    uia = _load_desktop_uia_adapter(context)
    if uia is None:
        return False, {"artifacts": []}, "无法加载 sibling desktop_uia 适配器，UIA 降级通道不可用。"

    win = _find_workbuddy_window(uia, context)
    if win is None and auto_launch and desktop_exe and Path(desktop_exe).exists():
        try:
            subprocess.Popen([desktop_exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            launch_deadline = time.monotonic() + 15.0
            while time.monotonic() < launch_deadline:
                time.sleep(1.5)
                win = _find_workbuddy_window(uia, context)
                if win is not None:
                    break
        except OSError:
            pass

    if win is None:
        hint = (
            f"检测到 WorkBuddy 桌面端安装于 {desktop_exe}，但当前未运行窗口。"
            "请先打开 WorkBuddy 桌面端（或传 auto_launch_desktop=true），"
            "或安装 codebuddy CLI（npm i -g @tencent-ai/codebuddy-code）以使用无界面 CLI 优先通道。"
            if desktop_exe
            else "未检测到运行中的 WorkBuddy 窗口，也未找到桌面端安装路径。"
        )
        return False, {"artifacts": []}, hint

    handle = win.get("handle")
    win_selector = {"handle": handle} if handle else {"window_title": win.get("title", "WorkBuddy")}
    uia.execute("focus_window", win_selector, context)

    inspect_res = uia.execute(
        "inspect_window_controls",
        {**win_selector, "max_depth": 6, "max_controls": 150, "control_types": ["Edit", "Document", "Button"]},
        context,
    )
    controls = (inspect_res.get("output") or {}).get("controls") or [] if inspect_res.get("ok") else []
    input_ctrl = _pick_input_control(controls)

    set_params: dict[str, Any] = {
        **win_selector,
        "text": full_prompt,
        "use_clipboard_paste": True,
        "press_enter": True,
    }
    if input_ctrl:
        if input_ctrl.get("automation_id"):
            set_params["automation_id"] = input_ctrl["automation_id"]
        elif input_ctrl.get("name"):
            set_params["control_name"] = input_ctrl["name"]
        else:
            set_params["control_type"] = input_ctrl.get("control_type", "Edit")
    else:
        set_params["control_type"] = "Document"

    before_snap = _snapshot_files(job_dir)
    dispatch_res = uia.execute("set_control_text", set_params, context)
    if not dispatch_res.get("ok"):
        return (
            False,
            {"window": win, "artifacts": []},
            f"向 WorkBuddy 窗口派发提示词失败: {dispatch_res.get('error')}",
        )

    # Poll dropoff directory for completion marker or stabilized new artifacts
    deadline = time.monotonic() + timeout_sec
    settle_seconds = max(0.5, float(context.get("workbuddy_settle_seconds", 3.0)))
    last_snap: dict[str, tuple[int, int]] | None = None
    stable_since: float | None = None

    while time.monotonic() < deadline:
        # Check explicit _DONE marker first
        for marker in _DONE_MARKERS:
            if (job_dir / marker).exists():
                artifacts = _collect_artifacts(job_dir, before_snap)
                return (
                    True,
                    {
                        "window": win,
                        "completion_signal": marker,
                        "artifacts": artifacts,
                    },
                    None,
                )

        new_artifacts = _collect_artifacts(job_dir, before_snap)
        expected_ok = True
        if expected_files:
            expected_ok = all((job_dir / f).exists() for f in expected_files)

        if new_artifacts and expected_ok:
            cur_snap = _snapshot_files(job_dir)
            if cur_snap == last_snap:
                if stable_since is not None and (time.monotonic() - stable_since) >= settle_seconds:
                    return (
                        True,
                        {
                            "window": win,
                            "completion_signal": "artifacts_stabilized",
                            "artifacts": new_artifacts,
                        },
                        None,
                    )
            else:
                last_snap = cur_snap
                stable_since = time.monotonic()

        time.sleep(max(0.05, min(poll_interval, 5.0)))

    partial = _collect_artifacts(job_dir, before_snap)
    return (
        False,
        {"window": win, "artifacts": partial, "timeout_seconds": timeout_sec},
        f"等待 WorkBuddy UIA 产物超时（>{timeout_sec}s），已收集 {len(partial)} 个部分文件（位于 {job_dir}）。",
    )


def _dispatch_impl(
    params: dict[str, Any],
    context: dict[str, Any],
    system_mode: bool,
) -> dict[str, Any]:
    prompt = params.get("prompt")
    if not prompt or not str(prompt).strip():
        return _result(False, error="缺少必需参数: prompt")

    workspace_dir, runtime_dir, wb_dropoff = _resolve_dirs(context)
    target_dir: Path | None = None
    if system_mode:
        raw_target = params.get("target_dir")
        if not raw_target:
            return _result(False, error="dispatch_system_task 缺少必需参数: target_dir")
        target_dir = Path(str(raw_target)).resolve()
        if not target_dir.exists() or not target_dir.is_dir():
            return _result(False, error=f"目标目录不存在或不是目录: {target_dir}")

    job_id = _sanitize_job_id(params.get("job_id"))
    job_dir = (wb_dropoff / job_id).resolve()
    job_dir.mkdir(parents=True, exist_ok=True)

    expected_files = [str(f) for f in (params.get("expected_files") or []) if str(f).strip()]
    copied_inputs = _copy_context_files(params.get("context_files") or [], workspace_dir, job_dir)
    full_prompt = _build_dropoff_prompt(str(prompt), job_dir, expected_files, target_dir=target_dir)
    prompt_file = job_dir / "PROMPT.md"
    prompt_file.write_text(full_prompt, encoding="utf-8")

    channel_req = str(params.get("channel") or "auto").lower()
    if channel_req not in ("auto", "cli", "uia"):
        return _result(False, error=f"不支持的 channel: {channel_req}（仅支持 auto/cli/uia）")

    timeout_sec = max(5, min(int(params.get("timeout_seconds", 240 if system_mode else 180)), 600))
    poll_interval = float(params.get("poll_interval_seconds", 2.0))
    auto_launch = bool(params.get("auto_launch_desktop", False))

    info = detect_workbuddy(context)
    meta: dict[str, Any] = {
        "job_id": job_id,
        "action": "dispatch_system_task" if system_mode else "dispatch_task",
        "status": "running",
        "requested_channel": channel_req,
        "job_dir": str(job_dir),
        "target_dir": str(target_dir) if target_dir else str(job_dir),
        "expected_files": expected_files,
        "copied_inputs": copied_inputs,
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "artifacts": [],
    }
    _write_job_meta(job_dir, meta)

    work_cwd = target_dir if target_dir is not None else job_dir
    cli_error: str | None = None

    # Channel 1: CLI preferred
    if channel_req in ("auto", "cli"):
        if info["cli_available"] and info["cli_cmd"]:
            ok, cli_out, err = _run_cli_channel(
                info["cli_cmd"],
                full_prompt,
                prompt_file,
                job_dir,
                work_cwd,
                timeout_sec,
                runtime_dir,
                context,
                info["config"],
            )
            artifacts = cli_out.get("artifacts") or []
            if ok or channel_req == "cli":
                meta["status"] = "completed" if ok else "failed"
                meta["driver_used"] = "cli"
                meta["artifacts"] = artifacts
                meta["error"] = err
                meta["updated_at"] = _utc_now()
                _write_job_meta(job_dir, meta)
                return _result(
                    ok,
                    output={
                        "job_id": job_id,
                        "job_dir": str(job_dir),
                        "channel": "cli",
                        "status": meta["status"],
                        "stdout": cli_out.get("stdout", ""),
                        "stderr": cli_out.get("stderr", ""),
                        "returncode": cli_out.get("returncode"),
                        "artifacts": artifacts,
                    },
                    artifacts=artifacts,
                    error=err,
                    driver_used="cli",
                )
            cli_error = err
        elif channel_req == "cli":
            err = (
                "请求使用 CLI 通道，但未检测到 codebuddy/workbuddy CLI。"
                "请运行 npm i -g @tencent-ai/codebuddy-code 或设置 WORKBUDDY_CLI_PATH。"
            )
            meta["status"] = "failed"
            meta["error"] = err
            meta["updated_at"] = _utc_now()
            _write_job_meta(job_dir, meta)
            return _result(False, output={"job_id": job_id, "job_dir": str(job_dir)}, error=err, driver_used="cli")

    # Channel 2: UIA automatic fallback
    ok, uia_out, uia_err = _run_uia_channel(
        info["desktop_exe"],
        full_prompt,
        job_dir,
        expected_files,
        timeout_sec,
        poll_interval,
        auto_launch,
        context,
    )
    artifacts = uia_out.get("artifacts") or []
    combined_err = uia_err
    if not ok and cli_error:
        combined_err = f"CLI 通道失败（{cli_error}），已自动降级 UIA 通道但仍失败：{uia_err}"

    meta["status"] = "completed" if ok else "failed"
    meta["driver_used"] = "uia"
    meta["artifacts"] = artifacts
    meta["error"] = combined_err
    meta["updated_at"] = _utc_now()
    _write_job_meta(job_dir, meta)
    return _result(
        ok,
        output={
            "job_id": job_id,
            "job_dir": str(job_dir),
            "channel": "uia",
            "status": meta["status"],
            "fallback_from_cli": bool(cli_error),
            "completion_signal": uia_out.get("completion_signal"),
            "window": uia_out.get("window"),
            "artifacts": artifacts,
        },
        artifacts=artifacts,
        error=combined_err,
        driver_used="uia",
    )


def _action_check_job_artifacts(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _, _, wb_dropoff = _resolve_dirs(context)
    job_id = params.get("job_id")
    include_previews = bool(params.get("include_previews", True))
    max_preview_chars = max(200, min(int(params.get("max_preview_chars", 4000)), 50000))

    if not job_id:
        jobs: list[dict[str, Any]] = []
        for entry in sorted(wb_dropoff.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not entry.is_dir():
                continue
            meta_file = entry / "job_meta.json"
            meta: dict[str, Any] = {}
            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    pass
            arts = _collect_artifacts(entry)
            jobs.append(
                {
                    "job_id": entry.name,
                    "job_dir": str(entry),
                    "status": meta.get("status", "unknown"),
                    "driver_used": meta.get("driver_used"),
                    "created_at": meta.get("created_at"),
                    "artifact_count": len(arts),
                    "done_marker": any((entry / m).exists() for m in _DONE_MARKERS),
                }
            )
        return _result(
            True,
            output={"dropoff_root": str(wb_dropoff), "job_count": len(jobs), "jobs": jobs[:50]},
            driver_used="dropoff",
        )

    safe_id = _sanitize_job_id(str(job_id))
    job_dir = (wb_dropoff / safe_id).resolve()
    if not job_dir.exists() or not job_dir.is_dir():
        return _result(False, error=f"未找到 WorkBuddy 任务目录: {job_dir}", driver_used="dropoff")

    meta: dict[str, Any] = {}
    meta_file = job_dir / "job_meta.json"
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    done_info: Any = None
    done_marker_found: str | None = None
    for marker in _DONE_MARKERS:
        mp = job_dir / marker
        if mp.exists():
            done_marker_found = marker
            raw = mp.read_text(encoding="utf-8", errors="replace")
            if marker.endswith(".json"):
                try:
                    done_info = json.loads(raw)
                except json.JSONDecodeError:
                    done_info = raw[:1000]
            else:
                done_info = raw[:1000]
            break

    artifact_paths = _collect_artifacts(job_dir)
    files_detail: list[dict[str, Any]] = []
    for ap in artifact_paths:
        p = Path(ap)
        try:
            size_bytes = p.stat().st_size
        except OSError:
            size_bytes = 0
        item: dict[str, Any] = {
            "name": p.name,
            "relative_path": str(p.relative_to(job_dir)),
            "path": ap,
            "size_bytes": size_bytes,
        }
        if include_previews and p.suffix.lower() in _PREVIEW_EXTS and size_bytes <= 2_000_000:
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
                item["preview"] = txt[:max_preview_chars]
                item["preview_truncated"] = len(txt) > max_preview_chars
            except OSError:
                pass
        files_detail.append(item)

    status = meta.get("status")
    if done_marker_found:
        status = "completed"
    elif not status:
        status = "has_artifacts" if artifact_paths else "pending"

    return _result(
        True,
        output={
            "job_id": safe_id,
            "job_dir": str(job_dir),
            "status": status,
            "done_marker": done_marker_found,
            "done_info": done_info,
            "meta": meta,
            "artifact_count": len(artifact_paths),
            "files": files_detail,
        },
        artifacts=artifact_paths,
        driver_used="dropoff",
    )


def execute(action: str, params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    ctx = context or {}

    if action == "dispatch_task":
        return _dispatch_impl(params, ctx, system_mode=False)
    if action == "check_job_artifacts":
        return _action_check_job_artifacts(params, ctx)
    if action == "dispatch_system_task":
        return _dispatch_impl(params, ctx, system_mode=True)

    return _result(False, error=f"workbuddy 不支持的动作: {action}")
