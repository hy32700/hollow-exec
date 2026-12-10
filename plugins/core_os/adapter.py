"""core_os brick adapter: workspace-safe filesystem operations, UTF-8 PowerShell, and Python runner."""

from __future__ import annotations

import base64
import fnmatch
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(DEFAULT_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(DEFAULT_PROJECT_ROOT))

from core.app_policy import ALLOWED_AI_SUMMARY, check_action_policy  # noqa: E402

MAX_TIMEOUT_SECONDS = 300
MAX_OUTPUT_CHARS = 50000


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "python",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "output": output,
        "artifacts": artifacts or [],
        "error": error,
        "driver_used": driver_used,
    }


def _resolve_dirs(context: dict[str, Any] | None) -> tuple[Path, Path]:
    ctx = context or {}
    workspace_dir = Path(ctx.get("workspace_dir") or (DEFAULT_PROJECT_ROOT / "workspace")).resolve()
    runtime_dir = Path(ctx.get("runtime_dir") or (DEFAULT_PROJECT_ROOT / "runtime")).resolve()
    workspace_dir.mkdir(parents=True, exist_ok=True)
    return workspace_dir, runtime_dir


def _is_within(target: Path, parent: Path) -> bool:
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _resolve_path(raw_path: str, workspace_dir: Path) -> Path:
    cleaned = (raw_path or "").strip()
    if cleaned.lower() in ("", ".", "workspace", "workspace_dir", "./workspace"):
        return workspace_dir.resolve()
    p = Path(cleaned)
    if not p.is_absolute():
        if p.parts and p.parts[0].lower() in (workspace_dir.name.lower(), "workspace_dir"):
            p = Path(*p.parts[1:]) if len(p.parts) > 1 else Path(".")
        p = workspace_dir / p
    return p.resolve()


def _is_protected_system_path(target: Path) -> bool:
    resolved = target.resolve()
    # Drive root (e.g. C:\, D:\, E:\) or project root itself
    if resolved == resolved.parent:
        return True
    if resolved == DEFAULT_PROJECT_ROOT.resolve():
        return True
    lower = str(resolved).lower().rstrip("\\/")
    for env_key in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "USERPROFILE"):
        env_val = os.environ.get(env_key)
        if env_val and lower == str(Path(env_val).resolve()).lower().rstrip("\\/"):
            return True
    return False


def _build_safe_env(runtime_dir: Path) -> dict[str, str]:
    cache_dir = runtime_dir / "cache"
    pip_cache = cache_dir / "pip"
    hf_cache = cache_dir / "hf"
    tmp_dir = cache_dir / "tmp"
    pw_dir = runtime_dir / "playwright"
    for d in (pip_cache, hf_cache, tmp_dir, pw_dir):
        d.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PIP_CACHE_DIR"] = str(pip_cache)
    env["HF_HOME"] = str(hf_cache)
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(pw_dir)
    env["TMP"] = str(tmp_dir)
    env["TEMP"] = str(tmp_dir)
    return env


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]", True


def _clamp_timeout(raw: Any, default: int = 30) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = default
    return max(1, min(val, MAX_TIMEOUT_SECONDS))


def health_check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    workspace_dir, runtime_dir = _resolve_dirs(context)
    ps_exe = shutil.which("powershell.exe") or shutil.which("powershell")
    details = (
        f"Python {sys.version.split()[0]} ready; "
        f"workspace={workspace_dir}; "
        f"runtime={runtime_dir}; "
        f"powershell={'ok' if ps_exe else 'not found'}"
    )
    return {
        "available": True,
        "driver_mode": "python",
        "details": details,
    }


