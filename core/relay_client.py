"""Laptop reverse WebSocket tunnel client connecting HollowExec Core to the Aliyun ECS Relay."""

from __future__ import annotations

import asyncio
import json
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from core.schemas import RunEvent, RunState


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_relay_local_config(config: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Read gitignored relay.local.json from project root (never committed to Git)."""
    relay_cfg = config.get("relay") or {}
    root = Path(config["project"]["root_dir"])
    local_rel = str(relay_cfg.get("local_config_file") or "relay.local.json")
    cfg_path = Path(local_rel)
    if not cfg_path.is_absolute():
        cfg_path = (root / cfg_path).resolve()
    if not cfg_path.exists() or not cfg_path.is_file():
        return None
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:  # noqa: BLE001
        return None
    return None


def derive_ws_agent_url(local_cfg: dict[str, Any]) -> str:
    ws_url = str(local_cfg.get("ws_agent_url") or "").strip()
    if ws_url:
        return ws_url
    http_url = str(local_cfg.get("relay_url") or "").strip().rstrip("/")
    if not http_url:
        return ""
    if http_url.startswith("https://"):
        return "wss://" + http_url[len("https://") :] + "/ws/agent"
    if http_url.startswith("http://"):
        return "ws://" + http_url[len("http://") :] + "/ws/agent"
    return http_url + "/ws/agent"


class RelayClient:
    """Maintains an authenticated reverse WebSocket tunnel from Laptop -> Aliyun ECS Relay."""

    def __init__(
        self,
        *,
        config: dict[str, Any],
        telemetry_provider: Callable[[], dict[str, Any]],
        active_run_provider: Callable[[], Optional[dict[str, Any]]],
        recent_runs_provider: Callable[[], list[dict[str, Any]]],
        command_handler: Callable[[str, dict[str, Any]], Any],
    ):
        self.config = config
        self.relay_cfg = config.get("relay") or {}
        self.telemetry_provider = telemetry_provider
        self.active_run_provider = active_run_provider
        self.recent_runs_provider = recent_runs_provider
        self.command_handler = command_handler

        self._task: Optional[asyncio.Task[Any]] = None
        self._stop_event = asyncio.Event()
        self._send_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._connected: bool = False
        self._last_error: str = ""
        self._last_connected_at: Optional[str] = None
        self._ws_url: str = ""
        self._hostname: str = socket.gethostname()

    def get_status(self) -> dict[str, Any]:
        local_cfg = load_relay_local_config(self.config)
        configured = bool(local_cfg and local_cfg.get("agent_token") and derive_ws_agent_url(local_cfg))
        return {
            "enabled": bool(self.relay_cfg.get("enabled", False)),
            "configured": configured,
            "connected": self._connected,
            "last_connected_at": self._last_connected_at,
            "last_error": self._last_error,
        }

    def start(self) -> None:
        if not bool(self.relay_cfg.get("enabled", False)):
            return
        if self._task is not None and not self._task.done():
            return
        local_cfg = load_relay_local_config(self.config)
        if not local_cfg:
            self._last_error = "未找到本地 relay.local.json（已处于仅本地模式）"
            return
        ws_url = derive_ws_agent_url(local_cfg)
        token = str(local_cfg.get("agent_token") or "").strip()
        if not ws_url or not token:
            self._last_error = "relay.local.json 缺少 relay_url 或 agent_token"
            return

        self._ws_url = ws_url
        self._stop_event.clear()
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run_loop(ws_url, token), name="hollow-relay-client")

    async def stop(self) -> None:
        self._stop_event.set()
        self._connected = False
        self._loop = None
        task = self._task
        if task is None:
            return
        try:
            # Let an open connection finish its normal close handshake.
            await asyncio.wait({task}, timeout=3.0)
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self._task is task:
                self._task = None

    def _enqueue_threadsafe(self, payload: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return

        def _put() -> None:
            if self._send_queue.full():
                try:
                    self._send_queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                self._send_queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

        try:
            loop.call_soon_threadsafe(_put)
        except RuntimeError:
            pass

    def push_run_event(self, run: RunState, event: RunEvent) -> None:
        """Called synchronously by RunOrchestrator when a new RunEvent is appended."""
        self._enqueue_threadsafe(
            {
                "type": "event",
                "event": {
                    **event.model_dump(),
                    "run_id": run.run_id,
                    "task_title": run.task_sheet.title,
                },
                "active_run": run.model_dump(),
            }
        )

    def push_vision_frame(self, frame_info: dict[str, Any]) -> None:
        """Called synchronously (possibly from a worker thread) when vision_eye saves an annotated JPEG."""
        self._enqueue_threadsafe({"type": "vision_frame", "frame": frame_info})

    async def _run_loop(self, ws_url: str, agent_token: str) -> None:
        import websockets  # type: ignore[import-not-found]

        backoff = float(self.relay_cfg.get("reconnect_initial_seconds", 3.0))
        max_backoff = float(self.relay_cfg.get("reconnect_max_seconds", 30.0))
        heartbeat_s = float(self.relay_cfg.get("heartbeat_interval_seconds", 3.0))

        while not self._stop_event.is_set():
            try:
                headers = {"Authorization": f"Bearer {agent_token}", "X-Agent-Token": agent_token}
                connect_kwargs: dict[str, Any] = {
                    "ping_interval": 20,
                    "ping_timeout": 20,
                    "close_timeout": 2,
                    "max_size": 8 * 1024 * 1024,
                }
                # Support both websockets>=14 (additional_headers) and older (<14 extra_headers)
                try:
                    conn_ctx = websockets.connect(ws_url, additional_headers=headers, **connect_kwargs)
                except TypeError:
                    conn_ctx = websockets.connect(ws_url, extra_headers=headers, **connect_kwargs)

                async with conn_ctx as ws:
                    if self._stop_event.is_set():
                        return
                    self._connected = True
                    self._last_error = ""
                    self._last_connected_at = _utc_now_iso()
                    backoff = float(self.relay_cfg.get("reconnect_initial_seconds", 3.0))

                    tasks = {
                        asyncio.create_task(self._sender_loop(ws, heartbeat_s)),
                        asyncio.create_task(self._receiver_loop(ws)),
                        asyncio.create_task(self._stop_event.wait()),
                    }
                    try:
                        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        if self._stop_event.is_set():
                            await ws.close(code=1000, reason="shutdown")
                            return
                        for task in done:
                            task.result()
                    finally:
                        for task in tasks:
                            if not task.done():
                                task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                self._connected = False
                self._last_error = f"{type(exc).__name__}: {exc}"
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(max_backoff, backoff * 1.6)
            finally:
                self._connected = False

    def _build_telemetry_message(self) -> dict[str, Any]:
        return {
            "type": "telemetry",
            "hostname": self._hostname,
            "telemetry": self.telemetry_provider(),
            "active_run": self.active_run_provider(),
            "recent_runs": self.recent_runs_provider(),
            "ts": _utc_now_iso(),
        }

    async def _sender_loop(self, ws: Any, heartbeat_s: float) -> None:
        await ws.send(json.dumps(self._build_telemetry_message(), ensure_ascii=False))
        while not self._stop_event.is_set():
            try:
                item = await asyncio.wait_for(self._send_queue.get(), timeout=heartbeat_s)
                await ws.send(json.dumps(item, ensure_ascii=False))
            except asyncio.TimeoutError:
                await ws.send(json.dumps(self._build_telemetry_message(), ensure_ascii=False))

    async def _receiver_loop(self, ws: Any) -> None:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "control":
                req_id = str(msg.get("request_id") or "")
                cmd = str(msg.get("command") or "")
                params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                try:
                    res = self.command_handler(cmd, params)
                    if asyncio.iscoroutine(res):
                        res = await res
                    if not isinstance(res, dict):
                        res = {"ok": True, "result": res}
                except Exception as exc:  # noqa: BLE001
                    res = {"ok": False, "error": str(exc)}
                await ws.send(
                    json.dumps(
                        {"type": "command_ack", "request_id": req_id, "result": res},
                        ensure_ascii=False,
                    )
                )
                # Push updated telemetry immediately after executing a control action
                await ws.send(json.dumps(self._build_telemetry_message(), ensure_ascii=False))
