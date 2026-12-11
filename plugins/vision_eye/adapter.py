"""vision_eye brick adapter: CPU-only 3B desktop perception with DPI-aware coords, annotated JPEG & app-policy."""

from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import re
import sys
import time
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import httpx
from PIL import Image, ImageDraw, ImageFont

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(DEFAULT_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(DEFAULT_PROJECT_ROOT))

from core.app_policy import (  # noqa: E402
    ALLOWED_AI_SUMMARY,
    check_action_policy,
    classify_app_name,
)
from core.config import mirror_file_to_dated_dir  # noqa: E402
from plugins.vision_eye.shell_locator import (  # noqa: E402
    find_shell_icon,
    physical_coordinates,
    shell_target,
    shell_window_scope,
)

VALID_POPUP_TYPES = ("none", "info_notice", "error_dialog", "confirm_warning", "login_or_permission")
VALID_POPUP_ACTIONS = ("close_safe", "confirm_user", "ask_cloud", "none")

_VISION_SYSTEM_PROMPT = (
    "你是 HollowExec CPU 桌面视觉感知模型（Qwen2.5-VL-3B）。"
    "请严格依据输入屏幕截图输出单个合法 JSON 对象，禁止输出 Markdown 围栏或多余解释文字。"
    "所有坐标使用 0~1000 归一化整数（左上角 [0,0]，右下角 [1000,1000]）。"
    "绝不编造画面中不存在的元素；未找到目标时必须返回 found=false, confidence=0.0。"
)

_DPI_INITIALIZED = False
_FRAME_SEQ = 0


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "vision_cpu_3b",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "output": output,
        "artifacts": artifacts or [],
        "error": error,
        "driver_used": driver_used,
    }


def ensure_dpi_aware() -> bool:
    """Declare process DPI awareness on Windows so mss & Win32 physical pixels match 1:1."""
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED or sys.platform != "win32":
        return _DPI_INITIALIZED
    try:
        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        elif hasattr(ctypes.windll, "shcore"):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        else:
            user32.SetProcessDPIAware()
        _DPI_INITIALIZED = True
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _DPI_INITIALIZED = True
        except Exception:  # noqa: BLE001
            pass
    return _DPI_INITIALIZED


def clamp_norm(val: Any) -> int:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return 0
    return max(0, min(1000, int(round(v))))


def crop_norm_to_fullscreen_norm(
    x_norm: float,
    y_norm: float,
    *,
    screen_w: int,
    screen_h: int,
    offset_x: int = 0,
    offset_y: int = 0,
    crop_w: Optional[int] = None,
    crop_h: Optional[int] = None,
) -> tuple[int, int]:
    """Remap 0~1000 coordinates inside a cropped region back to full-screen 0~1000 coordinates."""
    sw = max(1, int(screen_w))
    sh = max(1, int(screen_h))
    cw = max(1, int(crop_w if crop_w is not None else sw))
    ch = max(1, int(crop_h if crop_h is not None else sh))
    px = offset_x + (max(0.0, min(1000.0, float(x_norm))) / 1000.0) * cw
    py = offset_y + (max(0.0, min(1000.0, float(y_norm))) / 1000.0) * ch
    fx = clamp_norm((px / sw) * 1000.0)
    fy = clamp_norm((py / sh) * 1000.0)
    return fx, fy


def norm_to_px(
    x_norm: float,
    y_norm: float,
    *,
    screen_w: int,
    screen_h: int,
    offset_x: int = 0,
    offset_y: int = 0,
    crop_w: Optional[int] = None,
    crop_h: Optional[int] = None,
) -> tuple[int, int]:
    """Convert 0~1000 normalized coordinates (from full screen or cropped region) to physical screen pixels."""
    sw = max(1, int(screen_w))
    sh = max(1, int(screen_h))
    cw = max(1, int(crop_w if crop_w is not None else sw))
    ch = max(1, int(crop_h if crop_h is not None else sh))
    xn = max(0.0, min(1000.0, float(x_norm)))
    yn = max(0.0, min(1000.0, float(y_norm)))
    px = int(round(offset_x + (xn / 1000.0) * cw))
    py = int(round(offset_y + (yn / 1000.0) * ch))
    px = max(0, min(sw - 1, px))
    py = max(0, min(sh - 1, py))
    return px, py


def bbox_norm_to_fullscreen_and_px(
    bbox_norm: Any,
    *,
    screen_w: int,
    screen_h: int,
    offset_x: int = 0,
    offset_y: int = 0,
    crop_w: Optional[int] = None,
    crop_h: Optional[int] = None,
) -> tuple[list[int], list[int], list[int]]:
    """Return (full_bbox_norm[4], center_norm[2], center_px[2]) from a model bbox_norm."""
    if not isinstance(bbox_norm, (list, tuple)) or len(bbox_norm) != 4:
        return [0, 0, 0, 0], [0, 0], [0, 0]
    x1, y1, x2, y2 = (clamp_norm(v) for v in bbox_norm)
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    fx1, fy1 = crop_norm_to_fullscreen_norm(
        x1, y1, screen_w=screen_w, screen_h=screen_h, offset_x=offset_x, offset_y=offset_y, crop_w=crop_w, crop_h=crop_h
    )
    fx2, fy2 = crop_norm_to_fullscreen_norm(
        x2, y2, screen_w=screen_w, screen_h=screen_h, offset_x=offset_x, offset_y=offset_y, crop_w=crop_w, crop_h=crop_h
    )
    cx_n = clamp_norm((fx1 + fx2) / 2.0)
    cy_n = clamp_norm((fy1 + fy2) / 2.0)
    cx_px, cy_px = norm_to_px(cx_n, cy_n, screen_w=screen_w, screen_h=screen_h)
    return [fx1, fy1, fx2, fy2], [cx_n, cy_n], [cx_px, cy_px]


