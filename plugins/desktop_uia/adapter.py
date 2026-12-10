"""desktop_uia brick adapter: zero-VRAM Windows UIAutomation control-tree driver.

Supports optional `uiautomation` / `pywinauto` packages with a built-in zero-dependency
Windows PowerShell .NET `System.Windows.Automation` driver so it works out-of-the-box on Windows.
"""

from __future__ import annotations

import base64
import ctypes
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Optional

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(DEFAULT_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(DEFAULT_PROJECT_ROOT))

from core.app_policy import (  # noqa: E402
    ALLOWED_AI_SUMMARY,
    check_action_policy,
    check_hotkey_policy,
    classify_app_name,
    normalize_hotkey,
)

_DPI_AWARE_DONE = False

# Win32 SendInput constants & structs
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_GA_ROOT = 2
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": 0x5B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    _VK_MAP[_d] = ord(_d)


def ensure_dpi_aware() -> bool:
    """Force Per-Monitor DPI Awareness before querying screen metrics or moving the cursor."""
    global _DPI_AWARE_DONE
    if _DPI_AWARE_DONE or sys.platform != "win32":
        return _DPI_AWARE_DONE
    try:
        user32 = ctypes.windll.user32
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        elif hasattr(ctypes.windll, "shcore"):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        else:
            user32.SetProcessDPIAware()
        _DPI_AWARE_DONE = True
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _DPI_AWARE_DONE = True
        except Exception:  # noqa: BLE001
            pass
    return _DPI_AWARE_DONE


def get_screen_metrics(context: Optional[dict[str, Any]] = None) -> dict[str, int]:
    """Return DPI-aware primary screen size and virtual desktop bounding box."""
    ctx = context or {}
    override = ctx.get("test_screen_size")
    if isinstance(override, (list, tuple)) and len(override) == 2:
        sw, sh = int(override[0]), int(override[1])
        return {"screen_w": sw, "screen_h": sh, "v_left": 0, "v_top": 0, "v_width": sw, "v_height": sh}

    if sys.platform != "win32":
        return {"screen_w": 1920, "screen_h": 1080, "v_left": 0, "v_top": 0, "v_width": 1920, "v_height": 1080}

    ensure_dpi_aware()
    user32 = ctypes.windll.user32
    sw = max(1, int(user32.GetSystemMetrics(0)))
    sh = max(1, int(user32.GetSystemMetrics(1)))
    v_left = int(user32.GetSystemMetrics(76))
    v_top = int(user32.GetSystemMetrics(77))
    v_width = max(sw, int(user32.GetSystemMetrics(78)))
    v_height = max(sh, int(user32.GetSystemMetrics(79)))
    return {
        "screen_w": sw,
        "screen_h": sh,
        "v_left": v_left,
        "v_top": v_top,
        "v_width": v_width,
        "v_height": v_height,
    }


def resolve_screen_xy(
    x: Any,
    y: Any,
    *,
    coord_space: str = "px",
    context: Optional[dict[str, Any]] = None,
) -> tuple[int, int, dict[str, int]]:
    """Convert and validate screen coordinates in 'px' (default) or 'norm_1000' against DPI screen bounds."""
    if x is None or y is None:
        raise ValueError("缺少必需坐标参数 x 或 y。")
    try:
        fx = float(x)
        fy = float(y)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"坐标必须是数字：x={x!r}, y={y!r}") from exc

    metrics = get_screen_metrics(context)
    sw = metrics["screen_w"]
    sh = metrics["screen_h"]
    v_left = metrics["v_left"]
    v_top = metrics["v_top"]
    v_right = v_left + metrics["v_width"] - 1
    v_bottom = v_top + metrics["v_height"] - 1

    space = str(coord_space or "px").strip().lower()
    if space == "norm_1000":
        if fx < 0 or fx > 1000 or fy < 0 or fy > 1000:
            raise ValueError(f"归一化坐标越界（允许 0~1000）：x={fx}, y={fy}")
        px = max(0, min(sw - 1, int(round((fx / 1000.0) * sw))))
        py = max(0, min(sh - 1, int(round((fy / 1000.0) * sh))))
        return px, py, metrics
    if space != "px":
        raise ValueError(f"不支持的坐标系 coord_space='{space}'（仅支持 'px' 或 'norm_1000'）。")

    px = int(round(fx))
    py = int(round(fy))
    if px < v_left or px > v_right or py < v_top or py > v_bottom:
        raise ValueError(
            f"屏幕物理坐标 ({px}, {py}) 超出合法范围 "
            f"[{v_left}..{v_right}] x [{v_top}..{v_bottom}]（主屏 {sw}x{sh}）。"
        )
    return px, py, metrics


def _inspect_hwnd_info(hwnd: int) -> dict[str, Any]:
    """Query Win32 HWND title and process name safely without spawning PowerShell."""
    if sys.platform != "win32" or not hwnd:
        return {"handle": 0, "title": "", "pid": 0, "process_name": ""}
    try:
        user32 = ctypes.windll.user32
        root = user32.GetAncestor(wintypes.HWND(hwnd), _GA_ROOT) or hwnd
        length = user32.GetWindowTextLengthW(wintypes.HWND(root))
        buf = ctypes.create_unicode_buffer(max(1, length + 2))
        user32.GetWindowTextW(wintypes.HWND(root), buf, len(buf))
        title = buf.value.strip()
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(root), ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            try:
                import psutil  # type: ignore[import-not-found]

                proc_name = psutil.Process(int(pid.value)).name()
            except Exception:  # noqa: BLE001
                proc_name = ""
        return {"handle": int(root), "title": title, "pid": int(pid.value), "process_name": proc_name}
    except Exception:  # noqa: BLE001
        return {"handle": int(hwnd), "title": "", "pid": 0, "process_name": ""}