def _action_list_dir(params: dict[str, Any], workspace_dir: Path) -> dict[str, Any]:
    raw_path = str(params.get("path") or ".")
    recursive = bool(params.get("recursive", False))
    pattern = params.get("pattern")
    max_entries = max(1, min(int(params.get("max_entries", 200)), 2000))

    target = _resolve_path(raw_path, workspace_dir)
    if not target.exists():
        return _result(False, error=f"目录不存在: {target}")
    if not target.is_dir():
        return _result(False, error=f"目标路径不是目录: {target}")

    entries: list[dict[str, Any]] = []
    truncated = False
    iterator = target.rglob("*") if recursive else target.iterdir()
    for item in sorted(iterator, key=lambda p: (not p.is_dir(), str(p).lower())):
        if pattern and not fnmatch.fnmatch(item.name, str(pattern)):
            continue
        if len(entries) >= max_entries:
            truncated = True
            break
        try:
            st = item.stat()
            size_bytes = st.st_size if item.is_file() else 0
            mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        except OSError:
            size_bytes = 0
            mtime = ""
        try:
            rel = str(item.relative_to(target))
        except ValueError:
            rel = item.name
        entries.append(
            {
                "name": item.name,
                "relative_path": rel,
                "path": str(item),
                "type": "dir" if item.is_dir() else "file",
                "size_bytes": size_bytes,
                "modified_at": mtime,
            }
        )

    return _result(
        True,
        output={
            "directory": str(target),
            "count": len(entries),
            "truncated": truncated,
            "entries": entries,
        },
    )


def _action_read_file(params: dict[str, Any], workspace_dir: Path) -> dict[str, Any]:
    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if not target.exists():
        return _result(False, error=f"文件不存在: {target}")
    if not target.is_file():
        return _result(False, error=f"目标路径不是文件: {target}")

    preferred_encoding = str(params.get("encoding") or "utf-8")
    max_chars = max(100, min(int(params.get("max_chars", MAX_OUTPUT_CHARS)), 500000))
    start_line = params.get("start_line")
    end_line = params.get("end_line")

    used_encoding = preferred_encoding
    raw_bytes = target.read_bytes()
    content: str | None = None
    for enc in (preferred_encoding, "utf-8-sig", "utf-8", "gb18030"):
        try:
            content = raw_bytes.decode(enc)
            used_encoding = enc
            break
        except UnicodeDecodeError:
            continue
    if content is None:
        content = raw_bytes.decode(preferred_encoding, errors="replace")
        used_encoding = f"{preferred_encoding}(replace)"

    lines = content.splitlines()
    total_lines = len(lines)
    if start_line is not None or end_line is not None:
        s = max(1, int(start_line)) if start_line is not None else 1
        e = min(total_lines, int(end_line)) if end_line is not None else total_lines
        content = "\n".join(lines[s - 1 : e])

    text, truncated = _truncate(content, max_chars)
    return _result(
        True,
        output={
            "path": str(target),
            "encoding": used_encoding,
            "size_bytes": len(raw_bytes),
            "total_lines": total_lines,
            "truncated": truncated,
            "content": text,
        },
    )


def _write_text_file(
    params: dict[str, Any],
    workspace_dir: Path,
    allow_outside_workspace: bool,
) -> dict[str, Any]:
    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    if "content" not in params or params["content"] is None:
        return _result(False, error="缺少必需参数: content")

    content = str(params["content"])
    mode = str(params.get("mode") or "overwrite").lower()
    if mode not in ("overwrite", "append"):
        return _result(False, error=f"不支持的写入模式: {mode}（仅支持 overwrite 或 append）")
    encoding = str(params.get("encoding") or "utf-8")
    create_dirs = bool(params.get("create_dirs", True))

    target = _resolve_path(str(raw_path), workspace_dir)
    inside = _is_within(target, workspace_dir)
    if not inside and not allow_outside_workspace:
        return _result(
            False,
            error=(
                f"拒绝写入工作区外部路径 '{target}'（当前工作区：{workspace_dir}）。"
                "若确实需要修改外部文件，请改用需人工确认的动作 overwrite_outside_workspace。"
            ),
        )

    if _is_protected_system_path(target):
        return _result(False, error=f"拒绝修改受保护的系统路径: {target}")

    if create_dirs:
        target.parent.mkdir(parents=True, exist_ok=True)
    elif not target.parent.exists():
        return _result(False, error=f"父目录不存在且 create_dirs=false: {target.parent}")

    existed = target.exists()
    file_mode = "a" if mode == "append" else "w"
    with target.open(file_mode, encoding=encoding, newline="\n") as fh:
        fh.write(content)

    size_bytes = target.stat().st_size
    return _result(
        True,
        output={
            "path": str(target),
            "mode": mode,
            "overwrote_existing": existed and mode == "overwrite",
            "inside_workspace": inside,
            "bytes_written": len(content.encode(encoding, errors="replace")),
            "total_size_bytes": size_bytes,
        },
        artifacts=[str(target)],
    )


