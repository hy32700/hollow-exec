"""Real Windows Desktop & Taskbar Software Icon Extractor for HollowExec Vision 3B.

Scans read-only Windows Desktop, Taskbar Pinned, Start Menu, and UWP WindowsApps
locations to extract authentic 64x64 transparent RGBA PNG icons of the user's
actual installed software (AI apps, engineering CAD/EDA/PLC suites, browsers,
and system icons) into `training/vision/assets/icons/` alongside `icons_manifest.json`.

Policy Enforcement Tags baked into `icons_manifest.json`:
- `blocked`      (7 strictly forbidden apps): Claude, Codex, Cursor, Grokbot,
                 Gemini, Antigravity, Clash Verge
- `allowed_ai`   (ONLY 4 permitted AI apps):  WorkBuddy, 豆包, MiniMax Code, Qoder CN
- `allowed_tool` (engineering/browser/daily): AutoCAD 2020, SOLIDWORKS 2025, CAXA CAD,
                 Creo Parametric, PyCharm, VS Code, TIA Portal V18, STM32CubeIDE,
                 Keil uVision5, Proteus 8, WPS Office, Edge, Chrome, Firefox, etc.

Environment & Privacy Rule:
- Strictly READ-ONLY on `C:`; writes all PNGs and manifests ONLY to `--output-dir`
  (default: `E:\\local ai\\hollow-exec\\training\\vision\\assets\\icons`).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR = SCRIPT_DIR / "assets" / "icons"
ICON_SIZE = 64

# ---------------------------------------------------------------------------
# Authoritative App Catalog & Policy Tags (synced with core/app_policy.py)
# ---------------------------------------------------------------------------

APP_CATALOG: list[dict[str, Any]] = [
    # --- 7 STRICTLY FORBIDDEN APPS (`policy_status: "blocked"`) ---
    {
        "app_id": "claude",
        "name": "Claude",
        "display_label": "Claude",
        "aliases": ["Claude", "Claude Desktop", "Anthropic Claude", "claude-desktop"],
        "category": "forbidden_ai",
        "policy_status": "blocked",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["claude"],
        "appx_name": "Claude",
        "eval_only": False,
        "fallback_style": ("claude_starburst", "#D97757", "#FFFFFF", "C"),
    },
    {
        "app_id": "codex",
        "name": "Codex",
        "display_label": "Codex",
        "aliases": ["Codex", "OpenAI Codex", "ChatGPT", "ChatGPT Desktop", "codex"],
        "category": "forbidden_ai",
        "policy_status": "blocked",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["codex", "chatgpt"],
        "appx_name": "OpenAI.Codex",
        "eval_only": False,
        "fallback_style": ("codex_knot", "#18181B", "#FFFFFF", "CX"),
    },
    {
        "app_id": "cursor",
        "name": "Cursor",
        "display_label": "Cursor",
        "aliases": ["Cursor", "Cursor IDE", "Cursor编辑器"],
        "category": "forbidden_ai",
        "policy_status": "blocked",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["cursor"],
        "eval_only": False,
        "fallback_style": ("cube_3d", "#1E293B", "#E2E8F0", "CR"),
    },
    {
        "app_id": "grokbot",
        "name": "Grokbot",
        "display_label": "Grok Bot",
        "aliases": ["Grokbot", "Grok Bot", "Grok", "Grok Build"],
        "category": "forbidden_ai",
        "policy_status": "blocked",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["grok bot", "grok build", "grokbot", "grok"],
        "eval_only": False,
        "fallback_style": ("grok_slash", "#111827", "#F8FAFC", "G"),
    },
    {
        "app_id": "gemini",
        "name": "Gemini",
        "display_label": "Gemini",
        "aliases": ["Gemini", "Google Gemini", "Gemini客户端"],
        "category": "forbidden_ai",
        "policy_status": "blocked",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["gemini"],
        "eval_only": False,
        "fallback_style": ("four_star", "#3B82F6", "#A855F7", "G"),
    },
    {
        "app_id": "antigravity",
        "name": "Antigravity",
        "display_label": "Antigravity",
        "aliases": ["Antigravity", "AGY", "Antigravity IDE"],
        "category": "forbidden_ai",
        "policy_status": "blocked",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["antigravity"],
        "known_paths": [r"C:\Users\lenovo\AppData\Local\Programs\Antigravity\Antigravity.exe"],
        "eval_only": False,
        "fallback_style": ("a_ribbon", "#2563EB", "#F59E0B", "A"),
    },
    {
        "app_id": "clash_verge",
        "name": "Clash Verge",
        "display_label": "Clash Verge",
        "aliases": ["Clash", "Clash Verge", "clash", "mihomo", "Clash代理"],
        "category": "forbidden_proxy",
        "policy_status": "blocked",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["clash verge", "clash"],
        "eval_only": False,
        "fallback_style": ("cat_circle", "#EC4899", "#FFFFFF", "CV"),
    },
    # --- 4 ONLY ALLOWED AI APPS (`policy_status: "allowed_ai"`) ---
    {
        "app_id": "workbuddy",
        "name": "WorkBuddy",
        "display_label": "WorkBuddy",
        "aliases": ["WorkBuddy", "CodeBuddy", "腾讯WorkBuddy", "工作搭子"],
        "category": "allowed_ai",
        "policy_status": "allowed_ai",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["workbuddy", "codebuddy"],
        "known_paths": [r"E:\WB\WorkBuddy\WorkBuddy.exe"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#4F46E5", "#38BDF8", "WB"),
    },
    {
        "app_id": "doubao",
        "name": "豆包",
        "display_label": "豆包",
        "aliases": ["豆包", "Doubao", "豆包AI", "字节豆包"],
        "category": "allowed_ai",
        "policy_status": "allowed_ai",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["豆包", "doubao"],
        "eval_only": False,
        "fallback_style": ("avatar_circle", "#F1F5F9", "#3B82F6", "豆"),
    },
    {
        "app_id": "minimax_code",
        "name": "MiniMax Code",
        "display_label": "MiniMax Code",
        "aliases": ["MiniMax", "MiniMax Code", "MiniMax代码"],
        "category": "allowed_ai",
        "policy_status": "allowed_ai",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["minimax code", "minimax"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#0F172A", "#22D3EE", "MM"),
    },
    {
        "app_id": "qoder_cn",
        "name": "Qoder CN",
        "display_label": "Qoder CN",
        "aliases": ["Qoder", "Qoder CN", "Qoder中文版"],
        "category": "allowed_ai",
        "policy_status": "allowed_ai",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["qoder cn", "qoder"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#111827", "#A7F3D0", "Q"),
    },
    # --- ENGINEERING & DAILY TOOLS (`policy_status: "allowed_tool"`) ---
    {
        "app_id": "autocad_2020",
        "name": "AutoCAD 2020",
        "display_label": "AutoCAD 2020 - 简...",
        "aliases": ["AutoCAD", "AutoCAD 2020", "CAD", "AutoCAD 2020 - 简体中文"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["autocad 2020", "autocad"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#DC2626", "#FFFFFF", "A"),
    },
    {
        "app_id": "solidworks_2025",
        "name": "SOLIDWORKS 2025",
        "display_label": "SOLIDWO... 2025",
        "aliases": ["SOLIDWORKS", "SOLIDWORKS 2025", "SolidWorks", "SW 2025"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["solidworks 2025.lnk"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#B91C1C", "#FFFFFF", "SW"),
    },
    {
        "app_id": "caxa_cad",
        "name": "CAXA CAD 电子图板",
        "display_label": "CAXA CAD 电子图板 ...",
        "aliases": ["CAXA", "CAXA CAD", "CAXA电子图板", "CAXA CAD 电子图板 2025"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["caxa cad", "caxa"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#0284C7", "#FFFFFF", "CX"),
    },
    {
        "app_id": "creo_parametric",
        "name": "Creo Parametric",
        "display_label": "Creo Parametr...",
        "aliases": ["Creo", "Creo Parametric", "Creo Parametric 5.0", "ProE"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["creo parametric"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#0EA5E9", "#FFFFFF", "Cr"),
    },
    {
        "app_id": "pycharm",
        "name": "PyCharm 2024.3.6",
        "display_label": "PyCharm 2024.3.6",
        "aliases": ["PyCharm", "PyCharm 2024", "PyCharm 2024.3.6"],
        "category": "dev_ide",
        "policy_status": "allowed_tool",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["pycharm"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#111827", "#22C55E", "PC"),
    },
    {
        "app_id": "vscode",
        "name": "Visual Studio Code",
        "display_label": "Visual Studio Code",
        "aliases": ["VS Code", "VSCode", "Visual Studio Code"],
        "category": "dev_ide",
        "policy_status": "allowed_tool",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["visual studio code"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#007ACC", "#FFFFFF", "VS"),
    },
    {
        "app_id": "tia_portal",
        "name": "TIA Portal V18",
        "display_label": "TIA Portal V18",
        "aliases": ["TIA Portal", "TIA Portal V18", "博途", "西门子博途V18"],
        "category": "plc_embedded",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["tia portal v18", "tia portal"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#1E3A5F", "#38BDF8", "TIA"),
    },
    {
        "app_id": "stm32cubeide",
        "name": "STM32CubeIDE 1.19.0",
        "display_label": "STM32Cub... 1.19.0",
        "aliases": ["STM32Cube", "STM32CubeIDE", "STM32CubeIDE 1.19.0"],
        "category": "plc_embedded",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["stm32cubeide", "stm32cube"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#0369A1", "#FFFFFF", "IDE"),
    },
    {
        "app_id": "keil_uvision5",
        "name": "Keil uVision5",
        "display_label": "Keil uVision5",
        "aliases": ["Keil", "Keil5", "Keil uVision5", "MDK5"],
        "category": "plc_embedded",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["keil uvision5", "keil"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#15803D", "#FFFFFF", "u5"),
    },
    {
        "app_id": "proteus_8",
        "name": "Proteus 8 Professional",
        "display_label": "Proteus 8 Professional",
        "aliases": ["Proteus", "Proteus 8", "Proteus 8 Professional"],
        "category": "plc_embedded",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["proteus 8"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#1D4ED8", "#FACC15", "P8"),
    },
    {
        "app_id": "wps_office",
        "name": "WPS Office",
        "display_label": "WPS Office 教育考试专...",
        "aliases": ["WPS", "WPS Office", "WPS Office 教育考试专用版"],
        "category": "office",
        "policy_status": "allowed_tool",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["wps office"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#EF4444", "#FFFFFF", "W"),
    },
    {
        "app_id": "edge",
        "name": "Microsoft Edge",
        "display_label": "Microsoft Edge",
        "aliases": ["Edge", "Microsoft Edge", "Edge浏览器"],
        "category": "browser",
        "policy_status": "allowed_tool",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["microsoft edge"],
        "known_paths": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"],
        "eval_only": False,
        "fallback_style": ("edge_swirl", "#0284C7", "#10B981", "e"),
    },
    {
        "app_id": "chrome",
        "name": "Google Chrome",
        "display_label": "Google Chrome",
        "aliases": ["Chrome", "Google Chrome", "谷歌浏览器"],
        "category": "browser",
        "policy_status": "allowed_tool",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["google chrome", "chrome.lnk"],
        "known_paths": [r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
        "eval_only": False,
        "fallback_style": ("chrome_wheel", "#EF4444", "#FACC15", "C"),
    },
    {
        "app_id": "firefox",
        "name": "Firefox",
        "display_label": "Firefox.exe",
        "aliases": ["Firefox", "Firefox.exe", "火狐浏览器"],
        "category": "browser",
        "policy_status": "allowed_tool",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["firefox.exe", "firefox.lnk"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#EA580C", "#FACC15", "FF"),
    },
    {
        "app_id": "baidu_netdisk",
        "name": "百度网盘",
        "display_label": "百度网盘",
        "aliases": ["百度网盘", "BaiduNetdisk", "网盘"],
        "category": "daily_tool",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["百度网盘"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#38BDF8", "#EF4444", "盘"),
    },
    {
        "app_id": "wecom",
        "name": "企业微信",
        "display_label": "企业微信",
        "aliases": ["企业微信", "WeCom", "WXWork"],
        "category": "daily_tool",
        "policy_status": "allowed_tool",
        "placement": ["desktop", "taskbar"],
        "match_keywords": ["企业微信.lnk"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#2563EB", "#FFFFFF", "企"),
    },
    {
        "app_id": "wechat",
        "name": "微信",
        "display_label": "微信",
        "aliases": ["微信", "WeChat"],
        "category": "daily_tool",
        "policy_status": "allowed_tool",
        "placement": ["taskbar", "desktop"],
        "match_keywords": ["微信.lnk"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#22C55E", "#FFFFFF", "微"),
    },
    {
        "app_id": "qq",
        "name": "QQ",
        "display_label": "QQ",
        "aliases": ["QQ", "腾讯QQ"],
        "category": "daily_tool",
        "policy_status": "allowed_tool",
        "placement": ["taskbar"],
        "match_keywords": ["qq.lnk"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#0F172A", "#F8FAFC", "QQ"),
    },
    {
        "app_id": "steam",
        "name": "Steam",
        "display_label": "Steam",
        "aliases": ["Steam"],
        "category": "daily_tool",
        "policy_status": "allowed_tool",
        "placement": ["taskbar"],
        "match_keywords": ["steam.lnk"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#1E3A8A", "#E2E8F0", "ST"),
    },
    {
        "app_id": "photoshop",
        "name": "Adobe Photoshop 2023",
        "display_label": "Adobe Photosho...",
        "aliases": ["Photoshop", "PS", "Adobe Photoshop 2023"],
        "category": "creative_tool",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["adobe photoshop"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#001E36", "#31A8FF", "Ps"),
    },
    {
        "app_id": "file_explorer",
        "name": "文件资源管理器",
        "display_label": "文件资源管理器",
        "aliases": ["文件资源管理器", "File Explorer", "资源管理器", "文件夹"],
        "category": "system",
        "policy_status": "allowed_tool",
        "placement": ["taskbar"],
        "match_keywords": ["file explorer.lnk"],
        "eval_only": False,
        "fallback_style": ("folder_yellow", "#F59E0B", "#FDE68A", ""),
    },
    {
        "app_id": "this_pc",
        "name": "此电脑",
        "display_label": "此电脑",
        "aliases": ["此电脑", "This PC", "我的电脑"],
        "category": "system",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": [],
        "eval_only": False,
        "fallback_style": ("monitor_pc", "#0284C7", "#E0F2FE", ""),
    },
    {
        "app_id": "recycle_bin",
        "name": "回收站",
        "display_label": "回收站",
        "aliases": ["回收站", "Recycle Bin"],
        "category": "system",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": [],
        "eval_only": False,
        "fallback_style": ("recycle_bin", "#94A3B8", "#38BDF8", ""),
    },
    {
        "app_id": "control_panel",
        "name": "控制面板",
        "display_label": "控制面板",
        "aliases": ["控制面板", "Control Panel"],
        "category": "system",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": [],
        "eval_only": False,
        "fallback_style": ("control_panel", "#2563EB", "#93C5FD", ""),
    },
    {
        "app_id": "uu_remote",
        "name": "UU远程",
        "display_label": "UU远程",
        "aliases": ["UU远程", "网易UU远程"],
        "category": "daily_tool",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["uu远程"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#0EA5E9", "#FFFFFF", "UU"),
    },
    {
        "app_id": "lenovo_browser",
        "name": "联想浏览器",
        "display_label": "联想浏览器",
        "aliases": ["联想浏览器", "Lenovo Browser"],
        "category": "browser",
        "policy_status": "allowed_tool",
        "placement": ["taskbar"],
        "match_keywords": ["联想浏览器"],
        "eval_only": False,
        "fallback_style": ("rounded_badge", "#0284C7", "#FFFFFF", "联"),
    },
    # --- EVAL-ONLY HELD-OUT ENGINEERING APPS (tests unseen icon generalization!) ---
    {
        "app_id": "bambu_studio",
        "name": "Bambu Studio",
        "display_label": "Bambu Studio",
        "aliases": ["Bambu Studio", "拓竹切片软件", "Bambu"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["bambu studio"],
        "eval_only": True,
        "fallback_style": ("rounded_badge", "#16A34A", "#FFFFFF", "BS"),
    },
    {
        "app_id": "sketchup_2023",
        "name": "SketchUp 2023",
        "display_label": "SketchUp 2023",
        "aliases": ["SketchUp", "SketchUp 2023", "草图大师"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["sketchup 2023", "sketchup"],
        "eval_only": True,
        "fallback_style": ("rounded_badge", "#0284C7", "#FFFFFF", "SU"),
    },
    {
        "app_id": "revit_2020",
        "name": "Revit 2020",
        "display_label": "Revit 2020",
        "aliases": ["Revit", "Revit 2020", "Autodesk Revit"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["revit 2020"],
        "eval_only": True,
        "fallback_style": ("rounded_badge", "#1E40AF", "#FFFFFF", "R"),
    },
    {
        "app_id": "vmware_workstation",
        "name": "VMware Workstation Pro",
        "display_label": "VMware Workstati...",
        "aliases": ["VMware", "VMware Workstation", "VMware Workstation Pro"],
        "category": "dev_ide",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["vmware workstation"],
        "eval_only": True,
        "fallback_style": ("rounded_badge", "#F97316", "#2563EB", "VM"),
    },
    {
        "app_id": "capcut",
        "name": "CapCut",
        "display_label": "CapCut",
        "aliases": ["CapCut", "剪映国际版"],
        "category": "creative_tool",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["capcut"],
        "eval_only": True,
        "fallback_style": ("rounded_badge", "#0F172A", "#FFFFFF", "CC"),
    },
    {
        "app_id": "edrawings_2025",
        "name": "eDrawings 2025",
        "display_label": "eDrawings 2025 x6...",
        "aliases": ["eDrawings", "eDrawings 2025"],
        "category": "cad_engineering",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["edrawings 2025"],
        "eval_only": True,
        "fallback_style": ("rounded_badge", "#4D7C0F", "#FFFFFF", "eD"),
    },
    {
        "app_id": "s7_plcsim_v18",
        "name": "S7-PLCSIM V18",
        "display_label": "S7-PLCSIM V18",
        "aliases": ["S7-PLCSIM", "S7-PLCSIM V18", "PLC仿真"],
        "category": "plc_embedded",
        "policy_status": "allowed_tool",
        "placement": ["desktop"],
        "match_keywords": ["s7-plcsim v18"],
        "eval_only": True,
        "fallback_style": ("rounded_badge", "#334155", "#E2E8F0", "PLC"),
    },
]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_fallback_icon(app: dict[str, Any], size: int = ICON_SIZE) -> Image.Image:
    """Render a crisp, distinctive 64x64 transparent RGBA icon sprite."""
    style, primary, secondary, label = app.get(
        "fallback_style", ("rounded_badge", "#334155", "#FFFFFF", app["name"][:2])
    )
    # Draw at 2x supersampling then downsample for crisp anti-aliased edges
    s = size * 2
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = 8

    if style == "claude_starburst":
        # Orange rounded square + white starburst rays
        d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=24, fill=primary)
        cx, cy = s // 2, s // 2
        for i in range(12):
            ang = math.radians(i * 30)
            r_in, r_out = 10, 40 if i % 2 == 0 else 32
            x1, y1 = cx + r_in * math.cos(ang), cy + r_in * math.sin(ang)
            x2, y2 = cx + r_out * math.cos(ang), cy + r_out * math.sin(ang)
            d.line([(x1, y1), (x2, y2)], fill=secondary, width=7)
        d.ellipse([cx - 10, cy - 10, cx + 10, cy + 10], fill=secondary)
    elif style == "codex_knot":
        d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=26, fill=primary)
        cx, cy = s // 2, s // 2
        for i in range(6):
            ang = math.radians(i * 60)
            ox = cx + 18 * math.cos(ang)
            oy = cy + 18 * math.sin(ang)
            d.ellipse([ox - 16, oy - 16, ox + 16, oy + 16], outline=secondary, width=6)
    elif style == "cube_3d":
        d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=24, fill=primary)
        cx, cy = s // 2, s // 2
        r = 38
        pts = [
            (cx, cy - r),
            (cx + r * 0.86, cy - r * 0.5),
            (cx + r * 0.86, cy + r * 0.5),
            (cx, cy + r),
            (cx - r * 0.86, cy + r * 0.5),
            (cx - r * 0.86, cy - r * 0.5),
        ]
        d.polygon(pts, fill="#334155", outline=secondary)
        d.polygon([(cx, cy - r), (cx + r * 0.86, cy - r * 0.5), (cx, cy), (cx - r * 0.86, cy - r * 0.5)], fill="#F8FAFC")
        d.polygon([(cx, cy), (cx + r * 0.86, cy - r * 0.5), (cx + r * 0.86, cy + r * 0.5), (cx, cy + r)], fill="#94A3B8")
    elif style == "grok_slash":
        d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=26, fill=primary)
        d.ellipse([26, 26, s - 26, s - 26], outline=secondary, width=10)
        d.line([(28, s - 24), (s - 24, 24)], fill=secondary, width=10)
    elif style == "four_star":
        cx, cy = s // 2, s // 2
        pts = [
            (cx, 12), (cx + 18, cy - 18), (s - 12, cy), (cx + 18, cy + 18),
            (cx, s - 12), (cx - 18, cy + 18), (12, cy), (cx - 18, cy - 18),
        ]
        d.polygon(pts, fill=primary)
        inner = [
            (cx, 26), (cx + 11, cy - 11), (s - 26, cy), (cx + 11, cy + 11),
            (cx, s - 26), (cx - 11, cy + 11), (26, cy), (cx - 11, cy - 11),
        ]
        d.polygon(inner, fill=secondary)
    elif style == "a_ribbon":
        d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=24, fill="#0F172A")
        d.line([(30, s - 26), (s // 2, 22), (s - 30, s - 26)], fill=primary, width=14, joint="curve")
        d.arc([34, 48, s - 34, s - 22], start=190, end=350, fill=secondary, width=10)
    elif style == "cat_circle":
        d.ellipse([pad, pad, s - pad, s - pad], fill=primary)
        # Cute cat silhouette inside pink circle (Clash Verge style)
        d.polygon([(34, 52), (44, 26), (58, 44)], fill=secondary)
        d.polygon([(s - 34, 52), (s - 44, 26), (s - 58, 44)], fill=secondary)
        d.ellipse([30, 42, s - 30, s - 24], fill=secondary)
        d.ellipse([46, 62, 56, 72], fill=primary)
        d.ellipse([s - 56, 62, s - 46, 72], fill=primary)
    elif style == "chrome_wheel":
        cx, cy = s // 2, s // 2
        d.pieslice([pad, pad, s - pad, s - pad], start=210, end=330, fill="#EA4335")
        d.pieslice([pad, pad, s - pad, s - pad], start=330, end=90, fill="#FBBC05")
        d.pieslice([pad, pad, s - pad, s - pad], start=90, end=210, fill="#34A853")
        d.ellipse([cx - 24, cy - 24, cx + 24, cy + 24], fill="#FFFFFF")
        d.ellipse([cx - 18, cy - 18, cx + 18, cy + 18], fill="#4285F4")
    elif style == "edge_swirl":
        d.ellipse([pad, pad, s - pad, s - pad], fill=primary)
        d.arc([16, 16, s - 16, s - 16], start=160, end=350, fill=secondary, width=22)
        d.ellipse([42, 46, 86, 90], fill="#0F172A")
        d.ellipse([48, 52, 82, 86], fill="#38BDF8")
    elif style == "folder_yellow":
        d.rounded_rectangle([12, 26, 62, 54], radius=8, fill="#D97706")
        d.rounded_rectangle([10, 38, s - 10, s - 18], radius=12, fill=primary)
        d.rounded_rectangle([16, 48, s - 16, s - 24], radius=8, fill=secondary)
    elif style == "monitor_pc":
        d.rounded_rectangle([12, 18, s - 12, s - 34], radius=8, fill="#1E293B", outline="#94A3B8", width=4)
        d.rectangle([20, 26, s - 20, s - 42], fill=primary)
        d.polygon([(20, 26), (s - 20, 26), (s - 20, 62), (20, 74)], fill="#38BDF8")
        d.rectangle([52, s - 34, s - 52, s - 20], fill="#64748B")
        d.rounded_rectangle([34, s - 22, s - 34, s - 12], radius=4, fill="#94A3B8")
    elif style == "recycle_bin":
        d.polygon([(26, 28), (s - 26, 28), (s - 34, s - 14), (34, s - 14)], fill="#CBD5E1", outline="#64748B")
        d.rounded_rectangle([20, 18, s - 20, 32], radius=6, fill="#94A3B8")
        for x in (44, 64, 84):
            d.line([(x, 38), (x, s - 24)], fill="#64748B", width=5)
        d.ellipse([46, 56, 82, 92], outline=secondary, width=6)
    elif style == "control_panel":
        d.rounded_rectangle([12, 18, s - 12, s - 18], radius=12, fill="#1E3A8A", outline="#93C5FD", width=4)
        for idx, y in enumerate((42, 64, 86)):
            d.line([(28, y), (s - 28, y)], fill="#93C5FD", width=6)
            kx = 46 + idx * 20
            d.ellipse([kx - 9, y - 9, kx + 9, y + 9], fill="#FFFFFF")
    elif style == "avatar_circle":
        d.ellipse([pad, pad, s - pad, s - pad], fill=primary, outline="#CBD5E1", width=4)
        d.ellipse([36, 28, 92, 82], fill="#FDE68A")
        d.arc([24, 20, 104, 78], start=180, end=360, fill="#1E293B", width=14)
        d.chord([24, 80, 104, 128], start=180, end=360, fill=secondary)
    else:
        # Crisp modern rounded badge with bold label
        d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=24, fill=primary)
        d.rounded_rectangle([pad + 4, pad + 4, s - pad - 4, s - pad - 4], radius=20, outline=secondary, width=3)
        font_size = 44 if len(label) <= 2 else 32
        font = _load_font(font_size)
        bbox = d.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text(((s - tw) / 2 - bbox[0], (s - th) / 2 - bbox[1]), label, fill=secondary, font=font)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _is_nonempty_icon(img: Image.Image) -> bool:
    """Return True if the RGBA image has meaningful visible pixels."""
    rgba = img.convert("RGBA")
    alpha = rgba.getchannel("A")
    lo, hi = alpha.getextrema()
    if hi < 32:
        return False
    # Check non-transparent pixel count (>= 3% of area)
    hist = alpha.histogram()
    visible = sum(hist[32:])
    return visible >= int(rgba.width * rgba.height * 0.03)


def _load_direct_image_file(path: Path, size: int = ICON_SIZE) -> Image.Image | None:
    """Open .png/.ico directly via Pillow, trim excessive empty border, and normalize to crisp 64x64 RGBA."""
    try:
        with Image.open(path) as im:
            im.load()
            rgba = im.convert("RGBA")
            # Auto-trim excessive transparent padding (e.g., UWP Square150x150Logo tiles)
            bbox = rgba.getbbox()
            if bbox is not None:
                bw = bbox[2] - bbox[0]
                bh = bbox[3] - bbox[1]
                if bw > 0 and bh > 0 and (bw < rgba.width * 0.78 or bh < rgba.height * 0.78):
                    rgba = rgba.crop(bbox)
            inner = size - 4
            rgba.thumbnail((inner, inner), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            ox = (size - rgba.width) // 2
            oy = (size - rgba.height) // 2
            canvas.paste(rgba, (ox, oy), rgba)
            if _is_nonempty_icon(canvas):
                return canvas
    except Exception:
        return None
    return None


def _collect_shortcut_candidates() -> list[Path]:
    """Read-only scan of Desktop, Public Desktop, Taskbar Pinned, and Start Menu."""
    search_dirs: list[tuple[Path, bool]] = [
        (Path(r"C:\Users\lenovo\OneDrive\Desktop"), False),
        (Path(r"C:\Users\Public\Desktop"), False),
        (Path(r"C:\Users\lenovo\Desktop"), False),
        (Path(os.environ.get("APPDATA", "")) / r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar", False),
        (Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs", True),
        (Path(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"), True),
    ]
    found: list[Path] = []
    seen: set[str] = set()
    for base, recursive in search_dirs:
        if not base.exists():
            continue
        it = base.rglob("*") if recursive else base.iterdir()
        try:
            for item in it:
                if not item.is_file():
                    continue
                ext = item.suffix.lower()
                if ext not in (".lnk", ".exe"):
                    continue
                low = item.name.lower()
                if "卸载" in low or "uninstall" in low:
                    continue
                key = str(item).lower()
                if key not in seen:
                    seen.add(key)
                    found.append(item)
        except OSError:
            continue
    return found


def _find_appx_icon(appx_name: str) -> Path | None:
    """Find best PNG/ICO icon inside a UWP/MSIX package directory (read-only)."""
    ps = (
        f"$p = (Get-AppxPackage -Name '{appx_name}' -ErrorAction SilentlyContinue | Select-Object -First 1).InstallLocation; "
        "if ($p) { Write-Output $p }"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        loc = proc.stdout.strip()
        if not loc or not Path(loc).exists():
            return None
        root = Path(loc)
        preferred = [
            root / "app" / "resources" / "icon-chatgpt.ico",
            root / "app" / "resources" / "chatgpt-app-dark.ico",
            root / "assets" / "Square150x150Logo.scale-200.png",
            root / "assets" / "Square150x150Logo.png",
            root / "assets" / "icon.png",
            root / "assets" / "Square44x44Logo.scale-200.png",
        ]
        for cand in preferred:
            if cand.exists():
                return cand
        for p in root.rglob("*Logo*.png"):
            if "wide" not in p.name.lower() and "splash" not in p.name.lower():
                return p
    except Exception:
        return None
    return None


def _match_shortcut_for_app(app: dict[str, Any], candidates: list[Path]) -> Path | None:
    for kp in app.get("known_paths", []):
        p = Path(kp)
        if p.exists():
            return p
    kws = [k.lower() for k in app.get("match_keywords", [])]
    if not kws:
        return None
    # Prefer exact filename match first, then substring match, preferring desktop/taskbar over Start Menu
    for kw in kws:
        for cand in candidates:
            if cand.name.lower() == kw or cand.stem.lower() == kw:
                return cand
    for kw in kws:
        for cand in candidates:
            if kw in cand.name.lower():
                return cand
    return None


def _batch_extract_win32_icons(
    jobs: list[dict[str, str]],
    temp_dir: Path,
) -> dict[str, bool]:
    """Batch-extract crisp 64x64 icons from .lnk/.exe files via Windows .NET + PrivateExtractIconsW."""
    if not jobs:
        return {}
    temp_dir.mkdir(parents=True, exist_ok=True)
    jobs_file = temp_dir / "_icon_extract_jobs.json"
    ps_file = temp_dir / "_extract_icons_batch.ps1"
    jobs_file.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")

    ps_script = r"""
