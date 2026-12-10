"""Unit tests for plugins/vision_eye, plugins/desktop_uia XY/hotkey extension, and plugins/core_os app policy."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PLUGINS_DIR = PROJECT_ROOT / "plugins"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.schemas import BrickManifest


def _load_brick(brick_id: str) -> Any:
    path = PLUGINS_DIR / brick_id / "adapter.py"
    spec = importlib.util.spec_from_file_location(f"test_v02_brick_{brick_id}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_manifest(brick_id: str) -> dict[str, Any]:
    return json.loads((PLUGINS_DIR / brick_id / "manifest.json").read_text(encoding="utf-8"))


def _make_ctx(tmp_path: Path, **extra: Any) -> dict[str, Any]:
    ws = tmp_path / "workspace"
    rt = tmp_path / "runtime"
    (ws / "logs" / "vision").mkdir(parents=True, exist_ok=True)
    (ws / "outputs").mkdir(parents=True, exist_ok=True)
    (ws / "dropoff").mkdir(parents=True, exist_ok=True)
    (rt / "cache" / "tmp").mkdir(parents=True, exist_ok=True)
    dated_root = tmp_path / "dated_root"
    cfg = {
        "project": {"root_dir": str(tmp_path)},
        "dated_outputs": {"enable_dated_outputs": True, "dated_output_root": str(dated_root)},
        "vision_llm": {"max_image_dim": 960, "jpeg_quality": 82},
        "app_policy": {"enforce": True},
    }
    ctx = {
        "project_root": str(tmp_path),
        "workspace_dir": str(ws),
        "runtime_dir": str(rt),
        "dropoff_dir": str(ws / "dropoff"),
        "outputs_dir": str(ws / "outputs"),
        "logs_dir": str(ws / "logs"),
        "vision_logs_dir": str(ws / "logs" / "vision"),
        "config": cfg,
    }
    ctx.update(extra)
    return ctx


# ==============================================================================
# 1. vision_eye Brick Tests
# ==============================================================================


def test_vision_eye_manifest_schema_and_no_hardcoded_c_paths() -> None:
    manifest = _load_manifest("vision_eye")
    validated = BrickManifest.model_validate(manifest)
    assert validated.brick_id == "vision_eye"
    assert validated.cost_tier == "local_zero"
    action_names = [a.name for a in validated.actions]
    assert action_names == ["scan_screen", "locate_target", "read_region_text", "diagnose_popup", "verify_state"]
    assert all(a.risk_level == "safe" for a in validated.actions)

    for ext in ("*.py", "*.json"):
        for fp in (PLUGINS_DIR / "vision_eye").glob(ext):
            txt = fp.read_text(encoding="utf-8")
            assert "C:\\Users" not in txt
            assert "C:/Users" not in txt
            assert "C:\\Program Files" not in txt


def test_vision_eye_dpi_and_crop_coordinate_math() -> None:
    mod = _load_brick("vision_eye")
    # Full-screen 1920x1080 center
    px, py = mod.norm_to_px(500, 500, screen_w=1920, screen_h=1080)
    assert (px, py) == (960, 540)

    # HiDPI 2560x1600 cropped right half (offset_x=1280, crop_w=1280, offset_y=0, crop_h=1600)
    # Center of cropped right half (500, 250) -> full-screen norm (750, 250), physical px (1920, 400)
    fx, fy = mod.crop_norm_to_fullscreen_norm(
        500, 250, screen_w=2560, screen_h=1600, offset_x=1280, offset_y=0, crop_w=1280, crop_h=1600
    )
    assert (fx, fy) == (750, 250)
    cpx, cpy = mod.norm_to_px(
        500, 250, screen_w=2560, screen_h=1600, offset_x=1280, offset_y=0, crop_w=1280, crop_h=1600
    )
    assert (cpx, cpy) == (1920, 400)

    bbox, c_norm, c_px = mod.bbox_norm_to_fullscreen_and_px(
        [400, 200, 600, 300],
        screen_w=2560,
        screen_h=1600,
        offset_x=1280,
        offset_y=0,
        crop_w=1280,
        crop_h=1600,
    )
    assert bbox == [700, 200, 800, 300]
    assert c_norm == [750, 250]
    assert c_px == [1920, 400]


def test_vision_eye_all_five_actions_annotations_and_policy(tmp_path: Path) -> None:
    mod = _load_brick("vision_eye")
    synthetic_img = Image.new("RGB", (1920, 1080), color=(20, 24, 38))
    captured_frames: list[dict[str, Any]] = []

    def _mock_vlm(action: str, params: dict[str, Any], img: Any) -> dict[str, Any]:
        if action == "scan_screen":
            return {
                "scene_type": "desktop",
                "active_window_guess": "Desktop",
                "visible_apps": [
                    {"name": "WorkBuddy", "bbox_norm": [40, 80, 100, 160], "confidence": 0.96},
                    {"name": "Clash Verge", "bbox_norm": [40, 200, 100, 280], "confidence": 0.94},
                    {"name": "豆包", "bbox_norm": [140, 80, 200, 160], "confidence": 0.91},
                ],
                "summary": "桌面可见 WorkBuddy、豆包及受禁软件 Clash Verge",
            }
        if action == "locate_target":
            return {
                "found": True,
                "target": params["target_description"],
                "bbox_norm": [200, 100, 600, 150],
                "center_norm": [400, 125],
                "element_type": "search_bar",
                "confidence": 0.93,
                "reason": "位于浏览器顶部搜索栏",
            }
        if action == "read_region_text":
            return {
                "text_blocks": [{"role": "error", "text": "错误码 0x80070005：拒绝访问", "bbox_norm": [300, 400, 700, 500]}],
                "full_text": "错误码 0x80070005：拒绝访问",
            }
        if action == "diagnose_popup":
            return {
                "has_popup": True,
                "popup_type": "confirm_warning",
                "title": "未保存更改警告",
                "error_text": "是否放弃未保存的 CAD 图纸更改？",
                "buttons": [
                    {"label": "确定放弃", "role": "confirm", "bbox_norm": [400, 560, 480, 610], "confidence": 0.95},
                    {"label": "取消", "role": "cancel", "bbox_norm": [520, 560, 600, 610], "confidence": 0.97},
                ],
                "recommended_action": "close_safe",  # adapter safety invariant MUST upgrade to confirm_user!
            }
        return {
            "matched": True,
            "confidence": 0.92,
            "observation": "Edge 搜索结果页已加载完成",
            "blocking_popup": False,
        }

    ctx = _make_ctx(
        tmp_path,
        vision_test_image=synthetic_img,
        vision_mock_response=_mock_vlm,
        on_vision_frame=captured_frames.append,
        run_id="run_vis_test",
    )

    # 1. scan_screen tags policy_status & draws BLOCKED badge for Clash Verge
    s_res = mod.execute("scan_screen", {"include_desktop_shortcuts": False}, ctx)
    assert s_res["ok"] is True
    apps = {a["name"]: a for a in s_res["output"]["visible_apps"]}
    assert apps["WorkBuddy"]["policy_status"] == "allowed_ai"
    assert apps["豆包"]["policy_status"] == "allowed_ai"
    assert apps["Clash Verge"]["policy_status"] == "blocked"
    assert Path(s_res["output"]["annotated_image_path"]).exists()
    assert Path(s_res["output"]["dated_snapshot_path"]).exists()
    # Resized to <= 960px
    saved_im = Image.open(s_res["output"]["annotated_image_path"])
    assert max(saved_im.size) <= 960

    # 2. locate_target returns BOTH center_norm and center_px
    l_res = mod.execute("locate_target", {"target_description": "Edge 浏览器搜索框"}, ctx)
    assert l_res["ok"] is True
    assert l_res["output"]["found"] is True
    assert l_res["output"]["center_norm"] == [400, 125]
    assert l_res["output"]["center_px"] == [768, 135]

    # 3. locate_target MUST hard-block forbidden apps
    for bad_target in ("Claude 图标", "Cursor 窗口", "Clash Verge", "Antigravity", "Gemini", "Codex", "Grokbot"):
        b_res = mod.execute("locate_target", {"target_description": bad_target}, ctx)
        assert b_res["ok"] is False
        assert b_res["output"]["policy_blocked"] is True
        assert b_res["output"]["policy_status"] == "blocked"

    # 4. read_region_text
    r_res = mod.execute("read_region_text", {"focus_hint": "报错原文"}, ctx)
    assert r_res["ok"] is True
    assert "0x80070005" in r_res["output"]["full_text"]

    # 5. diagnose_popup enforces confirm_user invariant for confirm_warning
    p_res = mod.execute("diagnose_popup", {}, ctx)
    assert p_res["ok"] is True
    assert p_res["output"]["popup_type"] == "confirm_warning"
    assert p_res["output"]["recommended_action"] == "confirm_user"
    assert len(p_res["output"]["buttons"]) == 2
    assert p_res["output"]["buttons"][0]["center_px"] == [845, 632]

    # 6. verify_state
    v_res = mod.execute("verify_state", {"expected_state": "搜索结果页已打开"}, ctx)
    assert v_res["ok"] is True
    assert v_res["output"]["matched"] is True

    # Event bus callback received all 5 frames
    assert len(captured_frames) == 5

    # 7. Graceful dry_run without 3B GGUF weights
    dry_ctx = _make_ctx(tmp_path, vision_test_image=synthetic_img, vision_dry_mode=True)
    dry_res = mod.execute("scan_screen", {"include_desktop_shortcuts": False}, dry_ctx)
    assert dry_res["ok"] is True
    assert dry_res["driver_used"] == "vision_dry_mode"


# ==============================================================================
# 2. desktop_uia Coordinate & Hotkey Extension + Hard App Policy
# ==============================================================================


def test_desktop_uia_xy_hotkey_bounds_and_policy(tmp_path: Path) -> None:
    manifest = _load_manifest("desktop_uia")
    validated = BrickManifest.model_validate(manifest)
    risk_map = {a.name: a.risk_level for a in validated.actions}
    for act_name in ("click_xy", "double_click_xy", "type_at_xy", "press_hotkey"):
        assert risk_map[act_name] == "confirm"

    mod = _load_brick("desktop_uia")
    ctx = _make_ctx(
        tmp_path,
        desktop_uia_dry_run=True,
        test_screen_size=(2560, 1600),
        test_window_at_point={"handle": 101, "title": "Microsoft Edge", "pid": 1111, "process_name": "msedge.exe"},
        test_foreground_window={"handle": 101, "title": "Microsoft Edge", "pid": 1111, "process_name": "msedge.exe"},
    )

    # Valid physical pixel click
    ok_click = mod.execute("click_xy", {"x": 1280, "y": 800, "button": "left", "reason": "点击 Edge 搜索框"}, ctx)
    assert ok_click["ok"] is True
    assert ok_click["output"]["x"] == 1280 and ok_click["output"]["y"] == 800

    # Valid norm_1000 conversion to DPI physical pixels
    ok_norm = mod.execute(
        "double_click_xy", {"x": 500, "y": 250, "coord_space": "norm_1000", "reason": "双击打开 WorkBuddy"}, ctx
    )
    assert ok_norm["ok"] is True
    assert ok_norm["output"]["x"] == 1280 and ok_norm["output"]["y"] == 400

    # Out-of-bounds physical coordinates rejected
    oob = mod.execute("click_xy", {"x": 9999, "y": 100, "reason": "越界测试"}, ctx)
    assert oob["ok"] is False
    assert "超出" in (oob["error"] or "")

    # Valid type_at_xy
    ok_type = mod.execute(
        "type_at_xy", {"x": 500, "y": 120, "text": "机械原理齿轮传动", "clear_first": True, "press_enter": True}, ctx
    )
    assert ok_type["ok"] is True
    assert ok_type["output"]["chars_written"] == 8

    # Hard block when reason mentions forbidden app
    bad_reason = mod.execute("double_click_xy", {"x": 100, "y": 100, "reason": "双击打开 Antigravity"}, ctx)
    assert bad_reason["ok"] is False
    assert bad_reason["output"]["policy_blocked"] is True

    # Hard block when REAL window under (x, y) is a forbidden app even with innocent reason!
    ctx_clash_under = _make_ctx(
        tmp_path,
        desktop_uia_dry_run=True,
        test_screen_size=(1920, 1080),
        test_window_at_point={"handle": 202, "title": "Clash Verge", "pid": 2222, "process_name": "clash-verge.exe"},
    )
    sneaky_click = mod.execute("click_xy", {"x": 300, "y": 300, "reason": "点击普通按钮"}, ctx_clash_under)
    assert sneaky_click["ok"] is False
    assert sneaky_click["output"]["policy_blocked"] is True
    assert sneaky_click["output"]["matched_app"] == "Clash"

    # Dangerous hotkeys hard-blocked
    for bad_hk in ("Ctrl+Alt+Del", "Win+R", "Win+L"):
        hk_res = mod.execute("press_hotkey", {"keys": bad_hk, "reason": "测试快捷键"}, ctx)
        assert hk_res["ok"] is False
        assert hk_res["output"]["policy_blocked"] is True

    # Safe/normal hotkeys allowed in dry run on allowed window
    ok_hk = mod.execute("press_hotkey", {"keys": "Win+D", "reason": "显示桌面"}, ctx)
    assert ok_hk["ok"] is True
    assert ok_hk["output"]["keys"] == ["win", "d"]

    # Destructive hotkey (Alt+F4) blocked if foreground window is a forbidden app (Claude)
    ctx_fg_claude = _make_ctx(
        tmp_path,
        desktop_uia_dry_run=True,
        test_foreground_window={"handle": 303, "title": "Claude", "pid": 3333, "process_name": "claude.exe"},
    )
    blk_hk = mod.execute("press_hotkey", {"keys": "Alt+F4", "reason": "关闭当前窗口"}, ctx_fg_claude)
    assert blk_hk["ok"] is False
    assert blk_hk["output"]["policy_blocked"] is True

    # focus_window targeting forbidden app hard-blocked
    blk_focus = mod.execute("focus_window", {"window_title": "Cursor - main.py"}, ctx)
    assert blk_focus["ok"] is False
    assert blk_focus["output"]["policy_blocked"] is True


# ==============================================================================
# 3. core_os App Policy Enforcement
# ==============================================================================


def test_core_os_blocks_forbidden_app_shell_and_python_commands(tmp_path: Path) -> None:
    mod = _load_brick("core_os")
    ctx = _make_ctx(tmp_path)

    for bad_cmd in (
        "Start-Process 'clash-verge.exe'",
        "Stop-Process -Name mihomo -Force",
        "Start-Process Claude",
        "cursor .",
        "Start-Process Antigravity",
        "gemini --help",
    ):
        res = mod.execute("run_powershell", {"command": bad_cmd}, ctx)
        assert res["ok"] is False
        assert res["output"]["policy_blocked"] is True

    py_bad = mod.execute(
        "run_python_script",
        {"code": "import subprocess; subprocess.Popen(['clash-verge.exe'])"},
        ctx,
    )
    assert py_bad["ok"] is False
    assert py_bad["output"]["policy_blocked"] is True

    # Normal script continues to work cleanly
    py_ok = mod.execute("run_python_script", {"code": "print('WorkBuddy allowed OK')"}, ctx)
    assert py_ok["ok"] is True
    assert "WorkBuddy allowed OK" in py_ok["output"]["stdout"]