def _action_delete_path(params: dict[str, Any], workspace_dir: Path) -> dict[str, Any]:
    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    recursive = bool(params.get("recursive", False))

    target = _resolve_path(str(raw_path), workspace_dir)
    if _is_protected_system_path(target) or target == workspace_dir.resolve():
        return _result(False, error=f"拒绝删除受保护的根目录或工作区根目录: {target}")
    if not target.exists():
        return _result(False, error=f"目标路径不存在: {target}")

    if target.is_dir():
        has_children = any(target.iterdir())
        if has_children and not recursive:
            return _result(
                False,
                error=f"目录非空: {target}。若需递归删除，请显式设置 recursive=true。",
            )
        shutil.rmtree(target)
        deleted_type = "dir"
    else:
        target.unlink()
        deleted_type = "file"

    return _result(
        True,
        output={
            "deleted_path": str(target),
            "type": deleted_type,
            "inside_workspace": _is_within(target, workspace_dir),
        },
    )


def _action_run_powershell(
    params: dict[str, Any],
    workspace_dir: Path,
    runtime_dir: Path,
) -> dict[str, Any]:
    command = params.get("command")
    if not command or not str(command).strip():
        return _result(False, error="缺少必需参数: command")

    cwd_raw = params.get("cwd")
    cwd = _resolve_path(str(cwd_raw), workspace_dir) if cwd_raw else workspace_dir
    if not cwd.exists() or not cwd.is_dir():
        return _result(False, error=f"工作目录不存在: {cwd}")

    timeout = _clamp_timeout(params.get("timeout_seconds"), default=30)
    ps_exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps_exe:
        return _result(False, error="未找到 powershell.exe，无法执行 PowerShell 命令。")

    utf8_prologue = (
        "$utf8 = New-Object System.Text.UTF8Encoding($false)\n"
        "[Console]::InputEncoding = $utf8\n"
        "[Console]::OutputEncoding = $utf8\n"
        "$OutputEncoding = $utf8\n"
    )
    full_script = utf8_prologue + str(command)
    encoded = base64.b64encode(full_script.encode("utf-16-le")).decode("ascii")

    env = _build_safe_env(runtime_dir)
    try:
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
        stderr = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
        return _result(
            False,
            output={"cwd": str(cwd), "stdout": stdout[:4000], "stderr": stderr[:4000], "timeout_seconds": timeout},
            error=f"PowerShell 命令执行超时（>{timeout}s）。",
            driver_used="powershell",
        )

    stdout_text, out_trunc = _truncate(proc.stdout.decode("utf-8", errors="replace"))
    stderr_text, err_trunc = _truncate(proc.stderr.decode("utf-8", errors="replace"))
    ok = proc.returncode == 0
    return _result(
        ok,
        output={
            "cwd": str(cwd),
            "returncode": proc.returncode,
            "stdout": stdout_text,
            "stderr": stderr_text,
            "truncated": out_trunc or err_trunc,
        },
        error=None if ok else (stderr_text.strip() or f"PowerShell 退出码 {proc.returncode}"),
        driver_used="powershell",
    )