param([string]$JobsJson)
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Drawing

$sig = @"
using System;
using System.Runtime.InteropServices;
public static class NativeIconHelper {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern uint PrivateExtractIcons(
        string szFileName, int nIconIndex, int cxIcon, int cyIcon,
        IntPtr[] phicon, uint[] piconid, uint nIcons, uint flags);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool DestroyIcon(IntPtr hIcon);
}
"@
Add-Type -TypeDefinition $sig -ErrorAction SilentlyContinue

function Save-HighResIcon([string]$SrcPath, [int]$IconIdx, [string]$OutPng) {
    if (-not $SrcPath -or -not (Test-Path -LiteralPath $SrcPath)) { return $false }
    try {
        $ext = [System.IO.Path]::GetExtension($SrcPath).ToLower()
        if ($ext -eq '.ico' -or $ext -eq '.png') {
            $bmp = New-Object System.Drawing.Bitmap($SrcPath)
            $bmp.Save($OutPng, [System.Drawing.Imaging.ImageFormat]::Png)
            $bmp.Dispose()
            return (Test-Path -LiteralPath $OutPng)
        }
        $ph = New-Object IntPtr[] 1
        $pidArr = New-Object uint32[] 1
        $n = [NativeIconHelper]::PrivateExtractIcons($SrcPath, $IconIdx, 64, 64, $ph, $pidArr, 1, 0)
        if ($n -gt 0 -and $ph[0] -ne [IntPtr]::Zero) {
            try {
                $ic = [System.Drawing.Icon]::FromHandle($ph[0])
                $bmp = $ic.ToBitmap()
                $bmp.Save($OutPng, [System.Drawing.Imaging.ImageFormat]::Png)
                $bmp.Dispose()
                $ic.Dispose()
                return (Test-Path -LiteralPath $OutPng)
            } finally {
                [NativeIconHelper]::DestroyIcon($ph[0]) | Out-Null
            }
        }
        $assoc = [System.Drawing.Icon]::ExtractAssociatedIcon($SrcPath)
        if ($assoc -ne $null) {
            $bmp = $assoc.ToBitmap()
            $bmp.Save($OutPng, [System.Drawing.Imaging.ImageFormat]::Png)
            $bmp.Dispose()
            $assoc.Dispose()
            return (Test-Path -LiteralPath $OutPng)
        }
    } catch { }
    return $false
}

