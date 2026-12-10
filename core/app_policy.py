"""Hard App Policy & Hotkey Guardrails for HollowExec v0.2.

Enforces strict runtime boundaries across the orchestrator, desktop_uia, vision_eye, and core_os:
- STRICTLY FORBIDDEN (`blocked`): Claude, Codex (ChatGPT), Cursor, Grokbot (Grok), Gemini,
  Antigravity, Clash (Clash Verge / mihomo). NEVER open, launch, click, double-click, focus,
  switch to, type into, or terminate.
- ALLOWED AI WHITELIST (`allowed_ai`): ONLY WorkBuddy (CodeBuddy), 豆包 (Doubao),
  MiniMax (MiniMax Code), Qoder (Qoder CN).
- Non-AI engineering/daily tools (`allowed_tool`): AutoCAD, SolidWorks, CAXA, Creo, PyCharm,
  VS Code, TIA Portal, STM32Cube, Keil, Proteus, Edge/Chrome/Firefox, WPS, Office, etc.
- DANGEROUS HOTKEYS (`blocked`): Ctrl+Alt+Del, Win+R, Win+L.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, Optional

PolicyStatus = Literal["allowed_ai", "allowed_tool", "blocked"]

ALLOWED_AI_APPS: dict[str, tuple[str, ...]] = {
    "WorkBuddy": ("workbuddy", "codebuddy", "workbuddy.exe", "codebuddy.exe", "腾讯codebuddy"),
    "豆包": ("豆包", "doubao", "doubao.exe"),
    "MiniMax Code": ("minimax", "minimax code", "minimax.exe", "minimax-code", "海螺ai"),
    "Qoder CN": ("qoder", "qoder cn", "qoder.exe", "qoder-cn"),
}

# Strictly forbidden apps: canonical name -> aliases (matched case-insensitively with smart boundaries)
FORBIDDEN_APPS: dict[str, tuple[str, ...]] = {
    "Claude": (
        "claude",
        "claude code",
        "claude desktop",
        "claude.exe",
        "anthropic claude",
        "克劳德",
    ),
    "Codex": (
        "codex",
        "codex.exe",
        "openai codex",
        "chatgpt",
        "chatgpt.exe",
        "chatgpt desktop",
    ),
    "Cursor": (
        "cursor",
        "cursor.exe",
        "cursor ide",
        "cursor editor",
        "cursor ai",
    ),
    "Grokbot": (
        "grokbot",
        "grok",
        "grok.exe",
        "grok desktop",
        "xai grok",
    ),
    "Gemini": (
        "gemini",
        "gemini.exe",
        "gemini cli",
        "gemini desktop",
        "google gemini",
    ),
    "Antigravity": (
        "antigravity",
        "antigravity.exe",
        "antigravity ide",
        "anti-gravity",
        "agy.exe",
    ),
    "Clash": (
        "clash",
        "clash verge",
        "clash-verge",
        "clash_verge",
        "clashverge",
        "clash.exe",
        "clash-verge.exe",
        "clash for windows",
        "clash nyanpasu",
        "clash-meta",
        "mihomo",
        "mihomo.exe",
        "verge-mihomo",
    ),
}

# Other AI desktop apps outside the 4-app AI whitelist (blocked when explicitly named as an app target)
UNAPPROVED_AI_APPS: dict[str, tuple[str, ...]] = {
    "Windsurf": ("windsurf", "windsurf.exe"),
    "Trae": ("trae", "trae.exe", "trae cn", "trae ide"),
    "DeepSeek": ("deepseek.exe", "deepseek desktop", "deepseek 客户端"),
    "Kimi": ("kimi.exe", "kimi desktop", "kimi 客户端"),
    "Perplexity": ("perplexity.exe", "perplexity desktop"),
}

ALLOWED_AI_SUMMARY = "WorkBuddy（CodeBuddy）、豆包（Doubao）、MiniMax Code、Qoder CN"

# Phrases where the English word "cursor" clearly refers to a mouse/text pointer rather than Cursor IDE
_BENIGN_CURSOR_PHRASES = (
    "mouse cursor",
    "text cursor",
    "caret cursor",
    "cursor position",
    "cursor pos",
    "blinking cursor",
    "move cursor",
    "setcursorpos",
    "getcursorpos",
)

# Negation markers indicating an instruction is forbidding/avoiding an app rather than requesting it
_NEGATION_RE = re.compile(
    r"(不要|禁止|严禁|切勿|不得|不可|避免|跳过|忽略|勿点|别点|别开|不要打开|不要点击|never|do\s+not|don't|avoid|skip|forbid)",
    re.IGNORECASE,
)

# Normalized dangerous hotkeys (sorted canonical key sets)
DANGEROUS_HOTKEY_SETS: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"ctrl", "alt", "delete"}), "Ctrl+Alt+Del"),
    (frozenset({"win", "r"}), "Win+R"),
    (frozenset({"win", "l"}), "Win+L"),
)

_KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "lcontrol": "ctrl",
    "rcontrol": "ctrl",
    "ctrl": "ctrl",
    "alt": "alt",
    "menu": "alt",
    "lalt": "alt",
    "ralt": "alt",
    "shift": "shift",
    "lshift": "shift",
    "rshift": "shift",
    "win": "win",
    "lwin": "win",
    "rwin": "win",
    "windows": "win",
    "meta": "win",
    "super": "win",
    "cmd": "win",
    "del": "delete",
    "delete": "delete",
    "esc": "esc",
    "escape": "esc",
    "enter": "enter",
    "return": "enter",
    "tab": "tab",
    "space": "space",
    "backspace": "backspace",
    "back": "backspace",
}


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    status: PolicyStatus
    matched_app: Optional[str] = None
    category: str = "allowed_tool"
    reason: str = ""
    allowed_ai_hint: str = ALLOWED_AI_SUMMARY

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "policy_status": self.status,
            "matched_app": self.matched_app,
            "category": self.category,
            "reason": self.reason,
            "allowed_ai_apps": list(ALLOWED_AI_APPS.keys()),
        }


def _alias_matches(text: str, alias: str) -> bool:
    """Case-insensitive boundary-aware matcher supporting both ASCII and Chinese aliases."""
    if not text or not alias:
        return False
    low = text.lower()
    al = alias.lower().strip()
    if not al:
        return False

    # Pure CJK or mixed with CJK: substring match is exact enough
    if any("\u4e00" <= ch <= "\u9fff" for ch in al):
        return al in low

    # Special guard for "cursor": avoid matching benign pointer descriptions like "mouse cursor"
    if al == "cursor":
        cleaned = low
        for phrase in _BENIGN_CURSOR_PHRASES:
            cleaned = cleaned.replace(phrase, " ")
        # Match standalone word "cursor" or filename/path segment like \cursor.exe or /cursor/
        return bool(re.search(r"(?<![a-z0-9])cursor(?![a-z0-9])", cleaned))

    # For ASCII identifiers/names (including dots/hyphens/spaces)
    escaped = re.escape(al)
    pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
    return bool(re.search(pattern, low))


def _load_extra_policy(config: Optional[dict[str, Any]]) -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[str, ...]]]:
    forbidden = dict(FORBIDDEN_APPS)
    allowed_ai = dict(ALLOWED_AI_APPS)
    if not config:
        return forbidden, allowed_ai
    pol = config.get("app_policy") or {}
    for entry in pol.get("blocked_apps") or []:
        if isinstance(entry, str) and entry.strip():
            key = entry.strip()
            if key not in forbidden:
                forbidden[key] = (key.lower(), f"{key.lower()}.exe")
        elif isinstance(entry, dict) and entry.get("name"):
            name = str(entry["name"]).strip()
            aliases = tuple(str(a).strip().lower() for a in (entry.get("aliases") or [name]) if str(a).strip())
            forbidden[name] = aliases or (name.lower(),)
    for entry in pol.get("allowed_ai_apps") or []:
        if isinstance(entry, str) and entry.strip():
            key = entry.strip()
            if key not in allowed_ai:
                allowed_ai[key] = (key.lower(), f"{key.lower()}.exe")
    return forbidden, allowed_ai


def classify_app_name(
    name: str,
    *,
    extra_text: str = "",
    config: Optional[dict[str, Any]] = None,
) -> PolicyDecision:
    """Classify an application name / window title / shortcut into blocked, allowed_ai, or allowed_tool."""
    combined = f"{name or ''} {extra_text or ''}".strip()
    if not combined:
        return PolicyDecision(allowed=True, status="allowed_tool", category="allowed_tool")

    forbidden_map, allowed_ai_map = _load_extra_policy(config)

    # 1. Strictly forbidden apps ALWAYS win
    for canonical, aliases in forbidden_map.items():
        for alias in aliases:
            if _alias_matches(combined, alias):
                return PolicyDecision(
                    allowed=False,
                    status="blocked",
                    matched_app=canonical,
                    category="forbidden_app",
                    reason=(
                        f"安全策略硬拦截：禁止打开、点击、聚焦、操作或关闭受禁软件「{canonical}」。"
                        f"AI 类软件仅允许使用白名单内的 4 款：{ALLOWED_AI_SUMMARY}。"
                    ),
                )

    # 2. Check whitelisted AI apps
    for canonical, aliases in allowed_ai_map.items():
        for alias in aliases:
            if _alias_matches(combined, alias):
                return PolicyDecision(
                    allowed=True,
                    status="allowed_ai",
                    matched_app=canonical,
                    category="allowed_ai",
                    reason=f"已匹配 AI 白名单软件：{canonical}",
                )

    # 3. Other unapproved AI desktop apps
    for canonical, aliases in UNAPPROVED_AI_APPS.items():
        for alias in aliases:
            if _alias_matches(combined, alias):
                return PolicyDecision(
                    allowed=False,
                    status="blocked",
                    matched_app=canonical,
                    category="unapproved_ai",
                    reason=(
                        f"AI 白名单硬拦截：「{canonical}」不在允许使用的 AI 软件白名单内。"
                        f"仅允许操作：{ALLOWED_AI_SUMMARY}。"
                    ),
                )

    return PolicyDecision(allowed=True, status="allowed_tool", category="allowed_tool")


def check_text_for_forbidden_app(
    text: str,
    *,
    config: Optional[dict[str, Any]] = None,
    ignore_negated: bool = False,
) -> PolicyDecision:
    """Inspect a free-form command, target description, path, or instruction for forbidden apps."""
    if not text or not text.strip():
        return PolicyDecision(allowed=True, status="allowed_tool")

    forbidden_map, _ = _load_extra_policy(config)
    low = text.lower()

    for canonical, aliases in forbidden_map.items():
        for alias in aliases:
            if _alias_matches(text, alias):
                if ignore_negated:
                    # Check local clause before the mention for explicit negation like "不要点击 Claude"
                    al_low = alias.lower()
                    idx = low.find(al_low)
                    window_before = text[max(0, idx - 24) : idx] if idx >= 0 else ""
                    if _NEGATION_RE.search(window_before):
                        continue
                return PolicyDecision(
                    allowed=False,
                    status="blocked",
                    matched_app=canonical,
                    category="forbidden_app",
                    reason=(
                        f"安全策略硬拦截：检测到受禁软件「{canonical}」（严禁打开、启动、点击、聚焦、操作或终止）。"
                        f"如需使用 AI 助手，仅允许：{ALLOWED_AI_SUMMARY}。"
                    ),
                )

    # Also catch explicit launch/click of unapproved AI apps
    for canonical, aliases in UNAPPROVED_AI_APPS.items():
        for alias in aliases:
            if _alias_matches(text, alias):
                if ignore_negated:
                    idx = low.find(alias.lower())
                    window_before = text[max(0, idx - 24) : idx] if idx >= 0 else ""
                    if _NEGATION_RE.search(window_before):
                        continue
                return PolicyDecision(
                    allowed=False,
                    status="blocked",
                    matched_app=canonical,
                    category="unapproved_ai",
                    reason=(
                        f"AI 白名单硬拦截：不允许打开或操作未在白名单内的 AI 软件「{canonical}」。"
                        f"仅允许使用：{ALLOWED_AI_SUMMARY}。"
                    ),
                )

    return PolicyDecision(allowed=True, status="allowed_tool")


def normalize_hotkey(keys: str | list[str]) -> list[str]:
    """Normalize a hotkey specification such as 'Win+D' or ['Ctrl', 'Alt', 'Del'] into canonical lowercase tokens."""
    raw_tokens: list[str] = []
    if isinstance(keys, (list, tuple)):
        for item in keys:
            raw_tokens.extend(re.split(r"[+\s]+", str(item or "").strip()))
    else:
        raw_tokens.extend(re.split(r"[+\s]+", str(keys or "").strip()))

    normalized: list[str] = []
    for tok in raw_tokens:
        t = tok.strip().lower()
        if not t:
            continue
        normalized.append(_KEY_ALIASES.get(t, t))
    return normalized


def check_hotkey_policy(keys: str | list[str]) -> PolicyDecision:
    """Hard-block dangerous OS hotkeys (Ctrl+Alt+Del, Win+R, Win+L)."""
    tokens = normalize_hotkey(keys)
    key_set = frozenset(tokens)
    for blocked_set, label in DANGEROUS_HOTKEY_SETS:
        if blocked_set.issubset(key_set):
            return PolicyDecision(
                allowed=False,
                status="blocked",
                matched_app=label,
                category="dangerous_hotkey",
                reason=(
                    f"危险快捷键硬拦截：系统严禁自动发送 `{label}` 组合键（防止触发锁屏、运行框或系统安全界面）。"
                ),
            )
    return PolicyDecision(allowed=True, status="allowed_tool", category="hotkey_allowed")


def _extract_param_strings(params: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    vals: list[str] = []
    for k in keys:
        v = params.get(k)
        if v is None:
            continue
        if isinstance(v, (list, tuple)):
            vals.extend(str(item) for item in v if item is not None)
        elif isinstance(v, dict):
            vals.extend(str(item) for item in v.values() if item is not None)
        else:
            vals.append(str(v))
    return vals


def check_action_policy(
    brick_id: str,
    action: str,
    params: Optional[dict[str, Any]] = None,
    *,
    step_text: str = "",
    active_window_title: str = "",
    active_process_name: str = "",
    config: Optional[dict[str, Any]] = None,
) -> PolicyDecision:
    """Comprehensive policy check for any brick action before approval or execution."""
    p = params or {}

    # 1. Hotkey check for desktop_uia.press_hotkey
    if brick_id == "desktop_uia" and action == "press_hotkey":
        hk_res = check_hotkey_policy(p.get("keys") or "")
        if not hk_res.allowed:
            return hk_res

    # 2. Check explicit target fields in params across bricks
    # Note: scan_screen / diagnose_popup / verify_state are read-only screen observers;
    # they tag forbidden apps as blocked instead of refusing to observe the screen unless
    # they explicitly target a forbidden window_title/target_description.
    readonly_observers = {"scan_screen", "diagnose_popup", "verify_state"}
    is_passive_observer = brick_id == "vision_eye" and action in readonly_observers

    always_check_keys = (
        "window_title",
        "title_contains",
        "process_name",
        "target_description",
        "target",
        "app_name",
        "control_name",
        "command",
        "cmd",
        "code",
        "script",
        "script_path",
        "path",
        "file_path",
        "args",
        "reason",
    )
    for val in _extract_param_strings(p, always_check_keys):
        dec = check_text_for_forbidden_app(val, config=config, ignore_negated=False)
        if not dec.allowed:
            return dec

    # For locate_target / read_region_text / desktop_uia targeting actions, also check focus_hint / expected_state
    if brick_id == "vision_eye" and action in ("locate_target", "read_region_text"):
        for val in _extract_param_strings(p, ("focus_hint", "query")):
            dec = check_text_for_forbidden_app(val, config=config, ignore_negated=False)
            if not dec.allowed:
                return dec

    # 3. Check active/target window & process when executing UI actions
    if brick_id == "desktop_uia" and action != "list_windows":
        if active_window_title or active_process_name:
            win_dec = classify_app_name(active_window_title, extra_text=active_process_name, config=config)
            if not win_dec.allowed:
                # Allow non-destructive Win+D / Esc if explicitly leaving a window, block everything else
                if action == "press_hotkey":
                    toks = frozenset(normalize_hotkey(p.get("keys") or ""))
                    if toks in (frozenset({"win", "d"}), frozenset({"esc"})):
                        return PolicyDecision(allowed=True, status="allowed_tool")
                return PolicyDecision(
                    allowed=False,
                    status="blocked",
                    matched_app=win_dec.matched_app,
                    category="forbidden_app",
                    reason=(
                        f"安全策略硬拦截：当前目标/前台窗口属于受禁软件「{win_dec.matched_app}」"
                        f"（窗口：{active_window_title or '未知'}，进程：{active_process_name or '未知'}），"
                        f"系统拒绝执行 `{brick_id}.{action}`。仅允许操作白名单 AI 软件：{ALLOWED_AI_SUMMARY}。"
                    ),
                )

    # 4. Check step_text for non-passive actions (with negation guard so "不要点 Claude" is allowed)
    if step_text and not is_passive_observer:
        if brick_id in ("desktop_uia", "core_os", "vision_eye", "workbuddy", "dedicated_browser"):
            step_dec = check_text_for_forbidden_app(step_text, config=config, ignore_negated=True)
            if not step_dec.allowed:
                return step_dec

    return PolicyDecision(allowed=True, status="allowed_tool")


def get_policy_summary_markdown() -> str:
    """Human-readable Chinese policy summary for prompts and diagnostics."""
    blocked_list = "、".join(FORBIDDEN_APPS.keys())
    allowed_ai_list = ALLOWED_AI_SUMMARY
    return (
        f"- **严禁触碰的受禁软件（`blocked`）**：`{blocked_list}`（含 `Clash Verge` / `mihomo` / `ChatGPT` 等中英文别名）。"
        "严禁打开、启动、点击、双击、聚焦、切换、输入或结束其进程；若用户任务涉及这些软件，必须立即拒绝并 `ask_cloud` 说明原因。\n"
        f"- **AI 类软件白名单（仅允许以下 4 款）**：{allowed_ai_list}。\n"
        "- **常规工程与办公软件（允许按风险门禁操作）**：AutoCAD、SOLIDWORKS、CAXA CAD、Creo、PyCharm、VS Code、"
        "TIA Portal、STM32Cube、Keil、Proteus、Edge/Chrome/Firefox、WPS/Office 等。"
    )
