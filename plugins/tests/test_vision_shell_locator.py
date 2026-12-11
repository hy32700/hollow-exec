"""Regression tests for the shell lookup before vision inference."""

from unittest.mock import Mock

import pytest
from PIL import Image

from plugins.vision_eye import adapter


@pytest.fixture
def live_input(monkeypatch, tmp_path):
    capture = Mock(return_value=(Image.new("RGB", (1000, 800)), {
        "screen_w": 1000, "screen_h": 800,
        "screen_left": -1000, "screen_top": 0,
        "offset_x": 0, "offset_y": 0, "crop_w": 1000, "crop_h": 800,
    }))
    lookup = Mock(return_value=None)
    vlm = Mock(return_value=({"found": False}, "vision_cpu_3b", None))
    monkeypatch.setattr(adapter, "capture_screen", capture)
    monkeypatch.setattr(adapter, "find_shell_icon", lookup, raising=False)
    monkeypatch.setattr(adapter, "_call_vision_vlm", vlm)
    return {"vision_logs_dir": str(tmp_path)}, lookup, capture, vlm


@pytest.mark.parametrize("driver", ["win32_desktop_icon", "windows_taskbar_uia"])
def test_shell_hit_preserves_physical_pixels_and_skips_model(live_input, driver):
    ctx, lookup, capture, vlm = live_input
    lookup.return_value = (driver, "\u8c46\u5305", (-961, 200, -921, 260))
    res = adapter.execute("locate_target", {"target_description": "\u8c46\u5305 \u56fe\u6807"}, ctx)
    assert res["ok"] and res["driver_used"] == driver
    assert res["output"]["bbox_norm"] == [39, 250, 79, 325]
    assert res["output"]["center_px"] == [-941, 230]
    assert res["output"]["policy_status"] == "allowed_ai"
    assert res["artifacts"]
    assert lookup.call_count == 2
    capture.assert_called_once()
    vlm.assert_not_called()


def test_blocked_before_all_screen_access(live_input):
    ctx, lookup, capture, vlm = live_input
    res = adapter.execute("locate_target", {"target_description": "Clash Verge"}, ctx)
    assert res["output"]["policy_status"] == "blocked"
    assert not res["artifacts"]
    for probe in (lookup, capture, vlm):
        probe.assert_not_called()


@pytest.mark.parametrize("candidate", [None, ("win32_desktop_icon", "\u8c46\u5305", (30, 20, 80, 60))])
def test_missing_or_outside_capture_falls_back(live_input, candidate):
    ctx, lookup, capture, vlm = live_input
    lookup.return_value = candidate
    result = adapter.execute("locate_target", {"target_description": "\u8c46\u5305"}, ctx)
    assert result["driver_used"] == "vision_cpu_3b"
    lookup.assert_called_once()
    capture.assert_called_once()
    vlm.assert_called_once()


def test_named_window_never_returns_a_shell_icon(live_input):
    ctx, lookup, capture, vlm = live_input
    result = adapter.execute("locate_target", {
        "target_description": "\u8c46\u5305", "window_title": "Edge"
    }, ctx)
    assert result["driver_used"] == "vision_cpu_3b"
    lookup.assert_not_called()
    vlm.assert_called_once()


def test_shell_window_hint_uses_shell_lookup(live_input):
    ctx, lookup, capture, vlm = live_input
    lookup.return_value = ("win32_desktop_icon", "\u8c46\u5305", (-961, 200, -921, 260))
    result = adapter.execute("locate_target", {
        "target_description": "\u8c46\u5305", "window_title": "\u684c\u9762"
    }, ctx)
    assert result["driver_used"] == "win32_desktop_icon"
    assert result["output"]["bbox_px"] == [-961, 200, -921, 260]
    assert lookup.call_count == 2
    vlm.assert_not_called()


def test_fullwidth_blacklist_is_blocked_before_io(live_input):
    ctx, lookup, capture, vlm = live_input
    result = adapter.execute("locate_target", {"target_description": "\uff23\uff4c\uff41\uff53\uff48 Verge"}, ctx)
    assert result["output"]["policy_status"] == "blocked"
    for probe in (lookup, capture, vlm):
        probe.assert_not_called()


def test_blocked_shell_alias_with_extra_spaces(live_input):
    ctx, lookup, capture, vlm = live_input
    result = adapter.execute("locate_target", {"target_description": "Kimi  Desktop"}, ctx)
    assert result["output"]["policy_status"] == "blocked"
    for probe in (lookup, capture, vlm):
        probe.assert_not_called()


def test_shell_position_change_during_capture_falls_back(live_input):
    ctx, lookup, capture, vlm = live_input
    lookup.side_effect = [
        ("win32_desktop_icon", "\u8c46\u5305", (-961, 200, -921, 260)),
        ("win32_desktop_icon", "\u8c46\u5305", (-900, 200, -860, 260)),
    ]
    result = adapter.execute("locate_target", {"target_description": "\u8c46\u5305"}, ctx)
    assert result["driver_used"] == "vision_cpu_3b"
    assert lookup.call_count == 2
    capture.assert_called_once()
    vlm.assert_called_once()


def test_shell_icon_near_top_keeps_source_pixels_visible(live_input):
    ctx, lookup, capture, _ = live_input
    _, meta = capture.return_value
    capture.return_value = Image.new("RGB", (1000, 800), (100, 120, 145)), meta
    lookup.return_value = ("win32_desktop_icon", "\u8c46\u5305", (-900, 4, -820, 62))
    result = adapter.execute("locate_target", {"target_description": "\u8c46\u5305"}, ctx)
    with Image.open(result["artifacts"][0]) as annotated:
        pixel = annotated.getpixel((110, 14))
        assert all(abs(actual - expected) < 20 for actual, expected in zip(pixel, (100, 120, 145)))


def test_icon_with_occluded_corner_is_not_a_shell_hit():
    from plugins.vision_eye.shell_locator import _ShellWindows

    windows = _ShellWindows.__new__(_ShellWindows)
    windows.hit = lambda point: 2 if point.x < 20 and point.y < 20 else 1
    windows.is_child = lambda *_: False
    assert not windows.unoccluded(1, (10, 10, 50, 50))


def test_visible_disabled_window_prevents_shell_hit():
    import ctypes
    from ctypes import wintypes

    from plugins.vision_eye.shell_locator import _ShellWindows

    windows = _ShellWindows.__new__(_ShellWindows)
    windows.hit = lambda _: 1
    windows.ancestor = lambda *_: 1
    windows.window = lambda hwnd, _: 2 if hwnd == 1 else None
    windows.visible = lambda _: True
    windows.enabled = lambda _: False
    windows.minimized = lambda _: False

    def window_rect(_, address):
        rect = ctypes.cast(address, ctypes.POINTER(wintypes.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 20, 20, 40, 40
        return True

    windows.window_rect = window_rect
    assert not windows.unoccluded(1, (10, 10, 50, 50))
    assert windows.unoccluded(1, (50, 50, 100, 100))