$shell = New-Object -ComObject WScript.Shell
$jobs = Get-Content -LiteralPath $JobsJson -Raw -Encoding UTF8 | ConvertFrom-Json
$results = @{}

foreach ($job in $jobs) {
    $id = $job.app_id
    $src = $job.source_path
    $out = $job.out_png
    $ok = $false

    if ($src.ToLower().EndsWith('.lnk')) {
        try {
            $sc = $shell.CreateShortcut($src)
            $iconLoc = $sc.IconLocation
            $target = $sc.TargetPath
            if ($iconLoc -and $iconLoc.Trim() -ne ',0' -and $iconLoc.Trim() -ne '') {
                $parts = $iconLoc.Split(',')
                $iPath = [Environment]::ExpandEnvironmentVariables($parts[0].Trim())
                $iIdx = 0
                if ($parts.Length -gt 1) { [void][int]::TryParse($parts[1].Trim(), [ref]$iIdx) }
                if ($iPath -and (Test-Path -LiteralPath $iPath)) {
                    $ok = Save-HighResIcon $iPath $iIdx $out
                }
            }
            if (-not $ok -and $target -and (Test-Path -LiteralPath $target)) {
                $ok = Save-HighResIcon $target 0 $out
            }
        } catch { }
    }
    if (-not $ok) {
        $ok = Save-HighResIcon $src 0 $out
    }
    $results[$id] = $ok
}
$results | ConvertTo-Json -Compress
"""
    ps_file.write_text(ps_script, encoding="utf-8-sig")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_file), "-JobsJson", str(jobs_file)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        stdout = (proc.stdout or "").strip()
        if stdout:
            # Find last JSON line in stdout
            for line in reversed(stdout.splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    parsed = json.loads(line)
                    return {str(k): bool(v) for k, v in parsed.items()}
    except Exception:
        pass
    finally:
        for tmp in (jobs_file, ps_file):
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    return {}


def extract_all_icons(
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    *,
    system_scan: bool = True,
    copy_to_dir: Path | None = None,
) -> dict[str, Any]:
    """Extract real icons from Windows Desktop/Taskbar/Appx with high-fidelity fallback sprites."""
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates = _collect_shortcut_candidates() if system_scan else []

    win32_jobs: list[dict[str, str]] = []
    source_records: dict[str, dict[str, str]] = {}

    for app in APP_CATALOG:
        app_id = app["app_id"]
        out_png = output_dir / f"{app_id}.png"

        # 1. Check UWP Appx direct image first (Claude, OpenAI.Codex)
        if system_scan and app.get("appx_name"):
            appx_img = _find_appx_icon(app["appx_name"])
            if appx_img is not None:
                im = _load_direct_image_file(appx_img, ICON_SIZE)
                if im is not None:
                    im.save(out_png, "PNG")
                    source_records[app_id] = {
                        "source_type": "real_appx_extracted",
                        "source_path": str(appx_img),
                    }
                    continue

        # 2. Match Desktop / Taskbar / Start Menu shortcuts or known executables
        if system_scan:
            matched = _match_shortcut_for_app(app, candidates)
            if matched is not None:
                win32_jobs.append(
                    {
                        "app_id": app_id,
                        "source_path": str(matched),
                        "out_png": str(out_png),
                    }
                )
                source_records[app_id] = {
                    "source_type": "real_extracted",
                    "source_path": str(matched),
                }

    # Execute batched Win32 icon extraction (temp scripts kept strictly in output_dir on E:)
    win32_ok = _batch_extract_win32_icons(win32_jobs, output_dir) if win32_jobs else {}

    manifest_icons: list[dict[str, Any]] = []
    real_count = 0
    fallback_count = 0

    for app in APP_CATALOG:
        app_id = app["app_id"]
        out_png = output_dir / f"{app_id}.png"
        src_info = source_records.get(app_id)
        extracted_ok = False

        if src_info and src_info["source_type"] == "real_appx_extracted" and out_png.exists():
            extracted_ok = True
        elif src_info and win32_ok.get(app_id) and out_png.exists():
            # Normalize extracted icon cleanly to exact 64x64 RGBA
            norm_img = _load_direct_image_file(out_png, ICON_SIZE)
            if norm_img is not None:
                norm_img.save(out_png, "PNG")
                extracted_ok = True

        if extracted_ok:
            real_count += 1
            src_type = src_info["source_type"]
            src_path = src_info["source_path"]
        else:
            fallback_count += 1
            fb = render_fallback_icon(app, ICON_SIZE)
            fb.save(out_png, "PNG")
            src_type = "fallback_vector_sprite"
            src_path = ""

        manifest_icons.append(
            {
                "app_id": app_id,
                "name": app["name"],
                "display_label": app["display_label"],
                "aliases": list(app["aliases"]),
                "category": app["category"],
                "policy_status": app["policy_status"],
                "placement": list(app["placement"]),
                "icon_file": f"{app_id}.png",
                "source_type": src_type,
                "source_path": src_path,
                "eval_only": bool(app.get("eval_only", False)),
            }
        )

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "icon_size": ICON_SIZE,
        "total_icons": len(manifest_icons),
        "real_extracted_count": real_count,
        "fallback_sprite_count": fallback_count,
        "policy_summary": {
            "blocked": [i["name"] for i in manifest_icons if i["policy_status"] == "blocked"],
            "allowed_ai": [i["name"] for i in manifest_icons if i["policy_status"] == "allowed_ai"],
            "allowed_tool_count": sum(1 for i in manifest_icons if i["policy_status"] == "allowed_tool"),
        },
        "icons": manifest_icons,
    }

    manifest_path = output_dir / "icons_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # Optional dated-folder mirror (e.g., E:\local ai\2026-12-10\extracted_desktop_icons)
    if copy_to_dir is not None:
        copy_to_dir.mkdir(parents=True, exist_ok=True)
        for item in manifest_icons:
            src_f = output_dir / item["icon_file"]
            if src_f.exists():
                (copy_to_dir / item["icon_file"]).write_bytes(src_f.read_bytes())
        (copy_to_dir / "icons_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract real Windows desktop/taskbar icons for HollowExec Vision 3B.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--copy-to", type=Path, default=None, help="Optional mirror folder (e.g., E:\\local ai\\2026-12-10\\extracted_desktop_icons)")
    parser.add_argument("--no-system-scan", action="store_true", help="Use crisp fallback sprites only (for hermetic tests)")
    args = parser.parse_args()

    manifest = extract_all_icons(
        args.output_dir,
        system_scan=(not args.no_system_scan),
        copy_to_dir=args.copy_to,
    )
    print(
        f"[OK] Extracted {manifest['total_icons']} icons -> {args.output_dir} "
        f"(real={manifest['real_extracted_count']}, fallback={manifest['fallback_sprite_count']})"
    )
    print(f"  - Blocked apps ({len(manifest['policy_summary']['blocked'])}): {manifest['policy_summary']['blocked']}")
    print(f"  - Allowed AI   ({len(manifest['policy_summary']['allowed_ai'])}): {manifest['policy_summary']['allowed_ai']}")
    print(f"  - Allowed tools: {manifest['policy_summary']['allowed_tool_count']}")
    if args.copy_to:
        print(f"[OK] Mirrored icons + manifest -> {args.copy_to}")


if __name__ == "__main__":
    main()
