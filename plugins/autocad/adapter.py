"""AutoCAD headless CLI brick adapter powered by accoreconsole.exe (zero GUI, zero C: drive bloat)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
MAX_TIMEOUT_SECONDS = 180


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "cli",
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
    (runtime_dir / "cache" / "tmp").mkdir(parents=True, exist_ok=True)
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


def _discover_accoreconsole(context: dict[str, Any] | None = None) -> tuple[Path | None, str]:
    ctx = context or {}
    explicit = ctx.get("autocad_console_path") or os.environ.get("AUTOCAD_CONSOLE_PATH", "").strip()
    if explicit:
        p = Path(str(explicit))
        if p.exists() and p.is_file():
            return p.resolve(), "configured"

    # Search Windows Uninstall registry for Autodesk AutoCAD install locations
    if sys.platform == "win32":
        try:
            import winreg

            for hkey, sub in (
                (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
            ):
                try:
                    with winreg.OpenKey(hkey, sub) as parent:
                        idx = 0
                        while True:
                            try:
                                child_name = winreg.EnumKey(parent, idx)
                                idx += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(parent, child_name) as child:
                                    disp, _ = winreg.QueryValueEx(child, "DisplayName")
                                    if "autocad" not in str(disp).lower():
                                        continue
                                    inst, _ = winreg.QueryValueEx(child, "InstallLocation")
                                    cand = Path(str(inst).strip().strip('"')) / "accoreconsole.exe"
                                    if cand.exists() and cand.is_file():
                                        return cand.resolve(), str(disp)
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass

    # Fallback common non-C and Program Files AutoCAD locations
    fallback_dirs = [
        Path(r"D:\专业\AutoCAD 2020"),
        Path(r"D:\专业\AutoCAD 2022"),
        Path(r"D:\AutoCAD 2020"),
        Path(r"E:\AutoCAD 2020"),
    ]
    pf = os.environ.get("ProgramFiles")
    if pf:
        autodesk_root = Path(pf) / "Autodesk"
        if autodesk_root.exists():
            for child in sorted(autodesk_root.glob("AutoCAD*"), reverse=True):
                fallback_dirs.append(child)

    for folder in fallback_dirs:
        cand = folder / "accoreconsole.exe"
        if cand.exists() and cand.is_file():
            return cand.resolve(), folder.name

    return None, ""


def _decode_console_output(raw: bytes) -> str:
    if not raw:
        return ""
    # accoreconsole.exe on Windows outputs UTF-16LE (often without BOM)
    if b"\x00" in raw[:200]:
        try:
            return raw.decode("utf-16-le", errors="replace").replace("\x00", "")
        except Exception:
            pass
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _build_env(runtime_dir: Path) -> dict[str, str]:
    tmp_dir = runtime_dir / "cache" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    return env


def _run_accoreconsole(
    console_exe: Path,
    script_content: str,
    runtime_dir: Path,
    input_dwg: Path | None = None,
    timeout_sec: int = 90,
) -> tuple[int, str, str]:
    tmp_dir = runtime_dir / "cache" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    scr_file = tmp_dir / f"hollow_acad_{uuid.uuid4().hex[:10]}.scr"

    # Normalize CRLF line endings; AutoCAD scripts work reliably with ASCII / ANSI international commands
    normalized = script_content.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.endswith("\n"):
        normalized += "\n"
    crlf_text = normalized.replace("\n", "\r\n")
    # Use UTF-8 without BOM if non-ASCII text exists, else pure ASCII
    enc = "ascii" if crlf_text.isascii() else "utf-8"
    scr_file.write_bytes(crlf_text.encode(enc))

    cmd = [str(console_exe)]
    if input_dwg is not None:
        cmd.extend(["/i", str(input_dwg)])
    cmd.extend(["/s", str(scr_file)])

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(tmp_dir),
            env=_build_env(runtime_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=max(10, min(int(timeout_sec), MAX_TIMEOUT_SECONDS)),
            creationflags=creation_flags,
        )
        stdout = _decode_console_output(proc.stdout)
        stderr = _decode_console_output(proc.stderr)
        return proc.returncode, stdout, stderr
    finally:
        scr_file.unlink(missing_ok=True)


def _append_save_commands(lines: list[str], out_path: Path, dwg_version: str) -> None:
    lines.append("_.ZOOM _E")
    ext = out_path.suffix.lower()
    if ext == ".dxf":
        lines.append(f'_.DXFOUT "{out_path}" _V R12 6')
    else:
        lines.append(f'_.SAVEAS {dwg_version} "{out_path}"')
    lines.append("_.QUIT _Y")


def _build_geometry_script(
    shapes: list[dict[str, Any]],
    out_path: Path,
    add_centerlines: bool,
    dwg_version: str,
) -> tuple[str, int]:
    lines: list[str] = [
        "_.FILEDIA 0",
        "_.CMDDIA 0",
        "_.INSUNITS 4",
        "_.MEASUREMENT 1",
    ]
    if add_centerlines:
        lines.append("_-LAYER _M CENTER _C 1 CENTER ")
        lines.append("_-LAYER _S 0 ")

    entity_count = 0
    for item in shapes:
        if not isinstance(item, dict):
            continue
        stype = str(item.get("type", "")).strip().lower()
        layer = str(item.get("layer", "")).strip()
        if layer:
            lines.append(f"_-LAYER _M {layer} ")

        if stype == "circle":
            cx = float(item.get("cx", item.get("x", 0.0)))
            cy = float(item.get("cy", item.get("y", 0.0)))
            r = float(item.get("r", item.get("radius", 50.0)))
            if r <= 0:
                raise ValueError(f"圆半径必须大于 0，收到 r={r}")
            lines.append(f"_.CIRCLE {cx},{cy} {r}")
            entity_count += 1
            if add_centerlines:
                ext = r * 1.2
                lines.append("_-LAYER _S CENTER ")
                lines.append(f"_.LINE {cx - ext},{cy} {cx + ext},{cy} ")
                lines.append(f"_.LINE {cx},{cy - ext} {cx},{cy + ext} ")
                lines.append("_-LAYER _S 0 ")
                entity_count += 2
        elif stype == "line":
            x1 = float(item.get("x1", 0.0))
            y1 = float(item.get("y1", 0.0))
            x2 = float(item.get("x2", 100.0))
            y2 = float(item.get("y2", 0.0))
            lines.append(f"_.LINE {x1},{y1} {x2},{y2} ")
            entity_count += 1
        elif stype in ("rectangle", "rect"):
            x1 = float(item.get("x1", 0.0))
            y1 = float(item.get("y1", 0.0))
            x2 = float(item.get("x2", 100.0))
            y2 = float(item.get("y2", 50.0))
            lines.append(f"_.RECTANG {x1},{y1} {x2},{y2}")
            entity_count += 1
        elif stype == "text":
            x = float(item.get("x", 0.0))
            y = float(item.get("y", 0.0))
            h = float(item.get("height", 5.0))
            txt = str(item.get("text", "")).replace("\n", " ").strip()
            if txt:
                lines.append(f"_.TEXT {x},{y} {h} 0 {txt}")
                entity_count += 1
        else:
            raise ValueError(f"不支持的几何类型: {stype}（支持 circle/line/rectangle/text）")

        if layer:
            lines.append("_-LAYER _S 0 ")

    if entity_count == 0:
        raise ValueError("shapes 中没有可绘制的有效几何实体")

    _append_save_commands(lines, out_path, dwg_version)
    return "\n".join(lines) + "\n", entity_count


def health_check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    exe, label = _discover_accoreconsole(context)
    if exe:
        return {
            "available": True,
            "driver_mode": "cli",
            "details": f"已检测到 AutoCAD 无头命令行引擎 ({label}): {exe}",
        }
    return {
        "available": False,
        "driver_mode": "cli",
        "details": "未检测到 accoreconsole.exe，请安装 AutoCAD 或配置环境变量 AUTOCAD_CONSOLE_PATH。",
    }


def _action_draw_geometry(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    workspace_dir, runtime_dir = _resolve_dirs(context)
    exe, _ = _discover_accoreconsole(context)
    if not exe:
        return _result(False, error="未找到 AutoCAD accoreconsole.exe，无法执行无头绘图。")

    raw_out = str(params.get("output_path") or "").strip()
    shapes = params.get("shapes")
    if not raw_out or not isinstance(shapes, list) or not shapes:
        return _result(False, error="缺少必需参数 output_path 或非空 shapes 列表。")

    out_path = _resolve_path(raw_out, workspace_dir)
    if out_path.suffix.lower() not in (".dwg", ".dxf"):
        out_path = out_path.with_suffix(".dwg")

    if not _is_within(out_path, workspace_dir) and not context.get("approved"):
        return _result(False, error=f"安全限制：输出路径 {out_path} 必须位于工作区 {workspace_dir} 内。")

    overwrite = bool(params.get("overwrite", True))
    if out_path.exists():
        if not overwrite:
            return _result(False, error=f"目标图纸已存在且 overwrite=false：{out_path}")
        out_path.unlink()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    add_centerlines = bool(params.get("add_centerlines", False))
    dwg_version = str(params.get("dwg_version") or "2018")

    try:
        scr_text, entity_count = _build_geometry_script(shapes, out_path, add_centerlines, dwg_version)
    except ValueError as exc:
        return _result(False, error=str(exc))

    try:
        rc, stdout, stderr = _run_accoreconsole(exe, scr_text, runtime_dir, timeout_sec=90)
    except subprocess.TimeoutExpired:
        return _result(False, error="AutoCAD accoreconsole.exe 绘图超时（>90s）。")
    except OSError as exc:
        return _result(False, error=f"启动 accoreconsole.exe 失败: {exc}")

    if not out_path.exists() or out_path.stat().st_size == 0:
        return _result(
            False,
            output={"returncode": rc, "stdout_tail": stdout[-1500:], "stderr": stderr[-800:]},
            error=f"AutoCAD 脚本执行后未生成目标文件 {out_path}（returncode={rc}）。",
        )

    return _result(
        True,
        output={
            "output_path": str(out_path),
            "size_bytes": out_path.stat().st_size,
            "entities_drawn": entity_count,
            "dwg_version": dwg_version if out_path.suffix.lower() == ".dwg" else "DXF-R12",
            "returncode": rc,
            "console_tail": stdout[-800:],
        },
        artifacts=[str(out_path)],
        driver_used="cli",
    )


def _action_run_script(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    workspace_dir, runtime_dir = _resolve_dirs(context)
    exe, _ = _discover_accoreconsole(context)
    if not exe:
        return _result(False, error="未找到 AutoCAD accoreconsole.exe。")

    script_text = params.get("script_text")
    script_path_raw = params.get("script_path")
    if script_path_raw:
        sp = _resolve_path(str(script_path_raw), workspace_dir)
        if not sp.exists() or not sp.is_file():
            return _result(False, error=f"脚本文件不存在: {sp}")
        script_text = sp.read_text(encoding="utf-8", errors="replace")
    if not script_text or not str(script_text).strip():
        return _result(False, error="必须提供 script_text 或 script_path。")

    input_dwg: Path | None = None
    if params.get("input_dwg"):
        input_dwg = _resolve_path(str(params["input_dwg"]), workspace_dir)
        if not input_dwg.exists():
            return _result(False, error=f"输入图纸不存在: {input_dwg}")

    out_path: Path | None = None
    if params.get("output_path"):
        out_path = _resolve_path(str(params["output_path"]), workspace_dir)
        if not _is_within(out_path, workspace_dir) and not context.get("approved"):
            return _result(False, error=f"输出路径 {out_path} 超出工作区限制。")
        if out_path.exists():
            if not bool(params.get("overwrite", True)):
                return _result(False, error=f"目标文件已存在: {out_path}")
            out_path.unlink()
        out_path.parent.mkdir(parents=True, exist_ok=True)

    lines = ["_.FILEDIA 0", "_.CMDDIA 0", str(script_text).strip()]
    if out_path is not None:
        _append_save_commands(lines, out_path, str(params.get("dwg_version") or "2018"))
    elif "QUIT" not in str(script_text).upper():
        lines.append("_.QUIT _Y")

    try:
        rc, stdout, stderr = _run_accoreconsole(exe, "\n".join(lines) + "\n", runtime_dir, input_dwg=input_dwg)
    except subprocess.TimeoutExpired:
        return _result(False, error="AutoCAD 脚本执行超时。")

    artifacts: list[str] = []
    if out_path is not None:
        if not out_path.exists() or out_path.stat().st_size == 0:
            return _result(
                False,
                output={"returncode": rc, "console_tail": stdout[-1500:]},
                error=f"脚本执行结束但未产出目标文件 {out_path}。",
            )
        artifacts.append(str(out_path))

    return _result(
        True,
        output={
            "returncode": rc,
            "output_path": str(out_path) if out_path else None,
            "size_bytes": out_path.stat().st_size if out_path and out_path.exists() else None,
            "console_tail": stdout[-1000:],
            "stderr": stderr[-400:] if stderr else "",
        },
        artifacts=artifacts,
        driver_used="cli",
    )


def _action_convert_dxf_dwg(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    workspace_dir, runtime_dir = _resolve_dirs(context)
    exe, _ = _discover_accoreconsole(context)
    if not exe:
        return _result(False, error="未找到 AutoCAD accoreconsole.exe。")

    in_path = _resolve_path(str(params.get("input_path") or ""), workspace_dir)
    out_path = _resolve_path(str(params.get("output_path") or ""), workspace_dir)
    if not in_path.exists() or not in_path.is_file():
        return _result(False, error=f"源文件不存在: {in_path}")
    if not _is_within(out_path, workspace_dir) and not context.get("approved"):
        return _result(False, error=f"输出路径 {out_path} 必须位于工作区内。")

    if out_path.exists():
        if not bool(params.get("overwrite", True)):
            return _result(False, error=f"目标文件已存在: {out_path}")
        out_path.unlink()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    dwg_version = str(params.get("dwg_version") or "2018")
    lines = ["_.FILEDIA 0", "_.CMDDIA 0"]
    # For DXF input, _.DXFIN loads cleanly into a blank drawing; for DWG input, pass /i directly
    input_dwg_flag: Path | None = None
    if in_path.suffix.lower() == ".dxf":
        lines.append(f'_.DXFIN "{in_path}"')
    else:
        input_dwg_flag = in_path

    _append_save_commands(lines, out_path, dwg_version)
    try:
        rc, stdout, stderr = _run_accoreconsole(
            exe, "\n".join(lines) + "\n", runtime_dir, input_dwg=input_dwg_flag
        )
    except subprocess.TimeoutExpired:
        return _result(False, error="AutoCAD 格式转换超时。")

    if not out_path.exists() or out_path.stat().st_size == 0:
        return _result(
            False,
            output={"returncode": rc, "console_tail": stdout[-1500:]},
            error=f"转换失败，未产出目标文件 {out_path}。",
        )

    return _result(
        True,
        output={
            "input_path": str(in_path),
            "output_path": str(out_path),
            "size_bytes": out_path.stat().st_size,
            "returncode": rc,
        },
        artifacts=[str(out_path)],
        driver_used="cli",
    )


def _action_modify_external_dwg(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _, runtime_dir = _resolve_dirs(context)
    exe, _ = _discover_accoreconsole(context)
    if not exe:
        return _result(False, error="未找到 AutoCAD accoreconsole.exe。")

    target_dwg = Path(str(params.get("target_dwg") or "")).resolve()
    script_text = str(params.get("script_text") or "").strip()
    if not target_dwg.exists() or not target_dwg.is_file():
        return _result(False, error=f"外部 DWG 文件不存在: {target_dwg}")
    if not script_text:
        return _result(False, error="缺少必需参数: script_text")

    backup_path: Path | None = None
    if bool(params.get("backup_before_edit", True)):
        backup_path = target_dwg.with_suffix(target_dwg.suffix + ".bak")
        shutil.copy2(target_dwg, backup_path)

    lines = ["_.FILEDIA 0", "_.CMDDIA 0", script_text, "_.QSAVE", "_.QUIT _Y"]
    try:
        rc, stdout, stderr = _run_accoreconsole(exe, "\n".join(lines) + "\n", runtime_dir, input_dwg=target_dwg)
    except subprocess.TimeoutExpired:
        return _result(False, error="AutoCAD 修改外部 DWG 超时。")

    return _result(
        rc == 0,
        output={
            "target_dwg": str(target_dwg),
            "backup_path": str(backup_path) if backup_path else None,
            "returncode": rc,
            "console_tail": stdout[-1000:],
            "stderr": stderr[-400:] if stderr else "",
        },
        artifacts=[str(target_dwg)],
        error=None if rc == 0 else f"accoreconsole 返回非零退出码 {rc}",
        driver_used="cli",
    )


def execute(action: str, params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    handlers = {
        "draw_geometry": _action_draw_geometry,
        "run_script": _action_run_script,
        "convert_dxf_dwg": _action_convert_dxf_dwg,
        "modify_external_dwg": _action_modify_external_dwg,
    }
    fn = handlers.get(action)
    if not fn:
        return _result(False, error=f"autocad 积木不支持动作: {action}")
    return fn(params or {}, context or {})
