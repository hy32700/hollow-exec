"""Read visible desktop and taskbar icon bounds from the Windows shell."""

from __future__ import annotations

import ctypes as ct
from contextlib import contextmanager
from ctypes import wintypes as w
from math import ceil, floor
import re
import sys
from threading import Lock, Thread
import unicodedata

LVM_GETITEMCOUNT = 0x1004
LVM_GETITEMRECT = 0x100E
LVM_GETITEMTEXTW = 0x1073
LVIR_ICON = 1
PROCESS_VM_OPERATIONS = 0x0008 | 0x0010 | 0x0020
MEM_COMMIT_RESERVE = 0x3000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04
TEXT_LENGTH = 260
_DESKTOP_READ = Lock()

Rect = tuple[int, int, int, int]
ShellIcon = tuple[str, str, Rect]


class LVITEMW(ct.Structure):
    _fields_ = [
        ("mask", w.UINT), ("iItem", ct.c_int), ("iSubItem", ct.c_int),
        ("state", w.UINT), ("stateMask", w.UINT), ("pszText", ct.c_void_p),
        ("cchTextMax", ct.c_int), ("iImage", ct.c_int), ("lParam", w.LPARAM),
        ("iIndent", ct.c_int), ("iGroupId", ct.c_int), ("cColumns", w.UINT),
        ("puColumns", ct.c_void_p), ("piColFmt", ct.c_void_p), ("iGroup", ct.c_int),
    ]


def _bind(dll, name, result, *args):
    call = getattr(dll, name)
    call.restype = result
    call.argtypes = args
    return call


@contextmanager
def physical_coordinates():
    """Use physical screen pixels even if the hosting process already set a DPI mode."""
    previous = None
    if sys.platform == "win32":
        user = ct.WinDLL("user32", use_last_error=True)
        setter = getattr(user, "SetThreadDpiAwarenessContext", None)
        if setter is not None:
            setter.argtypes = (ct.c_void_p,)
            setter.restype = ct.c_void_p
            previous = setter(ct.c_void_p(-4))
    try:
        yield
    finally:
        if previous:
            setter(previous)