def _resolve_region_box(region: Any, screen_w: int, screen_h: int) -> tuple[int, int, int, int]:
    """Parse optional region (dict or [x1,y1,x2,y2] 0~1000) into (left, top, width, height) physical pixels."""
    if not region:
        return 0, 0, screen_w, screen_h
    if isinstance(region, dict):
        left = max(0, min(screen_w - 1, int(region.get("left", 0))))
        top = max(0, min(screen_h - 1, int(region.get("top", 0))))
        width = max(1, min(screen_w - left, int(region.get("width", screen_w - left))))
        height = max(1, min(screen_h - top, int(region.get("height", screen_h - top))))
        return left, top, width, height
    if isinstance(region, (list, tuple)) and len(region) == 4:
        x1, y1 = norm_to_px(region[0], region[1], screen_w=screen_w, screen_h=screen_h)
        x2, y2 = norm_to_px(region[2], region[3], screen_w=screen_w, screen_h=screen_h)
        if x2 < x1:
            x1, x2 = x2, x1
        if y2 < y1:
            y1, y2 = y2, y1
        return x1, y1, max(1, x2 - x1), max(1, y2 - y1)
    return 0, 0, screen_w, screen_h


def capture_screen(
    region: Any = None,
    context: Optional[dict[str, Any]] = None,
) -> tuple[Image.Image, dict[str, int]]:
    """Capture primary desktop via mss (or injected test image in context) and return (PIL.Image, meta)."""
    ctx = context or {}
    injected = ctx.get("vision_test_image")
    if isinstance(injected, Image.Image):
        img = injected.convert("RGB")
        sw, sh = img.size
        left, top, cw, ch = _resolve_region_box(region, sw, sh)
        cropped = img.crop((left, top, left + cw, top + ch)) if (left or top or cw != sw or ch != sh) else img
        return cropped, {
            "screen_w": sw,
            "screen_h": sh,
            "offset_x": left,
            "offset_y": top,
            "crop_w": cw,
            "crop_h": ch,
        }
    if isinstance(injected, (str, Path)) and Path(injected).exists():
        img = Image.open(injected).convert("RGB")
        sw, sh = img.size
        left, top, cw, ch = _resolve_region_box(region, sw, sh)
        cropped = img.crop((left, top, left + cw, top + ch)) if (left or top or cw != sw or ch != sh) else img
        return cropped, {
            "screen_w": sw,
            "screen_h": sh,
            "offset_x": left,
            "offset_y": top,
            "crop_w": cw,
            "crop_h": ch,
        }

    ensure_dpi_aware()
    try:
        import mss  # type: ignore[import-not-found]

        with physical_coordinates(), mss.mss() as sct:
            displays = sct.monitors[1:]
            mon = next((display for display in displays if display.get("is_primary")),
                       displays[0] if displays else sct.monitors[0])
            sw = int(mon["width"])
            sh = int(mon["height"])
            mon_left = int(mon["left"])
            mon_top = int(mon["top"])
            left, top, cw, ch = _resolve_region_box(region, sw, sh)
            grab_box = {"left": mon_left + left, "top": mon_top + top, "width": cw, "height": ch}
            raw = sct.grab(grab_box)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            return img, {
                "screen_w": sw,
                "screen_h": sh,
                "offset_x": left,
                "offset_y": top,
                "crop_w": cw,
                "crop_h": ch,
                "screen_left": mon_left,
                "screen_top": mon_top,
            }
    except Exception:
        # Headless fallback image for CI / non-display test environments
        sw, sh = 1920, 1080
        img = Image.new("RGB", (sw, sh), color=(15, 23, 42))
        draw = ImageDraw.Draw(img)
        draw.text((40, 40), "HollowExec Headless Fallback Frame", fill=(148, 163, 184))
        left, top, cw, ch = _resolve_region_box(region, sw, sh)
        cropped = img.crop((left, top, left + cw, top + ch))
        return cropped, {
            "screen_w": sw,
            "screen_h": sh,
            "offset_x": left,
            "offset_y": top,
            "crop_w": cw,
            "crop_h": ch,
        }


def resize_for_vlm(img: Image.Image, max_dim: int = 960) -> Image.Image:
    """Downscale screenshot proportionally so max(width, height) <= max_dim for fast CPU ViT."""
    w, h = img.size
    limit = max(128, int(max_dim))
    if max(w, h) <= limit:
        return img
    scale = limit / float(max(w, h))
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return img.resize((new_w, new_h), Image.Resampling.LANCZOS)