def inspect_window_at_point(px: int, py: int, context: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    ctx = context or {}
    override = ctx.get("test_window_at_point")
    if callable(override):
        return dict(override(px, py))
    if isinstance(override, dict):
        return dict(override)
    if sys.platform != "win32":
        return {"handle": 0, "title": "", "pid": 0, "process_name": ""}
    ensure_dpi_aware()
    pt = wintypes.POINT(int(px), int(py))
    hwnd = ctypes.windll.user32.WindowFromPoint(pt)
    return _inspect_hwnd_info(int(hwnd))


def inspect_foreground_window(context: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    ctx = context or {}
    override = ctx.get("test_foreground_window")
    if callable(override):
        return dict(override())
    if isinstance(override, dict):
        return dict(override)
    if sys.platform != "win32":
        return {"handle": 0, "title": "", "pid": 0, "process_name": ""}
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    return _inspect_hwnd_info(int(hwnd))


def _send_mouse_flags(flags: list[int]) -> None:
    arr = (_INPUT * len(flags))()
    for i, fl in enumerate(flags):
        arr[i].type = _INPUT_MOUSE
        arr[i].union.mi = _MOUSEINPUT(0, 0, 0, fl, 0, 0)
    ctypes.windll.user32.SendInput(len(flags), ctypes.byref(arr), ctypes.sizeof(_INPUT))


def _send_vk_chord(vks: list[int]) -> None:
    """Press all virtual keys in order, then release in reverse order via Win32 SendInput."""
    events: list[tuple[int, int]] = [(vk, 0) for vk in vks] + [(vk, _KEYEVENTF_KEYUP) for vk in reversed(vks)]
    arr = (_INPUT * len(events))()
    for i, (vk, fl) in enumerate(events):
        arr[i].type = _INPUT_KEYBOARD
        arr[i].union.ki = _KEYBDINPUT(vk, 0, fl, 0, 0)
    ctypes.windll.user32.SendInput(len(events), ctypes.byref(arr), ctypes.sizeof(_INPUT))


def _set_clipboard_unicode(text: str) -> None:
    """Write UTF-16LE Unicode text to the Windows clipboard safely (supports Chinese)."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE

    data = text.encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        raise RuntimeError("无法打开 Windows 剪贴板（可能正被其他进程占用）。")
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        if not hmem:
            raise RuntimeError("剪贴板 GlobalAlloc 分配内存失败。")
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            raise RuntimeError("剪贴板 GlobalLock 失败。")
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(_CF_UNICODETEXT, hmem):
            raise RuntimeError("剪贴板 SetClipboardData 失败。")
    finally:
        user32.CloseClipboard()


def _policy_block_response(reason: str, matched_app: Optional[str] = None) -> dict[str, Any]:
    return _result(
        False,
        output={
            "policy_blocked": True,
            "policy_status": "blocked",
            "matched_app": matched_app,
            "allowed_ai_apps": ALLOWED_AI_SUMMARY,
        },
        error=reason,
        driver_used="app_policy_guard",
    )


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "powershell_dotnet_uia",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "output": output,
        "artifacts": artifacts or [],
        "error": error,
        "driver_used": driver_used,
    }


def _runtime_tmp_env(context: dict[str, Any] | None) -> dict[str, str]:
    ctx = context or {}
    runtime_dir = Path(ctx.get("runtime_dir") or (DEFAULT_PROJECT_ROOT / "runtime")).resolve()
    tmp_dir = runtime_dir / "cache" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["TMP"] = str(tmp_dir)
    env["TEMP"] = str(tmp_dir)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _ps_exe() -> str | None:
    return shutil.which("powershell.exe") or shutil.which("powershell")


def _run_ps_json(script_body: str, payload: dict[str, Any], context: dict[str, Any] | None, timeout: int = 30) -> dict[str, Any]:
    """Run a .NET System.Windows.Automation PowerShell snippet passing JSON via base64 payload."""
    if sys.platform != "win32":
        return {"ok": False, "error": "desktop_uia 仅支持 Windows 平台。"}

    ps = _ps_exe()
    if not ps:
        return {"ok": False, "error": "未找到 powershell.exe，无法运行 .NET UIAutomation 驱动。"}

    payload_b64 = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
    full_script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$utf8 = New-Object System.Text.UTF8Encoding($false)\n"
        "[Console]::InputEncoding = $utf8\n"
        "[Console]::OutputEncoding = $utf8\n"
        "$OutputEncoding = $utf8\n"
        "Add-Type -AssemblyName UIAutomationClient\n"
        "Add-Type -AssemblyName UIAutomationTypes\n"
        f"$payloadJson = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{payload_b64}'))\n"
        "$p = $payloadJson | ConvertFrom-Json\n"
        "function Emit-Json($obj) {\n"
        "  $json = $obj | ConvertTo-Json -Depth 10 -Compress\n"
        "  [Console]::Out.WriteLine($json)\n"
        "}\n"
        "try {\n"
        + script_body
        + "\n} catch {\n"
        "  Emit-Json @{ ok = $false; error = $_.Exception.Message }\n"
        "}\n"
    )
    encoded = base64.b64encode(full_script.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True,
            timeout=timeout,
            env=_runtime_tmp_env(context),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Windows UIAutomation 调用超时（>{timeout}s）。"}

    stdout = proc.stdout.decode("utf-8", errors="replace").strip()
    stderr = proc.stderr.decode("utf-8", errors="replace").strip()
    if not stdout:
        return {"ok": False, "error": stderr or f"PowerShell UIA 无输出（退出码 {proc.returncode}）"}

    # Take last valid JSON line in case PowerShell emitted warnings
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"ok": False, "error": f"解析 UIA JSON 失败: {stdout[:400]} | stderr: {stderr[:300]}"}


_FIND_WINDOW_PS_HELPER = r"""
function Get-ProcName($pidVal) {
    try { return (Get-Process -Id $pidVal -ErrorAction Stop).ProcessName } catch { return "" }
}

function Find-TargetWindow($p) {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
    $wantHandle = if ($null -ne $p.handle) { [int64]$p.handle } else { 0 }
    $wantTitle = if ($p.window_title) { [string]$p.window_title } else { "" }
    $wantProc = if ($p.process_name) { [string]$p.process_name } else { "" }

    foreach ($w in $wins) {
        try {
            $h = [int64]$w.Current.NativeWindowHandle
            $name = [string]$w.Current.Name
            $pidVal = [int]$w.Current.ProcessId
            $pname = Get-ProcName $pidVal
            if ($wantHandle -ne 0 -and $h -eq $wantHandle) {
                return @{ element = $w; title = $name; handle = $h; pid = $pidVal; process_name = $pname }
            }
            if ($wantHandle -eq 0) {
                $titleOk = (-not $wantTitle) -or ($name.IndexOf($wantTitle, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
                $procOk = (-not $wantProc) -or ($pname.IndexOf($wantProc, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
                if ($titleOk -and $procOk -and ($wantTitle -or $wantProc)) {
                    return @{ element = $w; title = $name; handle = $h; pid = $pidVal; process_name = $pname }
                }
            }
        } catch {}
    }
    return $null
}

function Find-TargetControl($winElem, $p) {
    $wantId = if ($p.automation_id) { [string]$p.automation_id } else { "" }
    $wantName = if ($p.control_name) { [string]$p.control_name } else { "" }
    $wantType = if ($p.control_type) { [string]$p.control_type } else { "" }
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $queue = New-Object System.Collections.Generic.Queue[object]
    $queue.Enqueue(@{ el = $winElem; depth = 0 })
    $visited = 0
    while ($queue.Count -gt 0 -and $visited -lt 600) {
        $node = $queue.Dequeue()
        $el = $node.el
        $depth = $node.depth
        $visited++
        if ($depth -gt 0) {
            try {
                $aid = [string]$el.Current.AutomationId
                $cname = [string]$el.Current.Name
                $ctype = ([string]$el.Current.ControlType.ProgrammaticName) -replace '^ControlType\.', ''
                $idOk = (-not $wantId) -or ($aid -eq $wantId)
                $nameOk = (-not $wantName) -or ($cname.IndexOf($wantName, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
                $typeOk = (-not $wantType) -or ($ctype.Equals($wantType, [System.StringComparison]::OrdinalIgnoreCase))
                if ($idOk -and $nameOk -and $typeOk) {
                    return @{ element = $el; name = $cname; automation_id = $aid; control_type = $ctype }
                }
            } catch {}
        }
        if ($depth -lt 8) {
            try {
                $child = $walker.GetFirstChild($el)
                while ($null -ne $child) {
                    $queue.Enqueue(@{ el = $child; depth = $depth + 1 })
                    $child = $walker.GetNextSibling($child)
                }
            } catch {}
        }
    }
    return $null
}
"""


def health_check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    if sys.platform != "win32":
        return {
            "available": False,
            "driver_mode": "uia",
            "details": f"当前平台 {sys.platform} 非 Windows，UIAutomation 不可用。",
        }

    has_uia_pkg = importlib.util.find_spec("uiautomation") is not None
    has_pywinauto = importlib.util.find_spec("pywinauto") is not None
    ps = _ps_exe()

    backends: list[str] = []
    if has_uia_pkg:
        backends.append("uiautomation")
    if has_pywinauto:
        backends.append("pywinauto")
    if ps:
        backends.append("powershell_dotnet_uia (零依赖内置)")

    return {
        "available": bool(backends),
        "driver_mode": "uia",
        "details": (
            f"Windows UIA 就绪（零视觉显存）；可用驱动: {', '.join(backends)}"
            if backends
            else "未检测到可用 Windows UIA 驱动。"
        ),
    }


def _try_uiautomation_list_windows(params: dict[str, Any]) -> dict[str, Any] | None:
    if importlib.util.find_spec("uiautomation") is None:
        return None
    try:
        import uiautomation as auto  # type: ignore[import-not-found]

        title_filter = str(params.get("title_contains") or "").lower()
        max_windows = max(1, min(int(params.get("max_windows", 50)), 200))
        include_min = bool(params.get("include_minimized", True))
        root = auto.GetRootControl()
        windows: list[dict[str, Any]] = []
        for ctrl in root.GetChildren():
            if len(windows) >= max_windows:
                break
            name = (ctrl.Name or "").strip()
            if not name:
                continue
            if title_filter and title_filter not in name.lower():
                continue
            if not include_min and getattr(ctrl, "IsOffscreen", False):
                continue
            rect = ctrl.BoundingRectangle
            windows.append(
                {
                    "title": name,
                    "handle": int(ctrl.NativeWindowHandle),
                    "pid": int(ctrl.ProcessId),
                    "process_name": "",
                    "class_name": str(ctrl.ClassName or ""),
                    "is_offscreen": bool(getattr(ctrl, "IsOffscreen", False)),
                    "bounds": {
                        "left": int(rect.left),
                        "top": int(rect.top),
                        "width": int(rect.width()),
                        "height": int(rect.height()),
                    },
                }
            )
        return _result(
            True,
            output={"windows": _tag_windows_policy(windows, None), "count": len(windows)},
            driver_used="uiautomation",
        )
    except Exception:
        return None


def _action_list_windows(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if not params.get("process_name"):
        pkg_res = _try_uiautomation_list_windows(params)
        if pkg_res is not None:
            return pkg_res

    script = _FIND_WINDOW_PS_HELPER + r"""
$root = [System.Windows.Automation.AutomationElement]::RootElement
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
$titleFilter = if ($p.title_contains) { [string]$p.title_contains } else { "" }
$procFilter = if ($p.process_name) { [string]$p.process_name } else { "" }
$includeMin = [bool]$p.include_minimized
$maxWins = [int]$p.max_windows
$items = New-Object System.Collections.ArrayList

foreach ($w in $wins) {
    if ($items.Count -ge $maxWins) { break }
    try {
        $name = [string]$w.Current.Name
        if ([string]::IsNullOrWhiteSpace($name)) { continue }
        $isOff = [bool]$w.Current.IsOffscreen
        if ((-not $includeMin) -and $isOff) { continue }
        $pidVal = [int]$w.Current.ProcessId
        $pname = Get-ProcName $pidVal
        if ($titleFilter -and ($name.IndexOf($titleFilter, [System.StringComparison]::OrdinalIgnoreCase) -lt 0)) { continue }
        if ($procFilter -and ($pname.IndexOf($procFilter, [System.StringComparison]::OrdinalIgnoreCase) -lt 0)) { continue }
        $rect = $w.Current.BoundingRectangle
        $bounds = @{
            left = if ([double]::IsInfinity($rect.Left) -or [double]::IsNaN($rect.Left)) { 0 } else { [int]$rect.Left }
            top = if ([double]::IsInfinity($rect.Top) -or [double]::IsNaN($rect.Top)) { 0 } else { [int]$rect.Top }
            width = if ([double]::IsInfinity($rect.Width) -or [double]::IsNaN($rect.Width)) { 0 } else { [int]$rect.Width }
            height = if ([double]::IsInfinity($rect.Height) -or [double]::IsNaN($rect.Height)) { 0 } else { [int]$rect.Height }
        }
        [void]$items.Add([PSCustomObject]@{
            title = $name
            handle = [int64]$w.Current.NativeWindowHandle
            pid = $pidVal
            process_name = $pname
            class_name = [string]$w.Current.ClassName
            is_offscreen = $isOff
            bounds = $bounds
        })
    } catch {}
}
Emit-Json @{ ok = $true; count = $items.Count; windows = @($items) }
"""
    payload = {
        "title_contains": str(params.get("title_contains") or ""),
        "process_name": str(params.get("process_name") or ""),
        "include_minimized": bool(params.get("include_minimized", True)),
        "max_windows": max(1, min(int(params.get("max_windows", 50)), 200)),
    }
    res = _run_ps_json(script, payload, context)
    if not res.get("ok"):
        return _result(False, error=str(res.get("error") or "窗口枚举失败"))
    windows = res.get("windows")
    if windows is None:
        windows = []
    elif isinstance(windows, dict):
        windows = [windows]
    return _result(
        True,
        output={
            "windows": _tag_windows_policy(windows, context.get("config")),
            "count": len(windows),
        },
        driver_used="powershell_dotnet_uia",
    )


def _format_control_tree(window_info: dict[str, Any], controls: list[dict[str, Any]]) -> str:
    lines = [
        f"[Window] \"{window_info.get('title', '')}\" (handle={window_info.get('handle')}, process={window_info.get('process_name', '')})"
    ]
    for c in controls:
        indent = "  " * max(1, int(c.get("depth", 1)))
        ctype = c.get("control_type", "Control")
        cname = c.get("name", "")
        aid = c.get("automation_id", "")
        val = c.get("value_preview", "")
        meta = []
        if aid:
            meta.append(f"id={aid}")
        if not c.get("enabled", True):
            meta.append("disabled")
        if val:
            meta.append(f"val={val!r}")
        suffix = f" ({', '.join(meta)})" if meta else ""
        lines.append(f"{indent}[{ctype}] \"{cname}\"{suffix}")
    return "\n".join(lines)


def _action_inspect_window_controls(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if not any(params.get(k) for k in ("window_title", "handle", "process_name")):
        return _result(False, error="必须至少提供 window_title、handle 或 process_name 之一。")

    script = _FIND_WINDOW_PS_HELPER + r"""
$target = Find-TargetWindow $p
if ($null -eq $target) {
    Emit-Json @{ ok = $false; error = "未找到匹配的桌面窗口。" }
    return
}
$maxDepth = [int]$p.max_depth
$maxControls = [int]$p.max_controls
$typeFilter = @()
if ($null -ne $p.control_types) {
    foreach ($t in $p.control_types) { $typeFilter += ([string]$t).ToLowerInvariant() }
}
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$controls = New-Object System.Collections.ArrayList

function Walk-Node($el, $depth) {
    if ($controls.Count -ge $maxControls -or $depth -gt $maxDepth) { return }
    try {
        $child = $walker.GetFirstChild($el)
    } catch { return }
    while ($null -ne $child -and $controls.Count -lt $maxControls) {
        try {
            $ctype = ([string]$child.Current.ControlType.ProgrammaticName) -replace '^ControlType\.', ''
            $cname = [string]$child.Current.Name
            $aid = [string]$child.Current.AutomationId
            $enabled = [bool]$child.Current.IsEnabled
            $valPreview = ""
            try {
                $vp = $null
                if ($child.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                    $v = [string]$vp.Current.Value
                    if ($v.Length -gt 80) { $v = $v.Substring(0, 80) + "..." }
                    $valPreview = $v
                }
            } catch {}
            $matchesFilter = ($typeFilter.Count -eq 0) -or ($typeFilter -contains $ctype.ToLowerInvariant())
            if ($matchesFilter -and ($cname -or $aid -or $ctype -in @('Edit','Document','Button','ComboBox','CheckBox','List','TabItem'))) {
                [void]$controls.Add([PSCustomObject]@{
                    depth = $depth
                    control_type = $ctype
                    name = $cname
                    automation_id = $aid
                    class_name = [string]$child.Current.ClassName
                    enabled = $enabled
                    value_preview = $valPreview
                })
            }
            if ($depth -lt $maxDepth) {
                Walk-Node $child ($depth + 1)
            }
        } catch {}
        try { $child = $walker.GetNextSibling($child) } catch { break }
    }
}

Walk-Node $target.element 1
Emit-Json @{
    ok = $true
    window = @{
        title = $target.title
        handle = $target.handle
        pid = $target.pid
        process_name = $target.process_name
    }
    count = $controls.Count
    controls = @($controls)
}
"""
    payload = {
        "window_title": params.get("window_title"),
        "handle": params.get("handle"),
        "process_name": params.get("process_name"),
        "max_depth": max(1, min(int(params.get("max_depth", 5)), 10)),
        "max_controls": max(1, min(int(params.get("max_controls", 120)), 400)),
        "control_types": params.get("control_types") or [],
    }
    res = _run_ps_json(script, payload, context)
    if not res.get("ok"):
        return _result(False, error=str(res.get("error") or "控件树检查失败"))
    controls = res.get("controls") or []
    if isinstance(controls, dict):
        controls = [controls]
    window_info = res.get("window") or {}
    return _result(
        True,
        output={
            "window": window_info,
            "count": len(controls),
            "tree_text": _format_control_tree(window_info, controls),
            "controls": controls,
        },
        driver_used="powershell_dotnet_uia",
    )


def _action_focus_window(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if not any(params.get(k) for k in ("window_title", "handle", "process_name")):
        return _result(False, error="必须至少提供 window_title、handle 或 process_name 之一。")

    script = _FIND_WINDOW_PS_HELPER + r"""
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class Win32FocusHelper {
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
}
"@
$target = Find-TargetWindow $p
if ($null -eq $target) {
    Emit-Json @{ ok = $false; error = "未找到匹配的桌面窗口。" }
    return
}
$hwnd = [IntPtr]$target.handle
if ([bool]$p.restore_if_minimized -and [Win32FocusHelper]::IsIconic($hwnd)) {
    [void][Win32FocusHelper]::ShowWindow($hwnd, 9)
}
[void][Win32FocusHelper]::SetForegroundWindow($hwnd)
try { $target.element.SetFocus() } catch {}
Emit-Json @{
    ok = $true
    window = @{
        title = $target.title
        handle = $target.handle
        pid = $target.pid
        process_name = $target.process_name
    }
}
"""
    payload = {
        "window_title": params.get("window_title"),
        "handle": params.get("handle"),
        "process_name": params.get("process_name"),
        "restore_if_minimized": bool(params.get("restore_if_minimized", True)),
    }
    res = _run_ps_json(script, payload, context)
    if not res.get("ok"):
        return _result(False, error=str(res.get("error") or "聚焦窗口失败"))
    return _result(True, output={"focused": True, "window": res.get("window")}, driver_used="powershell_dotnet_uia")


def _action_set_control_text(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if "text" not in params or params["text"] is None:
        return _result(False, error="缺少必需参数: text")
    if not any(params.get(k) for k in ("window_title", "handle", "process_name")):
        return _result(False, error="必须至少提供 window_title、handle 或 process_name 之一。")

    script = _FIND_WINDOW_PS_HELPER + r"""
Add-Type -AssemblyName System.Windows.Forms
$target = Find-TargetWindow $p
if ($null -eq $target) {
    Emit-Json @{ ok = $false; error = "未找到匹配的桌面窗口。" }
    return
}
$ctrl = Find-TargetControl $target.element $p
if ($null -eq $ctrl) {
    Emit-Json @{ ok = $false; error = "未在目标窗口中找到匹配的输入控件。" }
    return
}
$el = $ctrl.element
$textVal = [string]$p.text
$method = "ValuePattern"
$usedValuePattern = $false

if (-not [bool]$p.use_clipboard_paste) {
    try {
        $vp = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
            if (-not $vp.Current.IsReadOnly) {
                $vp.SetValue($textVal)
                $usedValuePattern = $true
            }
        }
    } catch {}
}

if (-not $usedValuePattern) {
    $method = "ClipboardPaste"
    try { $el.SetFocus() } catch {}
    Start-Sleep -Milliseconds 120
    [System.Windows.Forms.Clipboard]::SetText($textVal)
    [System.Windows.Forms.SendKeys]::SendWait("^v")
    Start-Sleep -Milliseconds 120
}

if ([bool]$p.press_enter) {
    try { $el.SetFocus() } catch {}
    Start-Sleep -Milliseconds 80
    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
}

Emit-Json @{
    ok = $true
    method = $method
    window_title = $target.title
    control = @{
        name = $ctrl.name
        automation_id = $ctrl.automation_id
        control_type = $ctrl.control_type
    }
    chars_written = $textVal.Length
    pressed_enter = [bool]$p.press_enter
}
"""
    payload = {
        "window_title": params.get("window_title"),
        "handle": params.get("handle"),
        "process_name": params.get("process_name"),
        "control_name": params.get("control_name"),
        "automation_id": params.get("automation_id"),
        "control_type": params.get("control_type") or ("Edit" if not params.get("control_name") and not params.get("automation_id") else ""),
        "text": str(params["text"]),
        "use_clipboard_paste": bool(params.get("use_clipboard_paste", False)),
        "press_enter": bool(params.get("press_enter", False)),
    }
    res = _run_ps_json(script, payload, context)
    if not res.get("ok"):
        return _result(False, error=str(res.get("error") or "控件文本输入失败"))
    return _result(True, output=res, driver_used="powershell_dotnet_uia")


def _action_click_control(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if not any(params.get(k) for k in ("window_title", "handle", "process_name")):
        return _result(False, error="必须至少提供 window_title、handle 或 process_name 之一。")
    if not any(params.get(k) for k in ("control_name", "automation_id", "control_type")):
        return _result(False, error="必须至少提供 control_name、automation_id 或 control_type 之一。")

    script = _FIND_WINDOW_PS_HELPER + r"""
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class Win32ClickHelper {
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
$target = Find-TargetWindow $p
if ($null -eq $target) {
    Emit-Json @{ ok = $false; error = "未找到匹配的桌面窗口。" }
    return
}
$ctrl = Find-TargetControl $target.element $p
if ($null -eq $ctrl) {
    Emit-Json @{ ok = $false; error = "未在目标窗口中找到匹配的 UI 控件。" }
    return
}
$el = $ctrl.element
$method = ""

try {
    $inv = $null
    if ($el.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$inv)) {
        $inv.Invoke()
        $method = "InvokePattern"
    }
} catch {}

if (-not $method) {
    try {
        $sel = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$sel)) {
            $sel.Select()
            $method = "SelectionItemPattern"
        }
    } catch {}
}

if (-not $method) {
    try {
        $tog = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$tog)) {
            $tog.Toggle()
            $method = "TogglePattern"
        }
    } catch {}
}

if (-not $method) {
    if ([bool]$p.invoke_only) {
        Emit-Json @{ ok = $false; error = "控件不支持 UIA Invoke/Selection/Toggle 模式，且 invoke_only=true。" }
        return
    }
    $rect = $el.Current.BoundingRectangle
    if ([double]::IsInfinity($rect.Left) -or $rect.Width -le 0 -or $rect.Height -le 0) {
        Emit-Json @{ ok = $false; error = "控件不可见或坐标无效，无法模拟点击。" }
        return
    }
    $cx = [int]($rect.Left + $rect.Width / 2.0)
    $cy = [int]($rect.Top + $rect.Height / 2.0)
    [void][Win32ClickHelper]::SetCursorPos($cx, $cy)
    Start-Sleep -Milliseconds 60
    [Win32ClickHelper]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [Win32ClickHelper]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    $method = "MouseClick($cx,$cy)"
}

Emit-Json @{
    ok = $true
    method = $method
    window_title = $target.title
    control = @{
        name = $ctrl.name
        automation_id = $ctrl.automation_id
        control_type = $ctrl.control_type
    }
}
"""
    payload = {
        "window_title": params.get("window_title"),
        "handle": params.get("handle"),
        "process_name": params.get("process_name"),
        "control_name": params.get("control_name"),
        "automation_id": params.get("automation_id"),
        "control_type": params.get("control_type"),
        "invoke_only": bool(params.get("invoke_only", False)),
    }
    res = _run_ps_json(script, payload, context)
    if not res.get("ok"):
        return _result(False, error=str(res.get("error") or "点击控件失败"))
    return _result(True, output=res, driver_used="powershell_dotnet_uia")


def _tag_windows_policy(windows: list[dict[str, Any]], config: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    tagged: list[dict[str, Any]] = []
    for w in windows:
        item = dict(w)
        pol = classify_app_name(
            str(item.get("title") or ""),
            extra_text=str(item.get("process_name") or ""),
            config=config,
        )
        item["policy_status"] = pol.status
        if pol.matched_app:
            item["matched_app"] = pol.matched_app
        tagged.append(item)
    return tagged


def _check_xy_policy(
    action: str,
    px: int,
    py: int,
    params: dict[str, Any],
    context: dict[str, Any],
) -> Optional[dict[str, Any]]:
    win_info = inspect_window_at_point(px, py, context)
    pol = check_action_policy(
        "desktop_uia",
        action,
        params,
        active_window_title=str(win_info.get("title") or ""),
        active_process_name=str(win_info.get("process_name") or ""),
        config=context.get("config"),
    )
    if not pol.allowed:
        return _policy_block_response(pol.reason, pol.matched_app)
    return None


def _action_click_xy(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    button = str(params.get("button") or "left").strip().lower()
    if button not in ("left", "right", "middle"):
        return _result(False, error=f"不支持的鼠标按键: {button}（仅支持 left/right/middle）")

    try:
        px, py, metrics = resolve_screen_xy(
            params.get("x"),
            params.get("y"),
            coord_space=str(params.get("coord_space") or "px"),
            context=context,
        )
    except ValueError as exc:
        return _result(False, error=str(exc), driver_used="win32_sendinput")

    blocked = _check_xy_policy("click_xy", px, py, params, context)
    if blocked is not None:
        return blocked

    win_info = inspect_window_at_point(px, py, context)
    dry_run = bool(params.get("dry_run") or context.get("desktop_uia_dry_run"))
    if dry_run:
        return _result(
            True,
            output={
                "action": "click_xy",
                "dry_run": True,
                "x": px,
                "y": py,
                "button": button,
                "screen_size": [metrics["screen_w"], metrics["screen_h"]],
                "target_window": win_info,
                "reason": str(params.get("reason") or ""),
            },
            driver_used="win32_sendinput_dry",
        )

    if sys.platform != "win32":
        return _result(False, error="click_xy 仅支持 Windows 平台。", driver_used="win32_sendinput")

    ensure_dpi_aware()
    ctypes.windll.user32.SetCursorPos(int(px), int(py))
    time.sleep(0.04)
    flag_map = {
        "left": [_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP],
        "right": [_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP],
        "middle": [_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP],
    }
    _send_mouse_flags(flag_map[button])
    return _result(
        True,
        output={
            "action": "click_xy",
            "x": px,
            "y": py,
            "button": button,
            "screen_size": [metrics["screen_w"], metrics["screen_h"]],
            "target_window": win_info,
            "reason": str(params.get("reason") or ""),
        },
        driver_used="win32_sendinput",
    )


def _action_double_click_xy(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    try:
        px, py, metrics = resolve_screen_xy(
            params.get("x"),
            params.get("y"),
            coord_space=str(params.get("coord_space") or "px"),
            context=context,
        )
    except ValueError as exc:
        return _result(False, error=str(exc), driver_used="win32_sendinput")

    blocked = _check_xy_policy("double_click_xy", px, py, params, context)
    if blocked is not None:
        return blocked

    win_info = inspect_window_at_point(px, py, context)
    dry_run = bool(params.get("dry_run") or context.get("desktop_uia_dry_run"))
    if dry_run:
        return _result(
            True,
            output={
                "action": "double_click_xy",
                "dry_run": True,
                "x": px,
                "y": py,
                "screen_size": [metrics["screen_w"], metrics["screen_h"]],
                "target_window": win_info,
                "reason": str(params.get("reason") or ""),
            },
            driver_used="win32_sendinput_dry",
        )

    if sys.platform != "win32":
        return _result(False, error="double_click_xy 仅支持 Windows 平台。", driver_used="win32_sendinput")

    ensure_dpi_aware()
    ctypes.windll.user32.SetCursorPos(int(px), int(py))
    time.sleep(0.04)
    _send_mouse_flags([_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP])
    time.sleep(0.07)
    _send_mouse_flags([_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP])
    return _result(
        True,
        output={
            "action": "double_click_xy",
            "x": px,
            "y": py,
            "screen_size": [metrics["screen_w"], metrics["screen_h"]],
            "target_window": win_info,
            "reason": str(params.get("reason") or ""),
        },
        driver_used="win32_sendinput",
    )


def _action_type_at_xy(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if "text" not in params or params["text"] is None:
        return _result(False, error="缺少必需参数: text", driver_used="win32_sendinput")
    text = str(params["text"])
    clear_first = bool(params.get("clear_first", False))
    press_enter = bool(params.get("press_enter", False))

    try:
        px, py, metrics = resolve_screen_xy(
            params.get("x"),
            params.get("y"),
            coord_space=str(params.get("coord_space") or "px"),
            context=context,
        )
    except ValueError as exc:
        return _result(False, error=str(exc), driver_used="win32_sendinput")

    blocked = _check_xy_policy("type_at_xy", px, py, params, context)
    if blocked is not None:
        return blocked

    win_info = inspect_window_at_point(px, py, context)
    dry_run = bool(params.get("dry_run") or context.get("desktop_uia_dry_run"))
    if dry_run:
        return _result(
            True,
            output={
                "action": "type_at_xy",
                "dry_run": True,
                "x": px,
                "y": py,
                "chars_written": len(text),
                "clear_first": clear_first,
                "press_enter": press_enter,
                "screen_size": [metrics["screen_w"], metrics["screen_h"]],
                "target_window": win_info,
            },
            driver_used="win32_sendinput_dry",
        )

    if sys.platform != "win32":
        return _result(False, error="type_at_xy 仅支持 Windows 平台。", driver_used="win32_sendinput")

    ensure_dpi_aware()
    ctypes.windll.user32.SetCursorPos(int(px), int(py))
    time.sleep(0.04)
    _send_mouse_flags([_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP])
    time.sleep(0.08)

    if clear_first:
        _send_vk_chord([_VK_MAP["ctrl"], _VK_MAP["a"]])
        time.sleep(0.05)
        _send_vk_chord([_VK_MAP["backspace"]])
        time.sleep(0.05)

    try:
        _set_clipboard_unicode(text)
    except Exception as exc:  # noqa: BLE001
        return _result(False, error=f"写入剪贴板失败：{exc}", driver_used="win32_sendinput")

    time.sleep(0.04)
    _send_vk_chord([_VK_MAP["ctrl"], _VK_MAP["v"]])
    time.sleep(0.08)
    if press_enter:
        _send_vk_chord([_VK_MAP["enter"]])

    return _result(
        True,
        output={
            "action": "type_at_xy",
            "x": px,
            "y": py,
            "chars_written": len(text),
            "clear_first": clear_first,
            "press_enter": press_enter,
            "method": "ClipboardPaste",
            "target_window": win_info,
        },
        driver_used="win32_sendinput",
    )


def _action_press_hotkey(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    raw_keys = params.get("keys")
    if not raw_keys:
        return _result(False, error="缺少必需参数: keys", driver_used="win32_sendinput")

    hk_pol = check_hotkey_policy(raw_keys)
    if not hk_pol.allowed:
        return _policy_block_response(hk_pol.reason, hk_pol.matched_app)

    tokens = normalize_hotkey(raw_keys)
    if not tokens:
        return _result(False, error=f"无效的快捷键格式: {raw_keys!r}", driver_used="win32_sendinput")

    vks: list[int] = []
    unknown: list[str] = []
    for tok in tokens:
        vk = _VK_MAP.get(tok)
        if vk is None:
            unknown.append(tok)
        else:
            vks.append(vk)
    if unknown:
        return _result(False, error=f"不支持的快捷键名: {', '.join(unknown)}", driver_used="win32_sendinput")

    fg = inspect_foreground_window(context)
    pol = check_action_policy(
        "desktop_uia",
        "press_hotkey",
        params,
        active_window_title=str(fg.get("title") or ""),
        active_process_name=str(fg.get("process_name") or ""),
        config=context.get("config"),
    )
    if not pol.allowed:
        return _policy_block_response(pol.reason, pol.matched_app)

    dry_run = bool(params.get("dry_run") or context.get("desktop_uia_dry_run"))
    if dry_run:
        return _result(
            True,
            output={
                "action": "press_hotkey",
                "dry_run": True,
                "keys": tokens,
                "foreground_window": fg,
                "reason": str(params.get("reason") or ""),
            },
            driver_used="win32_sendinput_dry",
        )

    if sys.platform != "win32":
        return _result(False, error="press_hotkey 仅支持 Windows 平台。", driver_used="win32_sendinput")

    _send_vk_chord(vks)
    return _result(
        True,
        output={
            "action": "press_hotkey",
            "keys": tokens,
            "foreground_window": fg,
            "reason": str(params.get("reason") or ""),
        },
        driver_used="win32_sendinput",
    )


def execute(action: str, params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    ctx = context or {}

    # Hard app-policy check on explicit params & target HWND across all desktop_uia actions
    handle_val = params.get("handle")
    hwnd_info = _inspect_hwnd_info(int(handle_val)) if handle_val else {"title": "", "process_name": ""}
    pol = check_action_policy(
        "desktop_uia",
        action,
        params,
        active_window_title=str(hwnd_info.get("title") or ""),
        active_process_name=str(hwnd_info.get("process_name") or ""),
        config=ctx.get("config"),
    )
    if not pol.allowed:
        return _policy_block_response(pol.reason, pol.matched_app)

    if action == "list_windows":
        return _action_list_windows(params, ctx)
    if action == "inspect_window_controls":
        return _action_inspect_window_controls(params, ctx)
    if action == "focus_window":
        return _action_focus_window(params, ctx)
    if action == "set_control_text":
        return _action_set_control_text(params, ctx)
    if action == "click_control":
        return _action_click_control(params, ctx)
    if action == "click_xy":
        return _action_click_xy(params, ctx)
    if action == "double_click_xy":
        return _action_double_click_xy(params, ctx)
    if action == "type_at_xy":
        return _action_type_at_xy(params, ctx)
    if action == "press_hotkey":
        return _action_press_hotkey(params, ctx)

    return _result(False, error=f"desktop_uia 不支持的动作: {action}")
