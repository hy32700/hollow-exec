"""Pluggable Software Brick Registry with hot-reload, on-demand schema loading, and MCP bridge support."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from core.schemas import BrickActionSpec, BrickHealth, BrickManifest, BrickResult, TaskStep

COST_TIER_LABELS = {
    "free_quota": "免费额度优先 (free_quota)",
    "local_zero": "本地零成本 (local_zero)",
    "paid": "付费外部调用 (paid)",
}

DRIVER_MODE_LABELS = {
    "python": "Python 原生",
    "cli": "CLI 命令行",
    "cdp": "CDP 专用浏览器",
    "uia": "Windows UIA 控件树",
    "dual_cli_uia": "CLI+UIA 双通道",
    "mcp": "MCP 协议桥接",
}


@dataclass
class LoadedBrick:
    manifest: BrickManifest
    plugin_dir: Path
    adapter_path: Path
    module: Any = None
    load_error: Optional[str] = None

    @property
    def brick_id(self) -> str:
        return self.manifest.brick_id

    def get_action(self, action_name: str) -> Optional[BrickActionSpec]:
        for act in self.manifest.actions:
            if act.name == action_name:
                return act
        return None


class BrickRegistry:
    """Discovers, validates, hot-reloads, selects, and invokes bricks under plugins/."""

    def __init__(self, plugins_dir: Path | str):
        self.plugins_dir = Path(plugins_dir)
        self._bricks: dict[str, LoadedBrick] = {}
        self._generation: int = 0
        self.reload()

    def reload(self) -> list[LoadedBrick]:
        """Scan plugins/<brick_id>/manifest.json + adapter.py and load them cleanly."""
        self._generation += 1
        loaded: dict[str, LoadedBrick] = {}

        if not self.plugins_dir.exists():
            self._bricks = loaded
            return []

        for entry in sorted(self.plugins_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            if entry.name.startswith(".") or entry.name in ("__pycache__", "tests"):
                continue

            manifest_path = entry / "manifest.json"
            adapter_path = entry / "adapter.py"
            if not manifest_path.exists():
                continue

            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest = BrickManifest.model_validate(manifest_data)
            except Exception:
                # Skip malformed manifest silently in directory scan; callers can inspect logs
                continue

            module = None
            load_error = None
            if adapter_path.exists():
                module_name = f"hollow_exec_brick_{manifest.brick_id}_{self._generation}"
                try:
                    spec = importlib.util.spec_from_file_location(module_name, adapter_path)
                    if spec is None or spec.loader is None:
                        load_error = f"无法加载模块 spec: {adapter_path}"
                    else:
                        mod = importlib.util.module_from_spec(spec)
                        # Make plugin_dir importable during load without polluting permanently
                        plugin_dir_str = str(entry)
                        added_path = False
                        if plugin_dir_str not in sys.path:
                            sys.path.insert(0, plugin_dir_str)
                            added_path = True
                        try:
                            sys.modules[module_name] = mod
                            spec.loader.exec_module(mod)
                            module = mod
                        finally:
                            if added_path and plugin_dir_str in sys.path:
                                sys.path.remove(plugin_dir_str)
                except Exception as exc:  # noqa: BLE001
                    load_error = f"导入 adapter.py 失败: {exc}"
            else:
                load_error = f"缺少 adapter.py: {adapter_path}"

            loaded[manifest.brick_id] = LoadedBrick(
                manifest=manifest,
                plugin_dir=entry,
                adapter_path=adapter_path,
                module=module,
                load_error=load_error,
            )

        self._bricks = loaded
        return list(self._bricks.values())

    def all_bricks(self) -> list[LoadedBrick]:
        return list(self._bricks.values())

    def get_brick(self, brick_id: str) -> Optional[LoadedBrick]:
        return self._bricks.get(brick_id)

    def get_action_spec(self, brick_id: str, action_name: str) -> Optional[BrickActionSpec]:
        brick = self.get_brick(brick_id)
        if not brick:
            return None
        return brick.get_action(action_name)

    def health_check(self, brick_id: str, context: dict[str, Any]) -> BrickHealth:
        brick = self.get_brick(brick_id)
        if not brick:
            return BrickHealth(available=False, driver_mode="unknown", details=f"积木 '{brick_id}' 未注册")
        if brick.load_error or brick.module is None:
            return BrickHealth(
                available=False,
                driver_mode=brick.manifest.driver_mode,
                details=brick.load_error or "adapter 模块未加载",
            )

        fn = getattr(brick.module, "health_check", None)
        if callable(fn):
            try:
                raw = fn(context)
                if isinstance(raw, dict):
                    return BrickHealth(
                        available=bool(raw.get("available", False)),
                        driver_mode=str(raw.get("driver_mode") or brick.manifest.driver_mode),
                        details=str(raw.get("details") or ""),
                    )
            except Exception as exc:  # noqa: BLE001
                return BrickHealth(
                    available=False,
                    driver_mode=brick.manifest.driver_mode,
                    details=f"health_check 异常: {exc}",
                )

        if callable(getattr(brick.module, "execute", None)):
            return BrickHealth(
                available=True,
                driver_mode=brick.manifest.driver_mode,
                details="已加载（默认就绪）",
            )
        return BrickHealth(
            available=False,
            driver_mode=brick.manifest.driver_mode,
            details="adapter.py 缺少 execute() 函数",
        )

    def list_bricks_with_health(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        """Return API-ready brick objects containing manifest fields + live health."""
        items: list[dict[str, Any]] = []
        # Sort worker_ai_brick first (free_quota first), then tool_brick alphabetically
        ordered = sorted(
            self._bricks.values(),
            key=lambda b: (
                0 if b.manifest.brick_type == "worker_ai_brick" else 1,
                0 if b.manifest.cost_tier == "free_quota" else (1 if b.manifest.cost_tier == "local_zero" else 2),
                b.brick_id,
            ),
        )
        for brick in ordered:
            health = self.health_check(brick.brick_id, context)
            item = brick.manifest.model_dump()
            item["health"] = health.model_dump()
            items.append(item)
        return items

    def select_bricks_for_step(self, step: TaskStep, max_bricks: int = 2) -> list[LoadedBrick]:
        """On-demand brick schema selection keeping the 8B executor prompt compact for 8GB VRAM."""
        selected: list[LoadedBrick] = []
        selected_ids: set[str] = set()

        # 1. Explicitly suggested bricks first
        all_suggested_found = bool(step.suggested_bricks)
        for bid in step.suggested_bricks:
            brick = self._bricks.get(bid)
            if brick and bid not in selected_ids:
                selected.append(brick)
                selected_ids.add(bid)
            elif not brick:
                all_suggested_found = False

        # If the Cloud Brain explicitly named valid brick(s) for this step, trust that exact set
        # instead of padding extra unrelated bricks into the 8GB VRAM context window.
        # Contract: when a desktop step suggests ONLY ["desktop_uia"] (1 brick) and vision_eye is
        # installed, auto-pair "vision_eye" as the 2nd brick inside the 2-brick context budget.
        if all_suggested_found and selected:
            if (
                len(selected) == 1
                and selected[0].brick_id == "desktop_uia"
                and max_bricks >= 2
                and "vision_eye" in self._bricks
                and "vision_eye" not in selected_ids
            ):
                selected.append(self._bricks["vision_eye"])
                selected_ids.add("vision_eye")
            return selected[: max(max_bricks, min(len(selected), 3))]

        # Cap if suggested list itself was huge, but keep up to max(max_bricks, 3)
        if len(selected) >= max_bricks:
            return selected[: max(max_bricks, min(len(selected), 3))]

        # 2. Keyword / action / description lexical scoring for remaining slots
        haystack = f"{step.title} {step.instruction} {step.expected_output}".lower()
        tokens = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", haystack))

        scored: list[tuple[float, LoadedBrick]] = []
        for brick in self._bricks.values():
            if brick.brick_id in selected_ids:
                continue
            score = 0.0
            m = brick.manifest
            if m.brick_id.lower() in haystack:
                score += 10.0
            if m.name.lower() in haystack:
                score += 8.0
            for kw in m.keywords:
                kw_l = kw.lower()
                if kw_l and kw_l in haystack:
                    score += 4.0
            for act in m.actions:
                if act.name.lower() in haystack:
                    score += 6.0
                act_tokens = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", act.description.lower()))
                score += 0.5 * len(tokens & act_tokens)
            desc_tokens = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", m.description.lower()))
            score += 0.4 * len(tokens & desc_tokens)

            # Slight preference for free_quota worker bricks on drafting/delegation keywords
            if m.brick_type == "worker_ai_brick" and m.cost_tier == "free_quota":
                if any(k in haystack for k in ("workbuddy", "派活", "起草", "撰写", "整理", "生成代码", "调研", "免费额度")):
                    score += 3.5

            if score > 0:
                scored.append((score, brick))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        for _, brick in scored:
            if len(selected) >= max_bricks:
                break
            selected.append(brick)
            selected_ids.add(brick.brick_id)

        # Fallback: if nothing matched at all and core_os exists, offer core_os so 8B isn't blind
        if not selected and "core_os" in self._bricks:
            selected.append(self._bricks["core_os"])

        return selected

    def format_bricks_for_executor_prompt(self, bricks: list[LoadedBrick]) -> str:
        """Compact JSON schema summary of only the selected bricks for 8B context efficiency."""
        payload = []
        for brick in bricks:
            m = brick.manifest
            payload.append(
                {
                    "brick_id": m.brick_id,
                    "name": m.name,
                    "brick_type": m.brick_type,
                    "driver_mode": m.driver_mode,
                    "cost_tier": m.cost_tier,
                    "description": m.description,
                    "actions": [
                        {
                            "name": a.name,
                            "description": a.description,
                            "risk_level": a.risk_level,
                            "parameters": a.parameters,
                        }
                        for a in m.actions
                    ],
                }
            )
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def format_bricks_catalog_for_cloud_brain(self, context: dict[str, Any]) -> str:
        """Render a clear Chinese Markdown catalog injected into the Cloud Brain prompt."""
        bricks = self.list_bricks_with_health(context)
        if not bricks:
            return "_当前 `plugins/` 目录下尚未加载任何积木。请检查插件目录或点击「热重载积木」。_\n"

        workers = [b for b in bricks if b["brick_type"] == "worker_ai_brick"]
        tools = [b for b in bricks if b["brick_type"] != "worker_ai_brick"]

        lines: list[str] = []

        def _render_group(title: str, group: list[dict[str, Any]]) -> None:
            if not group:
                return
            lines.append(f"### {title}\n")
            for b in group:
                health = b.get("health", {})
                status_str = "可用" if health.get("available") else f"未就绪（{health.get('details', '未检测到依赖')}）"
                cost_label = COST_TIER_LABELS.get(b["cost_tier"], b["cost_tier"])
                driver_label = DRIVER_MODE_LABELS.get(b["driver_mode"], b["driver_mode"])
                lines.append(
                    f"- **`{b['brick_id']}`**（{b['name']}） | 类型：`{b['brick_type']}` | 驱动：{driver_label} (`{b['driver_mode']}`) | 成本：`{cost_label}` | 状态：{status_str}"
                )
                lines.append(f"  - 说明：{b['description']}")
                action_summaries = [
                    f"`{a['name']}` [{a['risk_level']}]: {a['description']}" for a in b.get("actions", [])
                ]
                if action_summaries:
                    lines.append("  - 支持动作：" + "；".join(action_summaries))
            lines.append("")

        _render_group("打工仔 AI 积木（Worker-AI Bricks — 优先把耗时起草/编码/整理派给免费额度）", workers)
        _render_group("同步工具积木（Tool Bricks — 本地零成本精准执行）", tools)

        mcp_summary = self.get_mcp_servers_summary()
        if mcp_summary:
            lines.append("### 已配置的 MCP Bridge 服务\n")
            lines.append(mcp_summary)
            lines.append("")

        return "\n".join(lines).strip()

    def get_mcp_servers_summary(self) -> str:
        """Read plugins/mcp_bridge/servers.json if present to surface MCP integrations."""
        mcp_brick = self.get_brick("mcp_bridge")
        if not mcp_brick:
            return ""
        for fname in ("servers.local.json", "servers.json"):
            cfg = mcp_brick.plugin_dir / fname
            if cfg.exists():
                try:
                    data = json.loads(cfg.read_text(encoding="utf-8"))
                    servers = data.get("servers") or data.get("mcpServers") or {}
                    if isinstance(servers, dict) and servers:
                        names = ", ".join(f"`{k}`" for k in servers.keys())
                        return f"- 通过 `mcp_bridge` 可桥接的 MCP Server：{names}（调用 `list_mcp_tools` 查看工具，`call_mcp_tool` 执行）。"
                except Exception:  # noqa: BLE001
                    return ""
        return ""

    def execute_action_sync(
        self,
        brick_id: str,
        action: str,
        params: dict[str, Any],
        context: dict[str, Any],
    ) -> BrickResult:
        """Synchronously invoke adapter.execute(action, params, context) and normalize BrickResult."""
        brick = self.get_brick(brick_id)
        if not brick:
            return BrickResult(
                ok=False,
                output=None,
                artifacts=[],
                error=f"未找到积木 '{brick_id}'。",
                driver_used="none",
            )
        if brick.load_error or brick.module is None:
            return BrickResult(
                ok=False,
                output=None,
                artifacts=[],
                error=f"积木 '{brick_id}' 加载失败：{brick.load_error}",
                driver_used=brick.manifest.driver_mode,
            )
        if brick.get_action(action) is None:
            available_actions = [a.name for a in brick.manifest.actions]
            return BrickResult(
                ok=False,
                output=None,
                artifacts=[],
                error=f"积木 '{brick_id}' 不支持动作 '{action}'（可用动作：{available_actions}）。",
                driver_used=brick.manifest.driver_mode,
            )

        execute_fn = getattr(brick.module, "execute", None)
        if not callable(execute_fn):
            return BrickResult(
                ok=False,
                output=None,
                artifacts=[],
                error=f"积木 '{brick_id}' 的 adapter.py 缺少 execute() 函数。",
                driver_used=brick.manifest.driver_mode,
            )

        try:
            raw = execute_fn(action, params or {}, context)
            if isinstance(raw, BrickResult):
                return raw
            if not isinstance(raw, dict):
                return BrickResult(
                    ok=True,
                    output=raw,
                    artifacts=[],
                    error=None,
                    driver_used=brick.manifest.driver_mode,
                )
            artifacts = raw.get("artifacts") or []
            if isinstance(artifacts, str):
                artifacts = [artifacts]
            return BrickResult(
                ok=bool(raw.get("ok", False)),
                output=raw.get("output"),
                artifacts=[str(a) for a in artifacts],
                error=str(raw["error"]) if raw.get("error") is not None else None,
                driver_used=str(raw.get("driver_used") or brick.manifest.driver_mode),
            )
        except Exception as exc:  # noqa: BLE001
            return BrickResult(
                ok=False,
                output=None,
                artifacts=[],
                error=f"执行 {brick_id}.{action} 时发生未捕获异常: {exc}",
                driver_used=brick.manifest.driver_mode,
            )

    async def execute_action(
        self,
        brick_id: str,
        action: str,
        params: dict[str, Any],
        context: dict[str, Any],
        timeout_seconds: Optional[int] = None,
    ) -> BrickResult:
        """Async wrapper around adapter.execute() with per-brick timeout protection."""
        brick = self.get_brick(brick_id)
        timeout = timeout_seconds or (brick.manifest.timeout_seconds if brick else 60)
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self.execute_action_sync, brick_id, action, params, context),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            return BrickResult(
                ok=False,
                output=None,
                artifacts=[],
                error=f"执行 {brick_id}.{action} 超时（>{timeout}s）。",
                driver_used=brick.manifest.driver_mode if brick else "none",
            )