def encode_image_jpeg_b64(img: Image.Image, quality: int = 82) -> str:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=int(quality), optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _load_ui_font(size: int = 16) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a Chinese-capable Windows system font READ-ONLY via WINDIR env var (no hardcoded C: path)."""
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if windir:
        fonts_dir = Path(windir) / "Fonts"
        for fname in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "arial.ttf"):
            fp = fonts_dir / fname
            if fp.exists():
                try:
                    return ImageFont.truetype(str(fp), size=size)
                except Exception:  # noqa: BLE001
                    continue
    return ImageFont.load_default()


def annotate_and_save_frame(
    img: Image.Image,
    *,
    meta: dict[str, int],
    annotations: list[dict[str, Any]],
    action: str,
    banner_text: str = "",
    context: Optional[dict[str, Any]] = None,
    max_dim: int = 960,
    jpeg_quality: int = 80,
) -> dict[str, Any]:
    """Draw red bounding boxes, crosshairs, labels/confidence, and BLOCKED badges; save JPEG & notify event bus."""
    global _FRAME_SEQ
    _FRAME_SEQ += 1

    ctx = context or {}
    canvas = resize_for_vlm(img, max_dim=max_dim).convert("RGB")
    cw, ch = canvas.size
    draw = ImageDraw.Draw(canvas)
    font = _load_ui_font(15)
    small_font = _load_ui_font(13)

    sw = max(1, int(meta.get("screen_w", cw)))
    sh = max(1, int(meta.get("screen_h", ch)))
    ox = int(meta.get("offset_x", 0))
    oy = int(meta.get("offset_y", 0))
    crop_w = max(1, int(meta.get("crop_w", sw)))
    crop_h = max(1, int(meta.get("crop_h", sh)))

    def _full_px_to_canvas(px: float, py: float) -> tuple[int, int]:
        rx = ((px - ox) / crop_w) * cw
        ry = ((py - oy) / crop_h) * ch
        return max(0, min(cw - 1, int(round(rx)))), max(0, min(ch - 1, int(round(ry))))

    def _full_norm_to_canvas(xn: float, yn: float) -> tuple[int, int]:
        return _full_px_to_canvas((xn / 1000.0) * sw, (yn / 1000.0) * sh)

    # Subtle top status bar banner
    if banner_text and not any("bbox_frame_px" in ann for ann in annotations):
        draw.rectangle([0, 0, cw, 28], fill=(15, 23, 42))
        draw.text((10, 6), banner_text[:110], fill=(226, 232, 240), font=small_font)

    for ann in annotations:
        exact = "bbox_frame_px" in ann
        bbox = ann.get("bbox_frame_px" if exact else "bbox_norm")
        center = ann.get("center_frame_px" if exact else "center_norm")
        to_canvas = _full_px_to_canvas if exact else _full_norm_to_canvas
        label = str(ann.get("label") or "")
        conf = ann.get("confidence")
        policy_status = str(ann.get("policy_status") or "allowed_tool")
        is_blocked = policy_status == "blocked"
        box_color = (34, 197, 94) if exact and not is_blocked else (220, 38, 38) if is_blocked else (239, 68, 68)
        cross_color = (220, 38, 38) if is_blocked else (34, 197, 94)  # red if blocked else vivid green

        tx, ty = 12, 34
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4 and any(int(v) > 0 for v in bbox):
            x1, y1 = to_canvas(float(bbox[0]), float(bbox[1]))
            x2, y2 = to_canvas(float(bbox[2]), float(bbox[3]))
            if x2 <= x1:
                x2 = min(cw - 1, x1 + 20)
            if y2 <= y1:
                y2 = min(ch - 1, y1 + 20)
            draw.rectangle([x1, y1, x2, y2], outline=box_color, width=3)
            tx = x1
            ty = (y1 - 22 if y1 >= 22 else y2 + 4) if exact else max(30, y1 - 22)

        if isinstance(center, (list, tuple)) and len(center) == 2 and (int(center[0]) > 0 or int(center[1]) > 0):
            cx, cy = to_canvas(float(center[0]), float(center[1]))
            r = 12
            draw.line([(cx - r, cy), (cx + r, cy)], fill=cross_color, width=2)
            draw.line([(cx, cy - r), (cx, cy + r)], fill=cross_color, width=2)
            draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], outline=cross_color, width=2)
            if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4 and any(int(v) > 0 for v in bbox)):
                tx, ty = max(6, cx + 8), max(30, cy - 22)

        tag_parts = []
        if is_blocked:
            tag_parts.append("[BLOCKED]")
        if label:
            tag_parts.append(label)
        if conf is not None:
            try:
                tag_parts.append(f"{float(conf):.2f}")
            except (TypeError, ValueError):
                pass
        tag = " ".join(tag_parts).strip()
        if tag and (not exact or ty + 20 < ch):
            tw = min(cw - 10, max(60, len(tag) * 10 + 14))
            x_end = min(cw - 2, tx + tw)
            y_end = min(ch - 2, ty + 20)
            draw.rectangle([tx, ty, x_end, y_end], fill=box_color)
            draw.text((tx + 5, ty + 2), tag[:52], fill=(255, 255, 255), font=font)

    # Save JPEG into workspace/logs/vision/
    vision_dir = Path(
        ctx.get("vision_logs_dir")
        or (Path(ctx.get("logs_dir") or (DEFAULT_PROJECT_ROOT / "workspace" / "logs")) / "vision")
    ).resolve()
    vision_dir.mkdir(parents=True, exist_ok=True)
    run_id = str(ctx.get("run_id") or "live").replace("/", "_").replace("\\", "_")
    stamp = datetime.now().strftime("%H%M%S")
    image_id = f"{run_id}_{_FRAME_SEQ:03d}_{stamp}_{uuid.uuid4().hex[:6]}"
    out_path = vision_dir / f"{image_id}.jpg"

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=int(jpeg_quality), optimize=True)
    jpeg_bytes = buf.getvalue()
    out_path.write_bytes(jpeg_bytes)

    # Mirror to E:\local ai\<YYYY-MM-DD>\vision_snapshots\ when dated_outputs is enabled
    cfg = ctx.get("config")
    dated_mirror: Optional[str] = None
    if isinstance(cfg, dict):
        dated_mirror = mirror_file_to_dated_dir(out_path, cfg, kind="vision")

    frame_info = {
        "image_id": image_id,
        "path": str(out_path),
        "dated_path": dated_mirror,
        "action": action,
        "width": cw,
        "height": ch,
        "size_bytes": len(jpeg_bytes),
        "banner": banner_text,
        "annotations": annotations,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "jpeg_base64": base64.b64encode(jpeg_bytes).decode("ascii"),
    }

    callback = ctx.get("on_vision_frame")
    if callable(callback):
        try:
            callback(frame_info)
        except Exception:  # noqa: BLE001
            pass

    return frame_info


def scan_desktop_shortcuts(config: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """Fast read-only scan of Windows Desktop .lnk/.url/.exe items (0.05s, zero C: writes, zero hardcoded paths)."""
    candidates: list[Path] = []
    seen_dirs: set[str] = set()

    def _add_dir(p: Path) -> None:
        try:
            resolved = str(p.resolve()).lower()
        except Exception:  # noqa: BLE001
            return
        if resolved not in seen_dirs and p.exists() and p.is_dir():
            seen_dirs.add(resolved)
            candidates.append(p)

    user_profile = os.environ.get("USERPROFILE")
    onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    public_dir = os.environ.get("PUBLIC")
    if onedrive:
        _add_dir(Path(onedrive) / "Desktop")
    if user_profile:
        _add_dir(Path(user_profile) / "OneDrive" / "Desktop")
        _add_dir(Path(user_profile) / "Desktop")
    if public_dir:
        _add_dir(Path(public_dir) / "Desktop")

    items: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for d in candidates:
        try:
            for entry in sorted(d.iterdir(), key=lambda x: x.name.lower()):
                if entry.suffix.lower() not in (".lnk", ".url", ".exe", ".appref-ms"):
                    continue
                stem = entry.stem.strip()
                if not stem or stem.lower() in seen_names:
                    continue
                seen_names.add(stem.lower())
                pol = classify_app_name(stem, extra_text=entry.name, config=config)
                items.append(
                    {
                        "name": stem,
                        "filename": entry.name,
                        "path": str(entry),
                        "policy_status": pol.status,
                        "matched_app": pol.matched_app,
                    }
                )
        except OSError:
            continue
    return items


def _extract_json_from_vlm(raw_text: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text or "", flags=re.DOTALL | re.IGNORECASE).strip()
    fence = re.search(r"```(?:json|JSON)?\s*\n(.*?)```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        obj = json.loads(cleaned[start : end + 1])
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"视觉模型未返回合法 JSON：{cleaned[:200]}")


def _build_action_prompt(action: str, params: dict[str, Any]) -> str:
    if action == "scan_screen":
        return (
            "请盘点当前屏幕截图的场景类型、当前活动窗口以及所有清晰可见的桌面图标/软件入口。\n"
            "严格输出 JSON：\n"
            '{"scene_type":"desktop|browser|app_window|popup_blocking","active_window_guess":"字符串",'
            '"visible_apps":[{"name":"软件名","bbox_norm":[x1,y1,x2,y2],"confidence":0.95}],'
            '"summary":"一句话中文概括当前屏幕内容"}'
        )
    if action == "locate_target":
        target = str(params.get("target_description") or "")
        win_hint = str(params.get("window_title") or "")
        hint_line = f"所属窗口提示：{win_hint}\n" if win_hint else ""
        return (
            f"请在截图中定位目标元素：{target}\n{hint_line}"
            "若目标不在画面中或无法确认，必须返回 found=false, confidence=0.0，绝不猜测坐标。\n"
            "严格输出 JSON：\n"
            '{"found":true,"target":"目标名","bbox_norm":[x1,y1,x2,y2],"center_norm":[cx,cy],'
            '"element_type":"icon|button|input|search_bar|tab|close_btn|link|menu|other",'
            '"confidence":0.92,"reason":"简短中文定位依据"}'
        )
    if action == "read_region_text":
        focus = str(params.get("focus_hint") or "全部关键可读文字")
        return (
            f"请读取截图中与「{focus}」相关的所有关键文字与提示信息（OCR），保留原始中英文与错误码。\n"
            "严格输出 JSON：\n"
            '{"text_blocks":[{"role":"title|error|body|button|url|status","text":"原文","bbox_norm":[x1,y1,x2,y2]}],'
            '"full_text":"按阅读顺序合并的完整关键文本"}'
        )
    if action == "diagnose_popup":
        return (
            "请检查截图是否存在弹窗/对话框，并严格按 5 类分类："
            "none（无弹窗）、info_notice（普通通知/广告/更新提示）、error_dialog（错误/崩溃/异常报错弹窗）、"
            "confirm_warning（删除/未保存/覆盖确认警告）、login_or_permission（登录/UAC权限/授权弹窗）。\n"
            "recommended_action 规则：none->none；info_notice->close_safe；confirm_warning/login_or_permission->confirm_user；error_dialog->ask_cloud。\n"
            "严格输出 JSON：\n"
            '{"has_popup":true,"popup_type":"error_dialog","title":"弹窗标题","error_text":"完整报错或提示原文",'
            '"buttons":[{"label":"确定","role":"ok|cancel|close|retry|ignore|confirm","bbox_norm":[x1,y1,x2,y2],"confidence":0.95}],'
            '"recommended_action":"ask_cloud"}'
        )
    if action == "verify_state":
        expected = str(params.get("expected_state") or "")
        return (
            f"请核验当前屏幕是否已达成预期状态：「{expected}」，同时检查是否出现阻断性弹窗。\n"
            "严格输出 JSON：\n"
            '{"matched":true,"confidence":0.9,"observation":"客观中文观察结果","blocking_popup":false}'
        )
    return '请描述当前屏幕并输出 JSON：{"summary": "..."}'


def _call_vision_vlm(
    action: str,
    params: dict[str, Any],
    img: Image.Image,
    context: dict[str, Any],
) -> tuple[dict[str, Any], str, Optional[str]]:
    """Invoke CPU 3B VLM via OpenAI-compatible multimodal endpoint (or mock/dry fallback).

    Returns (raw_json_dict, driver_used, warning_msg).
    """
    # 1. Explicit test mock hook
    mock_hook = context.get("vision_mock_response")
    if callable(mock_hook):
        return dict(mock_hook(action, params, img)), "vision_mock", None
    if isinstance(mock_hook, dict):
        return dict(mock_hook), "vision_mock", None

    cfg = context.get("config") or {}
    vcfg = cfg.get("vision_llm") or {}
    dry_mode = bool(params.get("dry_run") or context.get("vision_dry_mode"))

    # 2. Ensure CPU 3B llama-server is started lazily (unless dry_mode)
    vision_rt = context.get("vision_runtime_manager")
    warning_msg: Optional[str] = None
    if not dry_mode and vision_rt is not None:
        start_res = vision_rt.ensure_started()
        warning_msg = start_res.get("ram_warning")
        if not start_res.get("ok"):
            raise RuntimeError(str(start_res.get("message") or "CPU 3B 视觉模型未就绪"))

    if dry_mode:
        return _synthesize_dry_response(action, params), "vision_dry_mode", warning_msg

    max_dim = int(vcfg.get("max_image_dim", 960))
    jpeg_quality = int(vcfg.get("jpeg_quality", 82))
    resized = resize_for_vlm(img, max_dim=max_dim)
    b64_jpg = encode_image_jpeg_b64(resized, quality=jpeg_quality)

    base_url = str(vcfg.get("base_url") or f"http://{vcfg.get('host', '127.0.0.1')}:{vcfg.get('port', 8081)}/v1").rstrip("/")
    api_key = str(vcfg.get("api_key") or "hollow-exec-vision-local")
    model_name = str(vcfg.get("model_name") or "hollow-exec-vision-3b")
    temperature = float(vcfg.get("temperature", 0.1))
    max_tokens = int(vcfg.get("max_tokens", 768))
    timeout_s = float(vcfg.get("timeout_seconds", 60))

    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": _VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _build_action_prompt(action, params)},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_jpg}"}},
                ],
            },
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    endpoint = f"{base_url}/chat/completions"

    with httpx.Client(timeout=timeout_s) as client:
        resp = client.post(endpoint, json=payload, headers=headers)
        if resp.status_code in (400, 422):
            fallback = dict(payload)
            fallback.pop("response_format", None)
            resp = client.post(endpoint, json=fallback, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"CPU 视觉模型接口未返回 choices：{data}")
    content = (choices[0].get("message") or {}).get("content") or ""
    parsed = _extract_json_from_vlm(content)
    return parsed, "vision_cpu_3b", warning_msg


def _synthesize_dry_response(action: str, params: dict[str, Any]) -> dict[str, Any]:
    if action == "scan_screen":
        return {
            "scene_type": "desktop",
            "active_window_guess": "Desktop (dry_run)",
            "visible_apps": [],
            "summary": "Dry-run 模式：已抓取桌面截图并完成快捷方式盘点（未加载 3B 权重）。",
        }
    if action == "locate_target":
        return {
            "found": False,
            "target": str(params.get("target_description") or ""),
            "bbox_norm": [0, 0, 0, 0],
            "center_norm": [0, 0],
            "element_type": "other",
            "confidence": 0.0,
            "reason": "Dry-run 模式未加载 3B 视觉权重。",
        }
    if action == "read_region_text":
        return {"text_blocks": [], "full_text": ""}
    if action == "diagnose_popup":
        return {
            "has_popup": False,
            "popup_type": "none",
            "title": "",
            "error_text": "",
            "buttons": [],
            "recommended_action": "none",
        }
    return {
        "matched": False,
        "confidence": 0.0,
        "observation": "Dry-run 模式未加载 3B 视觉权重。",
        "blocking_popup": False,
    }


def capture_diagnostic_snapshot(
    context: Optional[dict[str, Any]] = None,
    *,
    label: str = "手动看一眼屏幕",
    region: Any = None,
) -> dict[str, Any]:
    """Capture a lightweight annotated JPEG immediately (used by mobile UI '📷 立刻看一眼屏幕')."""
    ctx = context or {}
    t0 = time.perf_counter()
    img, meta = capture_screen(region=region, context=ctx)
    banner = f"HollowExec {label} | {meta['screen_w']}x{meta['screen_h']}"
    frame = annotate_and_save_frame(
        img,
        meta=meta,
        annotations=[],
        action="snapshot_now",
        banner_text=banner,
        context=ctx,
    )
    frame["latency_ms"] = int((time.perf_counter() - t0) * 1000)
    frame["screen_size"] = [meta["screen_w"], meta["screen_h"]]
    return frame


def health_check(context: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    ctx = context or {}
    cfg = ctx.get("config") or {}
    vision_rt = ctx.get("vision_runtime_manager")

    has_mss = True
    try:
        import mss  # noqa: F401
    except ImportError:
        has_mss = False

    if vision_rt is not None:
        st = vision_rt.get_status()
        model_ok = bool(st.get("model_available"))
        ram_free = st.get("free_ram_gb", 0.0)
        state = st.get("state", "idle")
        if model_ok:
            return {
                "available": has_mss,
                "driver_mode": "python",
                "details": f"CPU 3B 视觉模型就绪（状态: {state}, 端口 :{st.get('port', 8081)}, 剩余内存 {ram_free} GB, 0 VRAM）",
            }
        return {
            "available": False,
            "driver_mode": "python",
            "details": (
                f"截屏模块({'ok' if has_mss else 'missing'})，待放入 3B GGUF 与 mmproj 权重"
                f"（可用内存 {ram_free} GB；测试模式支持 dry_run/mock）"
            ),
        }

    vcfg = cfg.get("vision_llm") or {}
    root = Path(ctx.get("project_root") or DEFAULT_PROJECT_ROOT)
    m_path = Path(str(vcfg.get("model_path", "models/hollow-exec-vision-3b-q4_k_m.gguf")))
    mm_path = Path(str(vcfg.get("mmproj_path", "models/hollow-exec-vision-3b-mmproj.gguf")))
    if not m_path.is_absolute():
        m_path = (root / m_path).resolve()
    if not mm_path.is_absolute():
        mm_path = (root / mm_path).resolve()
    model_ready = m_path.exists() and mm_path.exists()
    return {
        "available": has_mss and model_ready,
        "driver_mode": "python",
        "details": (
            f"CPU 3B 视觉积木就绪（{m_path.name} + {mm_path.name}）"
            if model_ready
            else f"截屏模块就绪（mss={'ok' if has_mss else 'missing'}），等待放置 3B GGUF/mmproj 权重"
        ),
    }


def _policy_blocked_result(pol_reason: str, matched_app: Optional[str]) -> dict[str, Any]:
    return _result(
        False,
        output={
            "found": False,
            "policy_blocked": True,
            "policy_status": "blocked",
            "matched_app": matched_app,
            "allowed_ai_apps": ALLOWED_AI_SUMMARY,
        },
        error=pol_reason,
        driver_used="app_policy_guard",
    )


def _shell_bounds_in_frame(bounds: tuple[int, int, int, int], meta: dict[str, int]) -> tuple[int, int, int, int] | None:
    if "screen_left" not in meta or "screen_top" not in meta:
        return None
    left, top, right, bottom = bounds
    x0, y0 = meta["screen_left"], meta["screen_top"]
    x1, y1, x2, y2 = left - x0, top - y0, right - x0, bottom - y0
    ox, oy = meta["offset_x"], meta["offset_y"]
    if ox <= x1 < x2 <= ox + meta["crop_w"] and oy <= y1 < y2 <= oy + meta["crop_h"]:
        return x1, y1, x2, y2
    return None


def execute(action: str, params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    ctx = context or {}
    cfg = ctx.get("config") or {}

    if action not in ("scan_screen", "locate_target", "read_region_text", "diagnose_popup", "verify_state"):
        return _result(False, error=f"vision_eye 不支持的动作: {action}")

    pol = check_action_policy("vision_eye", action, params, config=cfg)
    if not pol.allowed:
        return _policy_blocked_result(pol.reason, pol.matched_app)
    if action == "locate_target" and isinstance(params.get("target_description"), str):
        text = params["target_description"]
        normalized = " ".join(unicodedata.normalize("NFKC", text).split())
        label, _ = shell_target(text)
        for candidate in dict.fromkeys((normalized, label)):
            if candidate and candidate != text:
                normalized_params = {**params, "target_description": candidate}
                pol = check_action_policy("vision_eye", action, normalized_params, config=cfg)
                if not pol.allowed:
                    return _policy_blocked_result(pol.reason, pol.matched_app)

    if action == "locate_target" and not str(params.get("target_description") or "").strip():
        return _result(False, error="缺少必需参数: target_description")
    if action == "verify_state" and not str(params.get("expected_state") or "").strip():
        return _result(False, error="缺少必需参数: expected_state")

    t0 = time.perf_counter()
    shell_icon = None
    window_title = params.get("window_title")
    shell_window = not window_title or shell_window_scope(window_title) is not None
    if (action == "locate_target" and shell_window and not params.get("dry_run")
            and not ctx.get("vision_dry_mode") and ctx.get("vision_test_image") is None
            and ctx.get("vision_mock_response") is None):
        shell_icon = find_shell_icon(params, ctx)
    img, meta = capture_screen(region=params.get("region"), context=ctx)
    screen_bounds = _shell_bounds_in_frame(shell_icon[2], meta) if shell_icon else None
    if screen_bounds is not None and shell_icon != find_shell_icon(params, ctx):
        screen_bounds = None
    sw, sh = meta["screen_w"], meta["screen_h"]
    ox, oy, cw, ch = meta["offset_x"], meta["offset_y"], meta["crop_w"], meta["crop_h"]

    try:
        if screen_bounds is not None:
            driver_used, label, _ = shell_icon
            raw = {"found": True, "target": label, "confidence": 1.0,
                   "element_type": "icon" if driver_used == "win32_desktop_icon" else "button",
                   "reason": "Windows shell reported the icon bounds."}
            ram_warning = None
        else:
            raw, driver_used, ram_warning = _call_vision_vlm(action, params, img, ctx)
    except Exception as exc:  # noqa: BLE001
        # Still save raw diagnostic screenshot so phone can see what happened
        frame = annotate_and_save_frame(
            img,
            meta=meta,
            annotations=[],
            action=action,
            banner_text=f"vision_eye.{action} 失败: {str(exc)[:60]}",
            context=ctx,
        )
        return _result(
            False,
            output={"annotated_image_id": frame["image_id"], "annotated_image_path": frame["path"]},
            artifacts=[frame["path"]],
            error=f"vision_eye.{action} 调用失败：{exc}",
            driver_used="vision_cpu_3b",
        )

    latency_ms = int((time.perf_counter() - t0) * 1000)
    vision_rt = ctx.get("vision_runtime_manager")
    if vision_rt is not None and driver_used == "vision_cpu_3b":
        vision_rt.record_latency(latency_ms)

    annotations: list[dict[str, Any]] = []
    output: dict[str, Any] = {}

    if action == "scan_screen":
        raw_apps = raw.get("visible_apps") if isinstance(raw.get("visible_apps"), list) else []
        visible_apps: list[dict[str, Any]] = []
        for item in raw_apps:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            bbox_full, c_norm, c_px = bbox_norm_to_fullscreen_and_px(
                item.get("bbox_norm"),
                screen_w=sw,
                screen_h=sh,
                offset_x=ox,
                offset_y=oy,
                crop_w=cw,
                crop_h=ch,
            )
            conf = round(max(0.0, min(1.0, float(item.get("confidence", 0.0)))), 3)
            app_pol = classify_app_name(name, config=cfg)
            app_entry = {
                "name": name,
                "bbox_norm": bbox_full,
                "center_norm": c_norm,
                "center_px": c_px,
                "confidence": conf,
                "policy_status": app_pol.status,
            }
            visible_apps.append(app_entry)
            annotations.append(
                {
                    "label": name,
                    "bbox_norm": bbox_full,
                    "center_norm": c_norm,
                    "confidence": conf,
                    "policy_status": app_pol.status,
                }
            )

        include_shortcuts = bool(params.get("include_desktop_shortcuts", True))
        shortcuts = scan_desktop_shortcuts(config=cfg) if include_shortcuts else []
        banner = f"scan_screen | {raw.get('scene_type', 'desktop')} | {len(visible_apps)} apps | {latency_ms}ms"
        frame = annotate_and_save_frame(img, meta=meta, annotations=annotations, action=action, banner_text=banner, context=ctx)
        output = {
            "scene_type": str(raw.get("scene_type") or "desktop"),
            "active_window_guess": str(raw.get("active_window_guess") or ""),
            "visible_apps": visible_apps,
            "desktop_shortcuts": shortcuts,
            "summary": str(raw.get("summary") or ""),
            "screen_size": [sw, sh],
            "annotated_image_id": frame["image_id"],
            "annotated_image_path": frame["path"],
            "latency_ms": latency_ms,
        }

    elif action == "locate_target":
        found = bool(raw.get("found", False))
        target_label = str(raw.get("target") or params.get("target_description") or "")
        # Double-check model output label against app policy too
        target_pol = classify_app_name(target_label, config=cfg)
        if not target_pol.allowed:
            return _policy_blocked_result(target_pol.reason, target_pol.matched_app)

        bbox_full = [0, 0, 0, 0]
        c_norm = [0, 0]
        c_px = [0, 0]
        if screen_bounds is not None:
            x1, y1, x2, y2 = screen_bounds
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            bbox_full = [clamp_norm(x1 * 1000 / sw), clamp_norm(y1 * 1000 / sh),
                         clamp_norm(x2 * 1000 / sw), clamp_norm(y2 * 1000 / sh)]
            c_norm = [clamp_norm(cx * 1000 / sw), clamp_norm(cy * 1000 / sh)]
            c_px = [cx + meta["screen_left"], cy + meta["screen_top"]]
        elif found:
            if isinstance(raw.get("bbox_norm"), (list, tuple)) and len(raw["bbox_norm"]) == 4:
                bbox_full, c_norm, c_px = bbox_norm_to_fullscreen_and_px(
                    raw["bbox_norm"],
                    screen_w=sw,
                    screen_h=sh,
                    offset_x=ox,
                    offset_y=oy,
                    crop_w=cw,
                    crop_h=ch,
                )
            if isinstance(raw.get("center_norm"), (list, tuple)) and len(raw["center_norm"]) == 2:
                fx, fy = crop_norm_to_fullscreen_norm(
                    raw["center_norm"][0],
                    raw["center_norm"][1],
                    screen_w=sw,
                    screen_h=sh,
                    offset_x=ox,
                    offset_y=oy,
                    crop_w=cw,
                    crop_h=ch,
                )
                c_norm = [fx, fy]
                px, py = norm_to_px(fx, fy, screen_w=sw, screen_h=sh)
                c_px = [px, py]
        conf = round(max(0.0, min(1.0, float(raw.get("confidence", 0.0)))), 3) if found else 0.0
        if found:
            annotations.append(
                {
                    "label": target_label,
                    "bbox_norm": bbox_full,
                    "center_norm": c_norm,
                    "confidence": conf,
                    "policy_status": target_pol.status,
                }
            )
        if screen_bounds is not None:
            annotations[-1].update(bbox_frame_px=screen_bounds, center_frame_px=[cx, cy])
        banner = (
            f"locate_target: {target_label} -> px={c_px} ({conf:.2f}) | {latency_ms}ms"
            if found
            else f"locate_target: {target_label} -> NOT FOUND | {latency_ms}ms"
        )
        frame = annotate_and_save_frame(img, meta=meta, annotations=annotations, action=action, banner_text=banner, context=ctx)
        output = {
            "found": found,
            "target": target_label,
            "bbox_norm": bbox_full,
            "center_norm": c_norm,
            "center_px": c_px,
            "element_type": str(raw.get("element_type") or "other"),
            "confidence": conf,
            "policy_status": target_pol.status,
            "reason": str(raw.get("reason") or ""),
            "screen_size": [sw, sh],
            "annotated_image_id": frame["image_id"],
            "annotated_image_path": frame["path"],
            "latency_ms": latency_ms,
        }
        if screen_bounds is not None:
            output["bbox_px"] = list(shell_icon[2])

    elif action == "read_region_text":
        raw_blocks = raw.get("text_blocks") if isinstance(raw.get("text_blocks"), list) else []
        blocks: list[dict[str, Any]] = []
        for blk in raw_blocks:
            if not isinstance(blk, dict):
                continue
            bbox_full, c_norm, _ = bbox_norm_to_fullscreen_and_px(
                blk.get("bbox_norm"),
                screen_w=sw,
                screen_h=sh,
                offset_x=ox,
                offset_y=oy,
                crop_w=cw,
                crop_h=ch,
            )
            role = str(blk.get("role") or "body")
            txt = str(blk.get("text") or "")
            blocks.append({"role": role, "text": txt, "bbox_norm": bbox_full})
            if any(v > 0 for v in bbox_full):
                annotations.append({"label": f"{role}: {txt[:20]}", "bbox_norm": bbox_full, "center_norm": c_norm})
        full_text = str(raw.get("full_text") or "\n".join(b["text"] for b in blocks if b["text"]))
        banner = f"read_region_text | {len(blocks)} blocks | {latency_ms}ms"
        frame = annotate_and_save_frame(img, meta=meta, annotations=annotations, action=action, banner_text=banner, context=ctx)
        output = {
            "text_blocks": blocks,
            "full_text": full_text,
            "annotated_image_id": frame["image_id"],
            "annotated_image_path": frame["path"],
            "latency_ms": latency_ms,
        }

    elif action == "diagnose_popup":
        has_popup = bool(raw.get("has_popup", False))
        popup_type = str(raw.get("popup_type") or ("info_notice" if has_popup else "none"))
        if popup_type not in VALID_POPUP_TYPES:
            popup_type = "info_notice" if has_popup else "none"
        if not has_popup:
            popup_type = "none"

        default_rec = {
            "none": "none",
            "info_notice": "close_safe",
            "confirm_warning": "confirm_user",
            "login_or_permission": "confirm_user",
            "error_dialog": "ask_cloud",
        }[popup_type]
        rec_action = str(raw.get("recommended_action") or default_rec)
        if rec_action not in VALID_POPUP_ACTIONS:
            rec_action = default_rec
        # Safety invariant: confirm_warning & login_or_permission NEVER recommend close_safe
        if popup_type in ("confirm_warning", "login_or_permission") and rec_action == "close_safe":
            rec_action = "confirm_user"

        raw_btns = raw.get("buttons") if isinstance(raw.get("buttons"), list) else []
        buttons: list[dict[str, Any]] = []
        for btn in raw_btns:
            if not isinstance(btn, dict):
                continue
            bbox_full, c_norm, c_px = bbox_norm_to_fullscreen_and_px(
                btn.get("bbox_norm"),
                screen_w=sw,
                screen_h=sh,
                offset_x=ox,
                offset_y=oy,
                crop_w=cw,
                crop_h=ch,
            )
            if isinstance(btn.get("center_norm"), (list, tuple)) and len(btn["center_norm"]) == 2:
                fx, fy = crop_norm_to_fullscreen_norm(
                    btn["center_norm"][0],
                    btn["center_norm"][1],
                    screen_w=sw,
                    screen_h=sh,
                    offset_x=ox,
                    offset_y=oy,
                    crop_w=cw,
                    crop_h=ch,
                )
                c_norm = [fx, fy]
                px, py = norm_to_px(fx, fy, screen_w=sw, screen_h=sh)
                c_px = [px, py]
            conf = round(max(0.0, min(1.0, float(btn.get("confidence", 0.0)))), 3)
            btn_entry = {
                "label": str(btn.get("label") or ""),
                "role": str(btn.get("role") or "ok"),
                "bbox_norm": bbox_full,
                "center_norm": c_norm,
                "center_px": c_px,
                "confidence": conf,
            }
            buttons.append(btn_entry)
            annotations.append(
                {
                    "label": f"[{btn_entry['role']}] {btn_entry['label']}",
                    "bbox_norm": bbox_full,
                    "center_norm": c_norm,
                    "confidence": conf,
                }
            )

        banner = f"diagnose_popup: {popup_type} -> {rec_action} | {len(buttons)} btns | {latency_ms}ms"
        frame = annotate_and_save_frame(img, meta=meta, annotations=annotations, action=action, banner_text=banner, context=ctx)
        output = {
            "has_popup": has_popup,
            "popup_type": popup_type,
            "title": str(raw.get("title") or ""),
            "error_text": str(raw.get("error_text") or ""),
            "buttons": buttons,
            "recommended_action": rec_action,
            "annotated_image_id": frame["image_id"],
            "annotated_image_path": frame["path"],
            "latency_ms": latency_ms,
        }

    else:  # verify_state
        matched = bool(raw.get("matched", False))
        conf = round(max(0.0, min(1.0, float(raw.get("confidence", 0.0)))), 3)
        obs = str(raw.get("observation") or "")
        blocking = bool(raw.get("blocking_popup", False))
        banner = f"verify_state: {'MATCHED' if matched else 'UNMATCHED'} ({conf:.2f}) | {latency_ms}ms"
        frame = annotate_and_save_frame(img, meta=meta, annotations=annotations, action=action, banner_text=banner, context=ctx)
        output = {
            "matched": matched,
            "confidence": conf,
            "observation": obs,
            "blocking_popup": blocking,
            "annotated_image_id": frame["image_id"],
            "annotated_image_path": frame["path"],
            "latency_ms": latency_ms,
        }

    if ram_warning:
        output["ram_warning"] = ram_warning
    if frame.get("dated_path"):
        output["dated_snapshot_path"] = frame["dated_path"]

    return _result(True, output=output, artifacts=[frame["path"]], driver_used=driver_used)