def _action_run_python_script(
    params: dict[str, Any],
    workspace_dir: Path,
    runtime_dir: Path,
    context: dict[str, Any],
) -> dict[str, Any]:
    script_path_raw = params.get("script_path")
    inline_code = params.get("code")
    if not script_path_raw and not inline_code:
        return _result(False, error="必须提供 script_path 或 code 参数之一。")

    cwd_raw = params.get("cwd")
    cwd = _resolve_path(str(cwd_raw), workspace_dir) if cwd_raw else workspace_dir
    if not _is_within(cwd, workspace_dir) and not context.get("approved"):
        return _result(
            False,
            error=f"run_python_script 的工作目录必须在 workspace_dir 内（当前请求：{cwd}）。外部路径操作请改用需确认的 run_powershell。",
        )
    if not cwd.exists() or not cwd.is_dir():
        return _result(False, error=f"工作目录不存在: {cwd}")

    raw_args = params.get("args") or []
    cli_args = [str(a) for a in raw_args] if isinstance(raw_args, list) else [str(raw_args)]
    timeout = _clamp_timeout(params.get("timeout_seconds"), default=45)
    env = _build_safe_env(runtime_dir)

    temp_script: Path | None = None
    try:
        if script_path_raw:
            script_path = _resolve_path(str(script_path_raw), workspace_dir)
            if not _is_within(script_path, workspace_dir) and not context.get("approved"):
                return _result(
                    False,
                    error=(
                        f"脚本 '{script_path}' 位于工作区外部。"
                        "安全动作 run_python_script 仅允许直接执行工作区内脚本；请先复制到 workspace 或通过人工确认的 run_powershell 运行。"
                    ),
                )
            if not script_path.exists() or not script_path.is_file():
                return _result(False, error=f"Python 脚本不存在: {script_path}")
            cmd = [sys.executable, "-X", "utf8", str(script_path), *cli_args]
            target_label = str(script_path)
        else:
            tmp_dir = runtime_dir / "cache" / "tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            temp_script = tmp_dir / f"inline_{uuid.uuid4().hex[:8]}.py"
            temp_script.write_text(str(inline_code), encoding="utf-8")
            cmd = [sys.executable, "-X", "utf8", str(temp_script), *cli_args]
            target_label = "<inline_code>"

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
            stderr = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
            return _result(
                False,
                output={"script": target_label, "cwd": str(cwd), "stdout": stdout[:4000], "stderr": stderr[:4000]},
                error=f"Python 脚本执行超时（>{timeout}s）。",
            )

        stdout_text, out_trunc = _truncate(proc.stdout.decode("utf-8", errors="replace"))
        stderr_text, err_trunc = _truncate(proc.stderr.decode("utf-8", errors="replace"))
        ok = proc.returncode == 0
        return _result(
            ok,
            output={
                "script": target_label,
                "cwd": str(cwd),
                "returncode": proc.returncode,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "truncated": out_trunc or err_trunc,
            },
            error=None if ok else (stderr_text.strip() or f"Python 脚本退出码 {proc.returncode}"),
        )
    finally:
        if temp_script and temp_script.exists():
            try:
                temp_script.unlink()
            except OSError:
                pass


def execute(action: str, params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    ctx = context or {}
    workspace_dir, runtime_dir = _resolve_dirs(ctx)

    if action == "list_dir":
        return _action_list_dir(params, workspace_dir)
    if action == "read_file":
        return _action_read_file(params, workspace_dir)
    if action == "write_file":
        return _write_text_file(params, workspace_dir, allow_outside_workspace=False)
    if action == "overwrite_outside_workspace":
        return _write_text_file(params, workspace_dir, allow_outside_workspace=True)
    if action == "delete_path":
        return _action_delete_path(params, workspace_dir)
    if action == "run_powershell":
        pol = check_action_policy("core_os", action, params, config=ctx.get("config"))
        if not pol.allowed:
            return _result(
                False,
                output={"policy_blocked": True, "policy_status": "blocked", "matched_app": pol.matched_app, "allowed_ai_apps": ALLOWED_AI_SUMMARY},
                error=pol.reason,
                driver_used="app_policy_guard",
            )
        return _action_run_powershell(params, workspace_dir, runtime_dir)
    if action == "run_python_script":
        pol = check_action_policy("core_os", action, params, config=ctx.get("config"))
        if not pol.allowed:
            return _result(
                False,
                output={"policy_blocked": True, "policy_status": "blocked", "matched_app": pol.matched_app, "allowed_ai_apps": ALLOWED_AI_SUMMARY},
                error=pol.reason,
                driver_used="app_policy_guard",
            )
        return _action_run_python_script(params, workspace_dir, runtime_dir, ctx)

    return _result(False, error=f"core_os 不支持的动作: {action}")