def _label(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def shell_window_scope(title: object) -> str | None:
    label = _label(str(title or ""))
    if label in ("桌面", "desktop", "program manager"):
        return "desktop"
    if label in ("任务栏", "taskbar"):
        return "taskbar"
    return None


def shell_target(text: str) -> tuple[str, str | None]:
    """Accept a shell label with optional explicit desktop/taskbar wording."""
    text = _label(text)
    scope = None
    for name, prefix, suffix in (
        ("desktop", r"^(?:桌面上的?|桌面的|桌面\s+|desktop\s*[:：]\s*|desktop icon\s*[:：]?\s+)", r"\s*(?:桌面图标|desktop icon)$"),
        ("taskbar", r"^(?:任务栏上的?|任务栏的|任务栏\s+|taskbar\s*[:：]\s*|taskbar icon\s*[:：]?\s+)", r"\s*(?:任务栏图标|taskbar icon)$"),
    ):
        stripped = re.sub(suffix, "", re.sub(prefix, "", text)).strip()
        if stripped != text:
            text, scope = stripped, name
            break
    text = re.sub(r"\s*(?:图标|\bicon)$", "", text).strip()
    return text.strip(" \u300c\u300d\u300e\u300f\"'"), scope


class _ShellWindows:
    def __init__(self):
        user = ct.WinDLL("user32", use_last_error=True)
        hwnd, pointer = w.HWND, ct.c_void_p
        self.shell_window = _bind(user, "GetShellWindow", hwnd)
        self.find = _bind(user, "FindWindowW", hwnd, w.LPCWSTR, w.LPCWSTR)
        self.child = _bind(user, "FindWindowExW", hwnd, hwnd, hwnd, w.LPCWSTR, w.LPCWSTR)
        self.visible = _bind(user, "IsWindowVisible", w.BOOL, hwnd)
        self.process_id = _bind(user, "GetWindowThreadProcessId", w.DWORD, hwnd, ct.POINTER(w.DWORD))
        self.send = _bind(user, "SendMessageW", w.LPARAM, hwnd, w.UINT, w.WPARAM, pointer)
        self.screen = _bind(user, "ClientToScreen", w.BOOL, hwnd, ct.POINTER(w.POINT))
        self.hit = _bind(user, "WindowFromPoint", hwnd, w.POINT)
        self.is_child = _bind(user, "IsChild", w.BOOL, hwnd, hwnd)
        self.ancestor = _bind(user, "GetAncestor", hwnd, hwnd, w.UINT)
        self.window = _bind(user, "GetWindow", hwnd, hwnd, w.UINT)
        self.enabled = _bind(user, "IsWindowEnabled", w.BOOL, hwnd)
        self.minimized = _bind(user, "IsIconic", w.BOOL, hwnd)
        self.window_rect = _bind(user, "GetWindowRect", w.BOOL, hwnd, ct.POINTER(w.RECT))

    def pid(self, hwnd) -> int:
        pid = w.DWORD()
        if hwnd:
            self.process_id(hwnd, ct.byref(pid))
        return pid.value

    def unoccluded(self, hwnd, rect: Rect) -> bool:
        left, top, right, bottom = rect
        points = ((left, top), (right - 1, top), (left, bottom - 1),
                  (right - 1, bottom - 1), ((left + right) // 2, (top + bottom) // 2))
        for x, y in points:
            hit = self.hit(w.POINT(x, y))
            if not hit or (hit != hwnd and not self.is_child(hwnd, hit)):
                return False

        # WindowFromPoint skips disabled windows, including visible modal owners.
        above = self.ancestor(hwnd, 2)  # GA_ROOT
        seen = set()
        while above and (above := self.window(above, 3)) and above not in seen:  # GW_HWNDPREV
            seen.add(above)
            if not self.visible(above) or self.enabled(above) or self.minimized(above):
                continue
            cover = w.RECT()
            if (self.window_rect(above, ct.byref(cover))
                    and cover.left < right and cover.top < bottom
                    and cover.right > left and cover.bottom > top):
                return False
        return True

    def desktop_lists(self):
        roots = [self.find("Progman", None)]
        worker = None
        while worker := self.child(None, worker, "WorkerW", None):
            roots.append(worker)
        for root in filter(None, roots):
            view = self.child(root, None, "SHELLDLL_DefView", None)
            if view:
                listing = self.child(view, None, "SysListView32", None)
                if listing and self.visible(listing):
                    yield listing


def _read_desktop_list(windows: _ShellWindows, hwnd, owner_pid: int, target: str):
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    pointer, size = ct.c_void_p, ct.c_size_t
    open_process = _bind(kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    close = _bind(kernel, "CloseHandle", w.BOOL, w.HANDLE)
    alloc = _bind(kernel, "VirtualAllocEx", pointer, w.HANDLE, pointer, size, w.DWORD, w.DWORD)
    free = _bind(kernel, "VirtualFreeEx", w.BOOL, w.HANDLE, pointer, size, w.DWORD)
    write = _bind(kernel, "WriteProcessMemory", w.BOOL, w.HANDLE, pointer, pointer, size, ct.POINTER(size))
    read = _bind(kernel, "ReadProcessMemory", w.BOOL, w.HANDLE, pointer, pointer, size, ct.POINTER(size))
    process = open_process(PROCESS_VM_OPERATIONS, False, owner_pid)
    if not process:
        return
    remote = None
    try:
        text = ct.create_unicode_buffer(TEXT_LENGTH)
        item_size, text_size = ct.sizeof(LVITEMW), ct.sizeof(text)
        remote = alloc(process, None, item_size + text_size + ct.sizeof(w.RECT), MEM_COMMIT_RESERVE, PAGE_READWRITE)
        if not remote:
            return
        text_addr = remote + item_size
        rect_addr = text_addr + text_size
        item = LVITEMW(pszText=text_addr, cchTextMax=TEXT_LENGTH)
        if not write(process, remote, ct.byref(item), ct.sizeof(item), None):
            return
        for index in range(max(0, windows.send(hwnd, LVM_GETITEMCOUNT, 0, None))):
            if windows.pid(hwnd) != owner_pid:
                return
            length = windows.send(hwnd, LVM_GETITEMTEXTW, index, remote)
            if not (0 < length < TEXT_LENGTH - 1 and read(process, text_addr, text, ct.sizeof(text), None)):
                continue
            label = text.value
            if _label(label) != target:
                continue

            rect = w.RECT(LVIR_ICON, 0, 0, 0)
            if not write(process, rect_addr, ct.byref(rect), ct.sizeof(rect), None):
                return
            ok = windows.send(hwnd, LVM_GETITEMRECT, index, rect_addr)
            if ok and read(process, rect_addr, ct.byref(rect), ct.sizeof(rect), None):
                # Re-read the label in case Explorer reordered the items between the two messages.
                length = windows.send(hwnd, LVM_GETITEMTEXTW, index, remote)
                if 0 < length < TEXT_LENGTH - 1 and read(process, text_addr, text, ct.sizeof(text), None):
                    if text.value == label:
                        start = w.POINT(rect.left, rect.top)
                        end = w.POINT(rect.right, rect.bottom)
                        if windows.screen(hwnd, ct.byref(start)) and windows.screen(hwnd, ct.byref(end)):
                            bounds = (start.x, start.y, end.x, end.y)
                            if bounds[0] < bounds[2] and bounds[1] < bounds[3] and windows.unoccluded(hwnd, bounds):
                                yield "win32_desktop_icon", label, bounds
    finally:
        if remote:
            free(process, remote, 0, MEM_RELEASE)
        close(process)


def _desktop_icons(windows: _ShellWindows, owner_pid: int, target: str) -> list[ShellIcon]:
    if ct.sizeof(ct.c_void_p) != 8 or not _DESKTOP_READ.acquire(blocking=False):
        return []
    found = []

    def scan():
        try:
            with physical_coordinates():
                for hwnd in windows.desktop_lists():
                    if windows.pid(hwnd) == owner_pid:
                        found.extend(_read_desktop_list(windows, hwnd, owner_pid, target))
        except OSError:
            found.clear()
        finally:
            _DESKTOP_READ.release()

    # SendMessageW must finish before the remote buffer can be freed. If Explorer
    # stalls, the worker retains ownership while the caller can fall back.
    worker = Thread(target=scan, daemon=True, name="vision-desktop-icons")
    try:
        worker.start()
    except RuntimeError:
        _DESKTOP_READ.release()
        return []
    worker.join(timeout=0.5)
    return [] if worker.is_alive() else found


_TASKBAR_UIA = r"""
$bar = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]([long]$p.hwnd))
$scope = [System.Windows.Automation.TreeScope]::Descendants
$type = [System.Windows.Automation.AutomationElement]::ControlTypeProperty
$button = New-Object System.Windows.Automation.PropertyCondition($type, [System.Windows.Automation.ControlType]::Button)
$list = New-Object System.Windows.Automation.PropertyCondition($type, [System.Windows.Automation.ControlType]::ListItem)
$condition = New-Object System.Windows.Automation.OrCondition($button, $list)
$items = @(
  foreach ($item in $bar.FindAll($scope, $condition)) {
    $current = $item.Current
    $name = $current.Name
    if ($current.IsOffscreen -or -not $name) { continue }
    $key = ($name.Normalize([Text.NormalizationForm]::FormKC) -replace '\s+', ' ').Trim()
    if ($key -ine $p.target) { continue }
    $rect = $current.BoundingRectangle
    if (-not $rect.IsEmpty -and $rect.Width -gt 0 -and $rect.Height -gt 0) {
      @{ name = $name; rect = @($rect.Left, $rect.Top, $rect.Right, $rect.Bottom) }
    }
  }
)
Emit-Json @{ ok = $true; items = $items }
"""


def _taskbar_icons(windows: _ShellWindows, owner_pid: int, target: str, context: dict) -> list[ShellIcon]:
    from plugins.desktop_uia.adapter import _run_ps_json

    hwnd = windows.find("Shell_TrayWnd", None)
    if not hwnd or windows.pid(hwnd) != owner_pid or not windows.visible(hwnd):
        return []
    result = _run_ps_json(_TASKBAR_UIA, {"hwnd": hwnd, "target": target}, context, timeout=3)
    found = []
    for item in result.get("items", []):
        name = item["name"]
        left, top, right, bottom = item["rect"]
        rect = floor(left), floor(top), ceil(right), ceil(bottom)
        if _label(name) == target and windows.unoccluded(hwnd, rect):
            found.append(("windows_taskbar_uia", name, rect))
    return found


def find_shell_icon(params: dict, context: dict) -> ShellIcon | None:
    """Return a unique visible shell match. The caller must enforce app policy first."""
    if sys.platform != "win32":
        return None
    target, scope = shell_target(str(params["target_description"]))
    hint = shell_window_scope(params.get("window_title"))
    if not target or (scope and hint and scope != hint):
        return None
    scope = scope or hint
    with physical_coordinates():
        try:
            windows = _ShellWindows()
            owner_pid = windows.pid(windows.shell_window())
            if not owner_pid:
                return None
            if scope != "taskbar":
                desktop = list(dict.fromkeys(_desktop_icons(windows, owner_pid, target)))
                if desktop:
                    return desktop[0] if len(desktop) == 1 else None
            if scope != "desktop":
                taskbar = list(dict.fromkeys(_taskbar_icons(windows, owner_pid, target, context)))
                if len(taskbar) == 1:
                    return taskbar[0]
        except (OSError, ValueError):
            return None
    return None
